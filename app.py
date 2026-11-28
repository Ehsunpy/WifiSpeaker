import io
import subprocess
import tkinter as tk
from tkinter import messagebox, ttk
from typing import List, Optional

import qrcode
from PIL import Image, ImageTk

from audio_capture import AudioDeviceInfo, LoopbackAudioCapture
from server import AudioStreamServer, ClientSession, get_local_ips


BG = "#0b0f19"
CARD = "#131a29"
BORDER = "#243047"
TEXT = "#f1f5f9"
MUTED = "#94a3b8"
ACCENT = "#38bdf8"
GREEN = "#22c55e"
RED = "#ef4444"


class WifiSpeakerApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("WiFi Speaker - اسپیکر وای‌فای")
        self.root.geometry("740x570")
        self.root.minsize(680, 520)
        self.root.configure(bg=BG)
        try:
            self.root.attributes("-alpha", 0.93)
        except Exception:
            pass

        self.port = 8765
        self.capture = LoopbackAudioCapture()
        self.server = AudioStreamServer(port=self.port)
        self.server.set_on_clients_changed(self._on_clients_changed_threadsafe)

        self.ips: List[str] = get_local_ips()
        self.devices: List[AudioDeviceInfo] = []
        self.qr_photo: Optional[ImageTk.PhotoImage] = None
        self.is_streaming = False

        self.ip_var = tk.StringVar(value=self.ips[0])
        self.device_var = tk.StringVar()
        self.channel_var = tk.StringVar(value="Stereo (کیفیت بالا)")
        self.status_var = tk.StringVar(value="در حال راه‌اندازی...")
        self.url_var = tk.StringVar(value=f"http://{self.ips[0]}:{self.port}")
        self.clients_var = tk.StringVar(value="هیچ گوشی متصل نیست")

        self._build_ui()
        self._load_devices()
        self._start_services()
        self._poll_meter()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self) -> None:
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TCombobox", fieldbackground="#1e293b", background="#1e293b", foreground=TEXT)

        # Header
        header = tk.Frame(self.root, bg=BG)
        header.pack(fill="x", padx=20, pady=(16, 10))

        tk.Label(
            header,
            text="🔊  WiFi Speaker  |  اسپیکر وای‌فای کامپیوتر",
            font=("Segoe UI", 14, "bold"),
            fg=TEXT,
            bg=BG,
        ).pack(side="left")

        self.status_lbl = tk.Label(
            header,
            textvariable=self.status_var,
            font=("Segoe UI", 9, "bold"),
            fg=GREEN,
            bg="#0f291e",
            padx=10,
            pady=4,
        )
        self.status_lbl.pack(side="right")

        # Main 2-column body
        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True, padx=20, pady=6)
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=2)
        body.rowconfigure(0, weight=1)

        # Left column: Controls & Status
        left = tk.Frame(body, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))

        pad = {"padx": 16, "pady": (10, 0)}

        tk.Label(left, text="۱. دستگاه خروجی صدای ویندوز (Loopback)", font=("Segoe UI", 9, "bold"), fg=MUTED, bg=CARD).pack(anchor="w", **pad)
        self.device_combo = ttk.Combobox(left, textvariable=self.device_var, state="readonly")
        self.device_combo.pack(fill="x", padx=16, pady=(4, 8))
        self.device_combo.bind("<<ComboboxSelected>>", lambda _e: self._restart_capture())

        tk.Label(left, text="۲. آدرس IP شبکه وای‌فای", font=("Segoe UI", 9, "bold"), fg=MUTED, bg=CARD).pack(anchor="w", padx=16, pady=(4, 0))
        self.ip_combo = ttk.Combobox(left, textvariable=self.ip_var, values=self.ips, state="readonly")
        self.ip_combo.pack(fill="x", padx=16, pady=(4, 8))
        self.ip_combo.bind("<<ComboboxSelected>>", lambda _e: self._update_qr())

        tk.Label(left, text="۳. حالت صدا", font=("Segoe UI", 9, "bold"), fg=MUTED, bg=CARD).pack(anchor="w", padx=16, pady=(4, 0))
        self.chan_combo = ttk.Combobox(
            left,
            textvariable=self.channel_var,
            values=["Stereo (کیفیت بالا)", "Mono (مصرف کمتر وای‌فای)"],
            state="readonly",
        )
        self.chan_combo.pack(fill="x", padx=16, pady=(4, 10))
        self.chan_combo.bind("<<ComboboxSelected>>", lambda _e: self._restart_capture())

        # Live VU meter
        tk.Label(left, text="سطح صدای در حال پخش از سیستم:", font=("Segoe UI", 9, "bold"), fg=MUTED, bg=CARD).pack(anchor="w", padx=16, pady=(4, 4))
        self.meter_canvas = tk.Canvas(left, height=14, bg="#0f172a", highlightthickness=0)
        self.meter_canvas.pack(fill="x", padx=16, pady=(0, 12))
        self.meter_bar = self.meter_canvas.create_rectangle(0, 0, 0, 14, fill=ACCENT, width=0)

        # Action buttons
        btn_row = tk.Frame(left, bg=CARD)
        btn_row.pack(fill="x", padx=16, pady=(2, 10))

        self.mute_btn = tk.Button(
            btn_row,
            text="🔇 بی‌صدا کردن",
            command=self._toggle_mute,
            bg="#1e293b",
            fg=TEXT,
            activebackground="#334155",
            activeforeground=TEXT,
            relief="flat",
            padx=12,
            pady=7,
            cursor="hand2",
        )
        self.mute_btn.pack(side="left", padx=(0, 8))

        tk.Button(
            btn_row,
            text="🔄 بروزرسانی دستگاه‌ها",
            command=self._refresh_all,
            bg="#1e293b",
            fg=TEXT,
            activebackground="#334155",
            activeforeground=TEXT,
            relief="flat",
            padx=12,
            pady=7,
            cursor="hand2",
        ).pack(side="left")

        # Connected devices box
        conn_box = tk.Frame(left, bg="#0f172a", highlightbackground=BORDER, highlightthickness=1)
        conn_box.pack(fill="both", expand=True, padx=16, pady=(4, 12))
        tk.Label(conn_box, text="گوشی‌های متصل:", font=("Segoe UI", 9, "bold"), fg=ACCENT, bg="#0f172a").pack(anchor="w", padx=10, pady=(8, 2))
        tk.Label(conn_box, textvariable=self.clients_var, font=("Segoe UI", 9), fg=TEXT, bg="#0f172a", justify="left").pack(anchor="w", padx=10, pady=(0, 8))

        # Future USB placeholder
        usb_box = tk.Frame(left, bg="#111827", highlightbackground="#1f2937", highlightthickness=1)
        usb_box.pack(fill="x", padx=16, pady=(0, 14))
        tk.Label(
            usb_box,
            text="🔌 اتصال با کابل USB (ADB / RNDIS)  —  نسخه آینده (به‌زودی)",
            font=("Segoe UI", 8),
            fg="#64748b",
            bg="#111827",
            pady=6,
        ).pack()

        # Right column: QR Code & Connect instructions
        right = tk.Frame(body, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        right.grid(row=0, column=1, sticky="nsew")

        tk.Label(
            right,
            text="اسکن با دوربین گوشی",
            font=("Segoe UI", 11, "bold"),
            fg=TEXT,
            bg=CARD,
        ).pack(pady=(16, 4))

        tk.Label(
            right,
            text="گوشی و کامپیوتر باید به یک وای‌فای وصل باشند",
            font=("Segoe UI", 8),
            fg=MUTED,
            bg=CARD,
        ).pack(pady=(0, 10))

        self.qr_label = tk.Label(right, bg="#ffffff", padx=8, pady=8)
        self.qr_label.pack(pady=4)

        url_entry = tk.Entry(
            right,
            textvariable=self.url_var,
            font=("Consolas", 10, "bold"),
            fg=ACCENT,
            bg="#0f172a",
            readonlybackground="#0f172a",
            relief="flat",
            justify="center",
            state="readonly",
        )
        url_entry.pack(fill="x", padx=18, pady=(12, 6), ipady=5)

        tk.Button(
            right,
            text="📋 کپی آدرس",
            command=self._copy_url,
            bg="#1e293b",
            fg=TEXT,
            activebackground="#334155",
            activeforeground=TEXT,
            relief="flat",
            pady=6,
            cursor="hand2",
        ).pack(fill="x", padx=18, pady=(0, 8))

        tk.Button(
            right,
            text="🛡 باز کردن پورت در فایروال ویندوز",
            command=self._open_firewall,
            bg="#1e293b",
            fg="#fcd34d",
            activebackground="#334155",
            activeforeground="#fcd34d",
            relief="flat",
            pady=6,
            cursor="hand2",
        ).pack(fill="x", padx=18, pady=(0, 12))

    def _load_devices(self) -> None:
        self.devices = self.capture.list_loopback_devices()
        names = [f"{d.name} ({d.sample_rate}Hz)" for d in self.devices]
        self.device_combo["values"] = names
        if self.devices:
            default_idx = 0
            for i, d in enumerate(self.devices):
                if d.is_default:
                    default_idx = i
                    break
            self.device_combo.current(default_idx)

    def _get_selected_device_index(self) -> Optional[int]:
        idx = self.device_combo.current()
        if 0 <= idx < len(self.devices):
            return self.devices[idx].index
        return None

    def _get_target_channels(self) -> int:
        return 1 if "Mono" in self.channel_var.get() else 2

    def _start_services(self) -> None:
        try:
            self.server.start()
            self._restart_capture()
            self._update_qr()
            self.status_var.set("فعال و آماده اتصال")
            self.status_lbl.configure(fg=GREEN, bg="#0f291e")
            self.is_streaming = True
        except Exception as exc:
            self.status_var.set("خطا در راه‌اندازی")
            self.status_lbl.configure(fg=RED, bg="#2f1215")
            messagebox.showerror("خطا", str(exc))

    def _restart_capture(self) -> None:
        dev_idx = self._get_selected_device_index()
        ch = self._get_target_channels()
        try:
            info = self.capture.start(
                device_index=dev_idx,
                target_channels=ch,
                on_audio=lambda data, lvl: self.server.broadcast_audio(data, lvl),
            )
            self.server.set_audio_format(info.sample_rate, ch)
        except Exception as exc:
            messagebox.showerror("خطای کارت صدا", str(exc))

    def _update_qr(self) -> None:
        ip = self.ip_var.get()
        url = f"http://{ip}:{self.port}"
        self.url_var.set(url)
        qr = qrcode.QRCode(box_size=5, border=2)
        qr.add_data(url)
        qr.make(fit=True)
        img = qr.make_image(fill_color="#0f172a", back_color="#ffffff").convert("RGB")
        img = img.resize((190, 190), Image.Resampling.NEAREST)
        self.qr_photo = ImageTk.PhotoImage(img)
        self.qr_label.configure(image=self.qr_photo)

    def _toggle_mute(self) -> None:
        self.capture.muted = not self.capture.muted
        if self.capture.muted:
            self.mute_btn.configure(text="🔊 وصل کردن صدا", fg="#fca5a5")
        else:
            self.mute_btn.configure(text="🔇 بی‌صدا کردن", fg=TEXT)

    def _refresh_all(self) -> None:
        self.ips = get_local_ips()
        self.ip_combo["values"] = self.ips
        if self.ip_var.get() not in self.ips and self.ips:
            self.ip_var.set(self.ips[0])
        self._update_qr()
        self._load_devices()
        self._restart_capture()

    def _copy_url(self) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(self.url_var.get())
        self.status_var.set("آدرس کپی شد!")
        self.root.after(1500, lambda: self.status_var.set("فعال و آماده اتصال"))

    def _open_firewall(self) -> None:
        cmd = (
            f'netsh advfirewall firewall add rule name="WiFi Speaker Port {self.port}" '
            f'dir=in action=allow protocol=TCP localport={self.port}'
        )
        try:
            res = subprocess.run(cmd, shell=True, capture_output=True, text=True)
            if res.returncode == 0:
                messagebox.showinfo("فایروال", f"پورت {self.port} با موفقیت در فایروال ویندوز باز شد.")
            else:
                # Elevate via PowerShell if admin required
                ps_cmd = f'Start-Process netsh -ArgumentList \'advfirewall firewall add rule name="WiFi Speaker Port {self.port}" dir=in action=allow protocol=TCP localport={self.port}\' -Verb RunAs'
                subprocess.run(["powershell", "-Command", ps_cmd])
        except Exception as exc:
            messagebox.showerror("خطا", f"امکان تنظیم خودکار فایروال نبود:\n{exc}")

    def _on_clients_changed_threadsafe(self, clients: List[ClientSession]) -> None:
        self.root.after(0, lambda: self._render_clients(clients))

    def _render_clients(self, clients: List[ClientSession]) -> None:
        if not clients:
            self.clients_var.set("هیچ گوشی متصل نیست")
        else:
            lines = [f"• {c.device_name}  ({c.ip})" for c in clients]
            self.clients_var.set("\n".join(lines))

    def _poll_meter(self) -> None:
        width = self.meter_canvas.winfo_width()
        if width > 1:
            fill_w = int(width * min(1.0, self.capture.current_level))
            self.meter_canvas.coords(self.meter_bar, 0, 0, fill_w, 14)
        self.root.after(45, self._poll_meter)

    def _on_close(self) -> None:
        self.capture.close()
        self.server.stop()
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    WifiSpeakerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
