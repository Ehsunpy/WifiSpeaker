import argparse
import asyncio
import json
import socket
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional
from aiohttp import web, WSMsgType


def get_static_dir() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    return base / "static"


STATIC_DIR = get_static_dir()


def get_local_ips() -> List[str]:
    """Return likely LAN IPv4 addresses, prioritizing real DHCP Wi-Fi/LAN IPs."""
    ips: List[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.2)
        s.connect(("8.8.8.8", 80))
        primary = s.getsockname()[0]
        s.close()
        if primary and not primary.startswith("127."):
            ips.append(primary)
    except Exception:
        pass

    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass

    if not ips:
        ips.append("127.0.0.1")

    def ip_priority(ip: str) -> tuple:
        parts = ip.split(".")
        is_192 = ip.startswith("192.168.")
        is_10 = ip.startswith("10.")
        ends_dot_1 = len(parts) == 4 and parts[3] == "1"
        return (
            0 if (is_192 and not ends_dot_1) else (1 if (is_10 and not ends_dot_1) else (2 if not ends_dot_1 else 3)),
            0 if is_192 else 1,
        )

    ips.sort(key=ip_priority)
    return ips


@dataclass
class ClientSession:
    client_id: int
    ip: str
    user_agent: str
    ws: web.WebSocketResponse
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=10))
    connected_at: float = field(default_factory=time.time)
    device_name: str = "گوشی"


class AudioStreamServer:
    """Async HTTP + WebSocket server for streaming PCM audio to mobile browsers."""

    def __init__(self, port: int = 8765) -> None:
        self.port = port
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._runner: Optional[web.AppRunner] = None
        self._clients: Dict[int, ClientSession] = {}
        self._next_id = 1
        self._running = False
        self.sample_rate: int = 48000
        self.channels: int = 2
        self.current_level: float = 0.0
        self._on_clients_changed: Optional[Callable[[List[ClientSession]], None]] = None

    def set_on_clients_changed(self, cb: Callable[[List[ClientSession]], None]) -> None:
        self._on_clients_changed = cb

    def set_audio_format(self, sample_rate: int, channels: int) -> None:
        self.sample_rate = sample_rate
        self.channels = channels
        if self._loop and self._running:
            asyncio.run_coroutine_threadsafe(self._broadcast_config(), self._loop)

    async def _broadcast_config(self) -> None:
        msg = json.dumps({
            "type": "config",
            "sampleRate": self.sample_rate,
            "channels": self.channels,
            "format": "int16",
        })
        for client in list(self._clients.values()):
            try:
                await client.ws.send_str(msg)
            except Exception:
                pass

    def broadcast_audio(self, pcm_bytes: bytes, level: float = 0.0) -> None:
        """Called from the PyAudio callback thread; schedules non-blocking send."""
        self.current_level = level
        if not self._running or self._loop is None or not self._clients:
            return
        self._loop.call_soon_threadsafe(self._enqueue_audio, pcm_bytes)

    def _enqueue_audio(self, pcm_bytes: bytes) -> None:
        for client in list(self._clients.values()):
            if client.queue.full():
                try:
                    client.queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                client.queue.put_nowait(pcm_bytes)
            except asyncio.QueueFull:
                pass

    def _notify_clients(self) -> None:
        if self._on_clients_changed:
            try:
                self._on_clients_changed(list(self._clients.values()))
            except Exception:
                pass

    @staticmethod
    def _parse_device_name(ua: str) -> str:
        ua_l = ua.lower()
        if "iphone" in ua_l:
            return "iPhone"
        if "ipad" in ua_l:
            return "iPad"
        if "android" in ua_l:
            return "Android"
        if "windows" in ua_l:
            return "Windows"
        if "macintosh" in ua_l or "mac os" in ua_l:
            return "Mac"
        return "Browser"

    async def _handle_index(self, request: web.Request) -> web.Response:
        return web.FileResponse(STATIC_DIR / "index.html")

    async def _handle_status(self, request: web.Request) -> web.Response:
        return web.json_response({
            "port": self.port,
            "ips": get_local_ips(),
            "sampleRate": self.sample_rate,
            "channels": self.channels,
            "level": round(self.current_level, 3),
            "clients": [
                {"id": c.client_id, "device": c.device_name, "ip": c.ip}
                for c in self._clients.values()
            ],
        })

    async def _handle_ws_sender(self, request: web.Request) -> web.WebSocketResponse:
        """Relay endpoint for Docker mode: accepts PCM frames from a PC sender."""
        ws = web.WebSocketResponse(heartbeat=15.0)
        await ws.prepare(request)
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                self._enqueue_audio(msg.data)
            elif msg.type == WSMsgType.TEXT:
                try:
                    cfg = json.loads(msg.data)
                    if cfg.get("type") == "config":
                        self.sample_rate = int(cfg.get("sampleRate", 48000))
                        self.channels = int(cfg.get("channels", 2))
                        await self._broadcast_config()
                except Exception:
                    pass
        return ws

    async def _handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=15.0)
        await ws.prepare(request)

        client_id = self._next_id
        self._next_id += 1
        ip = request.remote or "unknown"
        ua = request.headers.get("User-Agent", "")
        session = ClientSession(
            client_id=client_id,
            ip=ip,
            user_agent=ua,
            ws=ws,
            device_name=self._parse_device_name(ua),
        )
        self._clients[client_id] = session
        self._notify_clients()

        await ws.send_str(json.dumps({
            "type": "config",
            "sampleRate": self.sample_rate,
            "channels": self.channels,
            "format": "int16",
        }))

        async def sender() -> None:
            try:
                while not ws.closed:
                    chunk = await session.queue.get()
                    await ws.send_bytes(chunk)
            except (asyncio.CancelledError, ConnectionResetError, Exception):
                pass

        sender_task = asyncio.create_task(sender())

        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                        if data.get("type") == "ping":
                            await ws.send_str(json.dumps({"type": "pong", "ts": data.get("ts")}))
                    except Exception:
                        pass
                elif msg.type == WSMsgType.ERROR:
                    break
        finally:
            sender_task.cancel()
            self._clients.pop(client_id, None)
            self._notify_clients()

        return ws

    def _build_app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/", self._handle_index)
        app.router.add_get("/api/status", self._handle_status)
        app.router.add_get("/ws", self._handle_ws)
        app.router.add_get("/ws-sender", self._handle_ws_sender)
        app.router.add_static("/static/", STATIC_DIR, show_index=False)
        return app

    def start(self) -> None:
        if self._running:
            return
        ready_event = threading.Event()
        err_holder: List[Optional[Exception]] = [None]

        def run_loop() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._loop = loop
            app = self._build_app()

            async def startup() -> None:
                runner = web.AppRunner(app, access_log=None)
                await runner.setup()
                site = web.TCPSite(runner, "0.0.0.0", self.port)
                await site.start()
                self._runner = runner
                self._running = True

            try:
                loop.run_until_complete(startup())
                ready_event.set()
                loop.run_forever()
            except Exception as exc:
                err_holder[0] = exc
                ready_event.set()
            finally:
                if self._runner is not None:
                    loop.run_until_complete(self._runner.cleanup())
                loop.close()
                self._running = False

        self._thread = threading.Thread(target=run_loop, daemon=True)
        self._thread.start()
        ready_event.wait(timeout=5.0)
        if err_holder[0] is not None:
            raise err_holder[0]

    def stop(self) -> None:
        if not self._running or self._loop is None:
            return
        self._running = False
        self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self._clients.clear()
        self._notify_clients()

    def get_clients(self) -> List[ClientSession]:
        return list(self._clients.values())


def main_relay() -> None:
    parser = argparse.ArgumentParser(description="WiFi Speaker Relay Server")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    srv = AudioStreamServer(port=args.port)
    print(f"WiFi Speaker Relay running on http://0.0.0.0:{args.port}")
    web.run_app(srv._build_app(), host="0.0.0.0", port=args.port)


if __name__ == "__main__":
    main_relay()
