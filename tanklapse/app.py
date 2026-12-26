#!/usr/bin/env python3
"""
TankLapse – Lightweight interval screenshot capture & timelapse utility.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import tkinter as tk
from datetime import datetime, timedelta
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Optional

from .capture import CaptureEngine
from .settings import load_settings, save_settings
from .video import (
    check_ffmpeg,
    stitch_frames,
    estimate_video_duration,
    open_in_explorer,
    terminate_ffmpeg,
)


def _resource_path(*parts: str) -> Path:
    """Resolve assets when running from source or frozen PyInstaller exe."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        base = Path(sys._MEIPASS)
    else:
        base = Path(__file__).resolve().parent.parent
    return base.joinpath(*parts)


def _truncate_path(path: str, max_len: int = 42) -> str:
    if len(path) <= max_len:
        return path
    keep = (max_len - 3) // 2
    return path[:keep] + "..." + path[-keep:]


class HotkeyEntry(ttk.Entry):
    """Click → press combo → records as ctrl+shift+s style string."""

    def __init__(self, master, textvariable: tk.StringVar, **kwargs):
        super().__init__(master, textvariable=textvariable, width=16, **kwargs)
        self._var = textvariable
        self._recording = False
        self.bind("<FocusIn>", self._start_record)
        self.bind("<FocusOut>", self._stop_record)
        self.bind("<KeyPress>", self._on_key)

    def _start_record(self, _event=None) -> None:
        self._recording = True
        self.configure(state="normal")
        self.delete(0, tk.END)
        self.insert(0, "press keys…")
        self.selection_range(0, tk.END)

    def _stop_record(self, _event=None) -> None:
        self._recording = False
        val = self._var.get().strip()
        if not val or val == "press keys…":
            self._var.set("ctrl+shift+s")

    def _on_key(self, event: tk.Event) -> str:
        if not self._recording:
            return "break"
        if event.keysym in ("Control_L", "Control_R", "Shift_L", "Shift_R",
                            "Alt_L", "Alt_R", "Super_L", "Super_R"):
            return "break"

        parts: list[str] = []
        if event.state & 0x4:
            parts.append("ctrl")
        if event.state & 0x1:
            parts.append("shift")
        if event.state & 0x8 or event.state & 0x20000:
            parts.append("alt")

        key = event.keysym.lower()
        # Normalise common names for the keyboard library
        key = {
            "space": "space",
            "return": "enter",
            "escape": "esc",
            "plus": "+",
            "minus": "-",
        }.get(key, key)
        if len(key) == 1 or key in (
            "space", "enter", "esc", "tab", "up", "down", "left", "right",
            "f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9", "f10", "f11", "f12",
        ) or key.startswith("f"):
            parts.append(key)
        else:
            parts.append(key)

        combo = "+".join(parts)
        self._var.set(combo)
        self.delete(0, tk.END)
        self.insert(0, combo)
        self._recording = False
        self.master.focus_set()  # leave the entry
        return "break"


class TankLapseApp(tk.Tk):
    def __init__(self):
        super().__init__()

        self.title("TankLapse")
        self.geometry("440x520")
        self.minsize(400, 460)
        self.resizable(True, True)

        self._cfg = load_settings()

        # State
        self.capture: Optional[CaptureEngine] = None
        self.frames_dir: Optional[Path] = None
        self._status_after_id: Optional[str] = None
        self._full_output_path = ""
        self._tray_icon = None
        self._hotkeys_registered = False
        self._quitting = False

        self.format_var = tk.StringVar(value=self._cfg.get("format", "JPEG"))
        self.quality_var = tk.IntVar(value=int(self._cfg.get("quality", 85)))
        self.encode_mode_var = tk.StringVar(value=self._cfg.get("encode_mode", "crf"))
        self.bitrate_var = tk.StringVar(value=str(self._cfg.get("bitrate", "500k")))
        self.hk_toggle_var = tk.StringVar(value=self._cfg.get("hotkey_toggle", "ctrl+shift+s"))
        self.hk_stitch_var = tk.StringVar(value=self._cfg.get("hotkey_stitch", "ctrl+shift+t"))
        self.hk_show_var = tk.StringVar(value=self._cfg.get("hotkey_show", "ctrl+shift+l"))
        self.hotkeys_enabled_var = tk.BooleanVar(value=bool(self._cfg.get("hotkeys_enabled", True)))

        self._set_window_icon()
        self._build_ui()
        self._refresh_monitors()
        self._update_ffmpeg_status()
        self._apply_saved_prefs()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(200, self._setup_tray)
        self.after(400, self._register_hotkeys)

    # ------------------------------------------------------------------ paths / icon
    def _set_window_icon(self) -> None:
        ico = _resource_path("assets", "icon.ico")
        png = _resource_path("assets", "icon.png")
        try:
            if ico.is_file() and sys.platform == "win32":
                self.iconbitmap(str(ico))
            elif png.is_file():
                img = tk.PhotoImage(file=str(png))
                self.iconphoto(True, img)
                self._icon_photo = img  # keep ref
        except Exception:
            pass

    def _apply_saved_prefs(self) -> None:
        out = self._cfg.get("output_dir") or ""
        if out and Path(out).exists():
            self._set_output(out)
        else:
            videos = Path.home() / "Videos" / "TankLapse"
            docs = Path.home() / "Documents" / "TankLapse"
            default_dir = videos if (Path.home() / "Videos").exists() else docs
            self._set_output(str(default_dir))

        self.interval_var.set(float(self._cfg.get("interval", 2.0)))
        self.fps_var.set(int(self._cfg.get("fps", 30)))
        self.crf_var.set(int(self._cfg.get("crf", 23)))
        self.auto_stitch_var.set(bool(self._cfg.get("auto_stitch", True)))

        saved_idx = int(self._cfg.get("monitor_index", 1))
        for i, v in enumerate(self.monitor_combo["values"]):
            try:
                if int(str(v).split()[0]) == saved_idx:
                    self.monitor_combo.current(i)
                    break
            except Exception:
                logging.exception("Monitor restore failed")

    def _persist(self) -> None:
        save_settings({
            "hotkey_toggle": self.hk_toggle_var.get().strip().lower(),
            "hotkey_stitch": self.hk_stitch_var.get().strip().lower(),
            "hotkey_show": self.hk_show_var.get().strip().lower(),
            "hotkeys_enabled": self.hotkeys_enabled_var.get(),
            "encode_mode": self.encode_mode_var.get(),
            "bitrate": self.bitrate_var.get().strip(),
            "crf": self.crf_var.get(),
            "fps": self.fps_var.get(),
            "interval": self.interval_var.get(),
            "auto_stitch": self.auto_stitch_var.get(),
            "format": self.format_var.get(),
            "quality": self.quality_var.get(),
            "output_dir": self._full_output_path,
            "monitor_index": self._get_monitor_index(),
        })

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        main = ttk.Frame(self, padding=(10, 8))
        main.pack(fill=tk.BOTH, expand=True)

        out_row = ttk.Frame(main)
        out_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(out_row, text="Output", width=9, anchor=tk.W).pack(side=tk.LEFT)
        self.output_display = tk.StringVar()
        ttk.Entry(out_row, textvariable=self.output_display, state="readonly").pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4)
        )
        ttk.Button(out_row, text="…", width=3, command=self._browse_folder).pack(side=tk.RIGHT)

        cap = ttk.Frame(main)
        cap.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(cap, text="Interval (s)", width=9, anchor=tk.W).pack(side=tk.LEFT)
        self.interval_var = tk.DoubleVar(value=2.0)
        ttk.Spinbox(cap, from_=0.2, to=3600, increment=0.5,
                    textvariable=self.interval_var, width=6).pack(side=tk.LEFT, padx=(0, 12))
        ttk.Label(cap, text="Monitor").pack(side=tk.LEFT)
        self.monitor_var = tk.StringVar()
        self.monitor_combo = ttk.Combobox(cap, textvariable=self.monitor_var,
                                          state="readonly", width=18)
        self.monitor_combo.pack(side=tk.LEFT, padx=(4, 0))

        vid = ttk.Frame(main)
        vid.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(vid, text="FPS", width=9, anchor=tk.W).pack(side=tk.LEFT)
        self.fps_var = tk.IntVar(value=30)
        ttk.Spinbox(vid, from_=1, to=120, textvariable=self.fps_var, width=6).pack(
            side=tk.LEFT, padx=(0, 12)
        )
        ttk.Label(vid, text="CRF").pack(side=tk.LEFT)
        self.crf_var = tk.IntVar(value=23)
        ttk.Spinbox(vid, from_=0, to=51, textvariable=self.crf_var, width=6).pack(
            side=tk.LEFT, padx=(4, 12)
        )
        self.auto_stitch_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(vid, text="Auto-stitch", variable=self.auto_stitch_var).pack(side=tk.LEFT)

        # Advanced
        self.adv_visible = tk.BooleanVar(value=False)
        self.adv_toggle = ttk.Checkbutton(
            main, text="Advanced", variable=self.adv_visible, command=self._toggle_advanced
        )
        self.adv_toggle.pack(anchor=tk.W, pady=(2, 0))

        self.adv_frame = ttk.Frame(main)

        # Format / quality row
        row_fq = ttk.Frame(self.adv_frame)
        row_fq.pack(fill=tk.X, pady=2)
        ttk.Label(row_fq, text="Format", width=9, anchor=tk.W).pack(side=tk.LEFT)
        ttk.Combobox(row_fq, textvariable=self.format_var, values=["JPEG", "PNG"],
                     state="readonly", width=6).pack(side=tk.LEFT, padx=(0, 12))
        ttk.Label(row_fq, text="Quality").pack(side=tk.LEFT)
        ttk.Spinbox(row_fq, from_=1, to=100, textvariable=self.quality_var, width=6).pack(
            side=tk.LEFT, padx=(4, 0)
        )

        # Encode mode
        row_enc = ttk.Frame(self.adv_frame)
        row_enc.pack(fill=tk.X, pady=2)
        ttk.Label(row_enc, text="Encode", width=9, anchor=tk.W).pack(side=tk.LEFT)
        ttk.Radiobutton(row_enc, text="CRF", variable=self.encode_mode_var,
                        value="crf").pack(side=tk.LEFT)
        ttk.Radiobutton(row_enc, text="Bitrate", variable=self.encode_mode_var,
                        value="bitrate").pack(side=tk.LEFT, padx=(8, 4))
        ttk.Entry(row_enc, textvariable=self.bitrate_var, width=8).pack(side=tk.LEFT)

        # Hotkeys enabled toggle
        row_hke = ttk.Frame(self.adv_frame)
        row_hke.pack(fill=tk.X, pady=2)
        ttk.Checkbutton(row_hke, text="Enable global shortcuts", variable=self.hotkeys_enabled_var,
                        command=self._on_hotkeys_toggle).pack(side=tk.LEFT)
        row_hk1.pack(fill=tk.X, pady=2)
        ttk.Label(row_hk1, text="Start/Stop", width=9, anchor=tk.W).pack(side=tk.LEFT)
        HotkeyEntry(row_hk1, textvariable=self.hk_toggle_var).pack(side=tk.LEFT)
        ttk.Button(row_hk1, text="Apply", width=6,
                   command=self._register_hotkeys).pack(side=tk.LEFT, padx=(6, 0))

        row_hk2 = ttk.Frame(self.adv_frame)
        row_hk2.pack(fill=tk.X, pady=2)
        ttk.Label(row_hk2, text="Stitch", width=9, anchor=tk.W).pack(side=tk.LEFT)
        HotkeyEntry(row_hk2, textvariable=self.hk_stitch_var).pack(side=tk.LEFT)

        row_hk3 = ttk.Frame(self.adv_frame)
        row_hk3.pack(fill=tk.X, pady=2)
        ttk.Label(row_hk3, text="Show/Hide", width=9, anchor=tk.W).pack(side=tk.LEFT)
        HotkeyEntry(row_hk3, textvariable=self.hk_show_var).pack(side=tk.LEFT)

        # Actions
        self.actions = ttk.Frame(main)
        self.actions.pack(fill=tk.X, pady=(8, 6))
        self.action_btn = ttk.Button(self.actions, text="Start", command=self._toggle_capture)
        self.action_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        self.stitch_btn = ttk.Button(self.actions, text="Stitch", command=self._manual_stitch, width=10)
        self.stitch_btn.pack(side=tk.RIGHT)

        # Status
        status = ttk.Frame(main)
        status.pack(fill=tk.BOTH, expand=True)
        info = ttk.Frame(status)
        info.pack(fill=tk.X)
        self.status_var = tk.StringVar(value="Ready")
        ttk.Label(info, textvariable=self.status_var).pack(side=tk.LEFT)
        self.frames_var = tk.StringVar(value="0 frames")
        ttk.Label(info, textvariable=self.frames_var).pack(side=tk.RIGHT)
        self.elapsed_var = tk.StringVar(value="00:00:00")
        ttk.Label(info, textvariable=self.elapsed_var, foreground="#666").pack(
            side=tk.RIGHT, padx=(0, 10)
        )
        self.ffmpeg_var = tk.StringVar()
        ttk.Label(status, textvariable=self.ffmpeg_var, foreground="#888",
                  font=("Segoe UI", 8)).pack(anchor=tk.W, pady=(2, 2))
        self.log = tk.Text(status, height=8, wrap=tk.WORD, state=tk.DISABLED,
                           font=("Consolas", 8), relief=tk.FLAT, background="#f5f5f5")
        self.log.pack(fill=tk.BOTH, expand=True)

    def _toggle_advanced(self) -> None:
        if self.adv_visible.get():
            self.adv_frame.pack(fill=tk.X, pady=(0, 4), after=self.adv_toggle)
        else:
            self.adv_frame.pack_forget()

    # ------------------------------------------------------------------ tray
    def _setup_tray(self) -> None:
        try:
            import pystray
            from PIL import Image
        except ImportError:
            self._log("pystray not installed – tray disabled")
            return

        icon_path = _resource_path("assets", "icon.png")
        try:
            image = Image.open(icon_path)
        except Exception:
            image = Image.new("RGB", (64, 64), color=(30, 30, 30))

        menu = pystray.Menu(
            pystray.MenuItem("Show", self._tray_show, default=True),
            pystray.MenuItem("Start/Stop", self._tray_toggle),
            pystray.MenuItem("Stitch", self._tray_stitch),
            pystray.MenuItem("Open output", self._tray_open_output),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", self._tray_quit),
        )
        self._tray_icon = pystray.Icon("TankLapse", image, "TankLapse", menu)
        threading.Thread(target=self._tray_icon.run, daemon=True).start()

    def _tray_show(self, _icon=None, _item=None) -> None:
        self.after(0, self._show_window)

    def _tray_toggle(self, _icon=None, _item=None) -> None:
        self.after(0, self._toggle_capture)

    def _tray_stitch(self, _icon=None, _item=None) -> None:
        self.after(0, self._manual_stitch)

    def _tray_open_output(self, _icon=None, _item=None) -> None:
        self.after(0, lambda: open_in_explorer(Path(self._full_output_path)))

    def _tray_quit(self, _icon=None, _item=None) -> None:
        self.after(0, self._quit_app)

    def _show_window(self) -> None:
        self.deiconify()
        self.lift()
        self.focus_force()

    def _hide_to_tray(self) -> None:
        self.withdraw()

    def _on_close(self) -> None:
        # X → tray, not quit
        self._hide_to_tray()

    def _quit_app(self) -> None:
        self._quitting = True
        self._persist()
        if self.capture and self.capture.is_running:
            self.capture.stop()
        self._unregister_hotkeys()
        terminate_ffmpeg()
        if self._tray_icon is not None:
            try:
                self._tray_icon.stop()
            except Exception as exc:
                logging.exception("Tray teardown failed: %s", exc)
        try:
            self.destroy()
        except Exception as exc:
            logging.exception("Destroy failed: %s", exc)

    # ------------------------------------------------------------------ hotkeys
    def _register_hotkeys(self) -> None:
        self._unregister_hotkeys()
        if not self.hotkeys_enabled_var.get():
            self._log("Global shortcuts disabled")
            self._persist()
            return
        try:
            import keyboard
        except ImportError:
            self._log("keyboard not installed – hotkeys disabled")
            return

        try:
            t = self.hk_toggle_var.get().strip().lower() or "ctrl+shift+s"
            s = self.hk_stitch_var.get().strip().lower() or "ctrl+shift+t"
            h = self.hk_show_var.get().strip().lower() or "ctrl+shift+l"
            keyboard.add_hotkey(t, lambda: self.after(0, lambda: self._toggle_capture_hotkey()))
            keyboard.add_hotkey(s, lambda: self.after(0, self._manual_stitch))
            keyboard.add_hotkey(h, lambda: self.after(0, self._toggle_visibility))
            self._hotkeys_registered = True
            self._log(f"Hotkeys  {t}  |  {s}  |  {h}")
            self._persist()
        except Exception as exc:
            logging.exception("Hotkey registration failed")
            self._log(f"Hotkey error: {exc}")

    def _on_hotkeys_toggle(self) -> None:
        if self.hotkeys_enabled_var.get():
            self._register_hotkeys()
        else:
            self._unregister_hotkeys()
            self._log("Global shortcuts disabled")
            self._persist()

    def _toggle_capture_hotkey(self) -> None:
        self._toggle_capture_via_hotkey()

    def _toggle_capture_via_hotkey(self) -> None:
        if self.capture and self.capture.is_running:
            self.stop_capture(confirm=False)
        else:
            self._start_capture()

    def _unregister_hotkeys(self) -> None:
        if not self._hotkeys_registered:
            return
        try:
            import keyboard
            keyboard.unhook_all_hotkeys()
        except Exception as exc:
            logging.exception("Hotkey unregistration failed: %s", exc)
        self._hotkeys_registered = False

    def _toggle_visibility(self) -> None:
        if self.state() == "withdrawn":
            self._show_window()
        else:
            self._hide_to_tray()

    # ------------------------------------------------------------------ helpers
    def _set_output(self, path: str) -> None:
        self._full_output_path = path
        self.output_display.set(_truncate_path(path))

    def _log(self, msg: str) -> None:
        self.log.configure(state=tk.NORMAL)
        self.log.insert(tk.END, msg + "\n")
        self.log.see(tk.END)
        self.log.configure(state=tk.DISABLED)

    def _browse_folder(self) -> None:
        path = filedialog.askdirectory(title="Output folder")
        if path:
            self._set_output(path)
            self._persist()

    def _refresh_monitors(self) -> None:
        try:
            monitors = CaptureEngine.list_monitors()
            values = [f"{m['index']}  {m['width']}×{m['height']}" for m in monitors]
            self.monitor_combo["values"] = values
            if values:
                self.monitor_combo.current(0)
        except Exception as exc:
            self._log(f"Monitors: {exc}")
            self.monitor_combo["values"] = ["1"]
            self.monitor_combo.current(0)

    def _update_ffmpeg_status(self) -> None:
        if check_ffmpeg():
            self.ffmpeg_var.set("FFmpeg OK")
        else:
            self.ffmpeg_var.set("FFmpeg missing – install to enable stitch")

    def _get_monitor_index(self) -> int:
        sel = self.monitor_var.get()
        try:
            idx = int(sel.split()[0])
        except Exception:
            idx = int(self._cfg.get("monitor_index", 1))
        # validate against available monitors
        try:
            mons = CaptureEngine.list_monitors()
            valid = {m["index"] for m in mons}
            if idx not in valid:
                if 1 in valid:
                    idx = 1
                elif valid:
                    idx = sorted(valid)[0]
                else:
                    idx = 0
        except Exception as exc:
            logging.exception("Monitor enumeration failed: %s", exc)
        return idx

    # ------------------------------------------------------------------ capture
    def _toggle_capture(self) -> None:
        if self.capture and self.capture.is_running:
            self.stop_capture(confirm=True)
        else:
            self._start_capture()

    def _start_capture(self) -> None:
        out = Path(self._full_output_path).expanduser()
        if not out:
            messagebox.showerror("Error", "Choose an output folder.")
            return

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.frames_dir = out / f"session_{timestamp}"
        self.frames_dir.mkdir(parents=True, exist_ok=True)

        self.capture = CaptureEngine(
            output_dir=self.frames_dir,
            interval=self.interval_var.get(),
            monitor=self._get_monitor_index(),
            image_format=self.format_var.get(),
            jpeg_quality=self.quality_var.get(),
            on_frame=self._on_frame,
            on_error=self._on_capture_error,
        )
        self.capture.start()

        self.action_btn.configure(text="Stop")
        self.stitch_btn.configure(state=tk.DISABLED)
        self.status_var.set("Capturing")
        self._log(f"Start  {self.interval_var.get()}s  →  {self.frames_dir.name}")
        self._persist()
        self._poll_status()

    def stop_capture(self, confirm: bool = False) -> None:
        if confirm:
            if not messagebox.askyesno("Stop capture", "Stop the current capture session?"):
                return
        if not self.capture:
            return

        self.capture.stop()
        self.action_btn.configure(text="Start")
        self.stitch_btn.configure(state=tk.NORMAL)

        frames = self.capture.frame_count
        elapsed = self.capture.elapsed_seconds
        self.status_var.set("Stopped")
        self._log(f"Stop   {frames} frames  {timedelta(seconds=int(elapsed))}")

        if self._status_after_id:
            self.after_cancel(self._status_after_id)
            self._status_after_id = None

        if self.auto_stitch_var.get() and frames > 0:
            self._do_stitch()

    def _on_frame(self, count: int, path: Path) -> None:
        self.after(0, lambda: self.frames_var.set(f"{count} frames"))

    def _on_capture_error(self, exc: Exception) -> None:
        self.after(0, lambda: self._log(f"Error  {exc}"))

    def _poll_status(self) -> None:
        if self.capture and self.capture.is_running:
            elapsed = int(self.capture.elapsed_seconds)
            self.elapsed_var.set(str(timedelta(seconds=elapsed)))
            self._status_after_id = self.after(500, self._poll_status)

    # ------------------------------------------------------------------ stitch
    def _manual_stitch(self) -> None:
        if self.frames_dir and self.frames_dir.exists():
            self._do_stitch()
        else:
            folder = filedialog.askdirectory(title="Frames folder")
            if folder:
                self.frames_dir = Path(folder)
                self._do_stitch()

    def _do_stitch(self) -> None:
        if not self.frames_dir or not self.frames_dir.exists():
            messagebox.showerror("Error", "No frames folder.")
            return

        frames = sorted(self.frames_dir.glob("frame_*.*"))
        if not frames:
            messagebox.showerror("Error", "No frame_*.jpg/png found.")
            return

        fps = self.fps_var.get()
        crf = self.crf_var.get()
        mode = self.encode_mode_var.get()
        bitrate = self.bitrate_var.get().strip() or "500k"
        fmt = self.format_var.get().lower()
        if fmt == "jpeg":
            fmt = "jpg"

        out_name = f"timelapse_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{fps}fps.mp4"
        output_path = self.frames_dir.parent / out_name

        duration = estimate_video_duration(len(frames), fps)
        self.status_var.set("Stitching…")
        enc = f"bitrate {bitrate}" if mode == "bitrate" else f"CRF {crf}"
        self._log(f"Stitch {len(frames)} frames @ {fps}fps ({enc})")
        self.action_btn.configure(state=tk.DISABLED)
        self.stitch_btn.configure(state=tk.DISABLED)

        def worker():
            try:
                result = stitch_frames(
                    frames_dir=self.frames_dir,
                    output_path=output_path,
                    fps=fps,
                    image_format=fmt,
                    crf=crf,
                    encode_mode=mode,
                    bitrate=bitrate,
                    on_progress=lambda line: (None if self._quitting else self.after(0, lambda l=line: self._log(l))),
                )
                if not self._quitting:
                    self.after(0, lambda: self._stitch_done(result, len(frames), duration))
            except Exception as exc:
                if not self._quitting:
                    self.after(0, lambda: self._stitch_failed(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _stitch_done(self, path: Path, frame_count: int, duration: float) -> None:
        self.status_var.set("Done")
        self._log(f"OK     {path.name}  ({frame_count}f / {duration:.1f}s)")
        self.action_btn.configure(state=tk.NORMAL, text="Start")
        self.stitch_btn.configure(state=tk.NORMAL)
        open_in_explorer(path)

    def _stitch_failed(self, exc: Exception) -> None:
        self.status_var.set("Failed")
        self._log(f"Fail   {exc}")
        self.action_btn.configure(state=tk.NORMAL, text="Start")
        self.stitch_btn.configure(state=tk.NORMAL)
        messagebox.showerror("Stitch failed", str(exc))


def main() -> None:
    import logging
    from logging.handlers import RotatingFileHandler
    from .settings import config_dir
    d = config_dir()
    handler = RotatingFileHandler(d / "tanklapse.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    app = TankLapseApp()
    app.mainloop()


if __name__ == "__main__":
    main()
