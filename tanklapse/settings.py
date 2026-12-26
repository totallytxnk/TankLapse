"""Persistent settings for TankLapse (hotkeys, last output, etc.)."""

from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

logger = logging.getLogger("tanklapse.settings")

DEFAULTS: dict[str, Any] = {
    "hotkey_toggle": "ctrl+shift+s",
    "hotkey_stitch": "ctrl+shift+t",
    "hotkey_show": "ctrl+shift+l",
    "hotkeys_enabled": True,
    "encode_mode": "crf",  # "crf" | "bitrate"
    "bitrate": "500k",
    "crf": 23,
    "fps": 30,
    "interval": 2.0,
    "auto_stitch": True,
    "format": "JPEG",
    "quality": 85,
    "output_dir": "",
    "monitor_index": 1,
}


def _user_config_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        if not base:
            base = str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "TankLapse"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "TankLapse"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / "tanklapse"
    return Path.home() / ".config" / "tanklapse"


def config_dir() -> Path:
    d = _user_config_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.exception("Failed to create config dir %s: %s", d, exc)
    return d


def settings_path() -> Path:
    return config_dir() / "settings.json"


def _legacy_settings_paths() -> list[Path]:
    paths: list[Path] = []
    try:
        if getattr(sys, "frozen", False):
            paths.append(Path(sys.executable).parent / "settings.json")
        else:
            paths.append(Path.cwd() / "settings.json")
    except Exception as exc:
        logger.exception("Failed to compute legacy paths: %s", exc)
    return paths


def load_settings() -> dict[str, Any]:
    data = dict(DEFAULTS)
    path = settings_path()
    try:
        if not path.is_file():
            # migrate legacy
            for lp in _legacy_settings_paths():
                if lp.is_file():
                    try:
                        with open(lp, encoding="utf-8") as f:
                            stored = json.load(f)
                        if isinstance(stored, dict):
                            data.update({k: v for k, v in stored.items() if k in DEFAULTS})
                            save_settings(data)
                            logger.info("Migrated settings from %s", lp)
                        break
                    except (OSError, json.JSONDecodeError, ValueError) as exc:
                        logger.exception("Legacy migration failed from %s: %s", lp, exc)
        if path.is_file():
            with open(path, encoding="utf-8") as f:
                stored = json.load(f)
            if isinstance(stored, dict):
                data.update({k: v for k, v in stored.items() if k in DEFAULTS})
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        logger.exception("Failed to load settings from %s: %s", path, exc)
    return data


def save_settings(data: dict[str, Any]) -> None:
    path = settings_path()
    try:
        merged = dict(DEFAULTS)
        merged.update({k: v for k, v in data.items() if k in DEFAULTS})
        d = path.parent
        d.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".settings_", dir=str(d))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(merged, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except Exception:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            raise
    except OSError as exc:
        logger.exception("Failed to save settings to %s: %s", path, exc)