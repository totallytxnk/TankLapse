"""Persistent settings for TankLapse (hotkeys, last output, etc.)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


DEFAULTS: dict[str, Any] = {
    "hotkey_toggle": "ctrl+shift+s",
    "hotkey_stitch": "ctrl+shift+t",
    "hotkey_show": "ctrl+shift+l",
    "encode_mode": "crf",  # "crf" | "bitrate"
    "bitrate": "500k",
    "crf": 23,
    "fps": 30,
    "interval": 2.0,
    "auto_stitch": True,
    "format": "JPEG",
    "quality": 85,
    "output_dir": "",
}


def settings_path() -> Path:
    """settings.json next to the exe when frozen, else in project/cwd."""
    import sys

    if getattr(sys, "frozen", False):
        base = Path(sys.executable).parent
    else:
        base = Path.cwd()
    return base / "settings.json"


def load_settings() -> dict[str, Any]:
    path = settings_path()
    data = dict(DEFAULTS)
    if path.is_file():
        try:
            with open(path, encoding="utf-8") as f:
                stored = json.load(f)
            if isinstance(stored, dict):
                data.update({k: v for k, v in stored.items() if k in DEFAULTS})
        except (OSError, json.JSONDecodeError):
            pass
    return data


def save_settings(data: dict[str, Any]) -> None:
    path = settings_path()
    try:
        merged = dict(DEFAULTS)
        merged.update({k: v for k, v in data.items() if k in DEFAULTS})
        with open(path, "w", encoding="utf-8") as f:
            json.dump(merged, f, indent=2)
    except OSError:
        pass
