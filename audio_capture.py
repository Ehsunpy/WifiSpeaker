import threading
import time
from dataclasses import dataclass
from typing import Callable, List, Optional
import numpy as np
import pyaudiowpatch as pyaudio


@dataclass
class AudioDeviceInfo:
    index: int
    name: str
    sample_rate: int
    channels: int
    is_default: bool = False


class LoopbackAudioCapture:
    """Captures Windows system audio via WASAPI Loopback using PyAudioWPatch."""

    def __init__(self) -> None:
        self._pa: Optional[pyaudio.PyAudio] = None
        self._stream = None
        self._running = False
        self._lock = threading.Lock()
        self._on_audio: Optional[Callable[[bytes, float], None]] = None
        self.device_index: Optional[int] = None
        self.source_rate: int = 48000
        self.source_channels: int = 2
        self.target_channels: int = 2  # 1 (Mono) or 2 (Stereo)
        self.muted: bool = False
        self.current_level: float = 0.0

    def _ensure_pa(self) -> pyaudio.PyAudio:
        if self._pa is None:
            self._pa = pyaudio.PyAudio()
        return self._pa

    def list_loopback_devices(self) -> List[AudioDeviceInfo]:
        pa = self._ensure_pa()
        devices: List[AudioDeviceInfo] = []
        try:
            wasapi_info = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
        except OSError:
            return devices

        default_speakers = None
        try:
            default_speakers = pa.get_device_info_by_index(wasapi_info["defaultOutputDevice"])
        except Exception:
            pass

        for i in range(pa.get_device_count()):
            dev = pa.get_device_info_by_index(i)
            if dev.get("hostApi") == wasapi_info["index"] and dev.get("isLoopbackDevice", False):
                is_default = False
                if default_speakers and default_speakers["name"] in dev["name"]:
                    is_default = True
                devices.append(
                    AudioDeviceInfo(
                        index=i,
                        name=dev["name"],
                        sample_rate=int(dev["defaultSampleRate"]),
                        channels=max(1, int(dev["maxInputChannels"])),
                        is_default=is_default,
                    )
                )
        return devices

    def get_default_loopback(self) -> Optional[AudioDeviceInfo]:
        devices = self.list_loopback_devices()
        for d in devices:
            if d.is_default:
                return d
        return devices[0] if devices else None

    def start(
        self,
        device_index: Optional[int],
        target_channels: int,
        on_audio: Callable[[bytes, float], None],
    ) -> AudioDeviceInfo:
        self.stop()
        pa = self._ensure_pa()

        if device_index is None:
            default_dev = self.get_default_loopback()
            if default_dev is None:
                raise RuntimeError(
                    "هیچ دستگاه خروجی صدای WASAPI روی سیستم پیدا نشد. "
                    "مطمئن شوید کارت صدا در ویندوز فعال است."
                )
            device_index = default_dev.index

        dev_info = pa.get_device_info_by_index(device_index)
        self.device_index = device_index
        self.source_rate = int(dev_info["defaultSampleRate"])
        self.source_channels = max(1, int(dev_info["maxInputChannels"]))
        self.target_channels = 1 if target_channels == 1 else 2
        self._on_audio = on_audio
        self._running = True

        frames_per_buffer = max(256, int(self.source_rate * 0.02))  # ~20ms chunks

        def callback(in_data, frame_count, time_info, status):
            if not self._running:
                return (None, pyaudio.paComplete)
            if in_data and self._on_audio is not None:
                samples = np.frombuffer(in_data, dtype=np.int16)
                if self.source_channels >= 2:
                    samples = samples.reshape(-1, self.source_channels)
                    if self.target_channels == 1:
                        # Average left & right to mono
                        mono = samples[:, :2].mean(axis=1).astype(np.int16)
                        out_samples = mono
                    else:
                        out_samples = samples[:, :2]
                else:
                    if self.target_channels == 2:
                        out_samples = np.repeat(samples[:, None], 2, axis=1)
                    else:
                        out_samples = samples

                if self.muted:
                    level = 0.0
                    payload = np.zeros_like(out_samples, dtype=np.int16).tobytes()
                else:
                    # Compute normalized RMS level (0..1)
                    rms = float(np.sqrt(np.mean(out_samples.astype(np.float32) ** 2)) / 32768.0)
                    level = min(1.0, rms * 2.5)
                    payload = out_samples.tobytes()

                self.current_level = level
                try:
                    self._on_audio(payload, level)
                except Exception:
                    pass
            return (None, pyaudio.paContinue)

        self._stream = pa.open(
            format=pyaudio.paInt16,
            channels=self.source_channels,
            rate=self.source_rate,
            input=True,
            input_device_index=device_index,
            frames_per_buffer=frames_per_buffer,
            stream_callback=callback,
        )
        self._stream.start_stream()

        return AudioDeviceInfo(
            index=device_index,
            name=dev_info["name"],
            sample_rate=self.source_rate,
            channels=self.target_channels,
        )

    def stop(self) -> None:
        with self._lock:
            self._running = False
            self.current_level = 0.0
            if self._stream is not None:
                try:
                    if self._stream.is_active():
                        self._stream.stop_stream()
                    self._stream.close()
                except Exception:
                    pass
                self._stream = None

    def close(self) -> None:
        self.stop()
        if self._pa is not None:
            try:
                self._pa.terminate()
            except Exception:
                pass
            self._pa = None
