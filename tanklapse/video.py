"""
Video stitching module for TankLapse.

Uses system FFmpeg to turn sequential image frames into a high-framerate MP4.
Supports CRF (quality) or bitrate encode modes.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
import logging

logger = logging.getLogger("tanklapse.video")

_CURRENT_PROCESS: Optional[subprocess.Popen] = None


def check_ffmpeg() -> bool:
    """Return True if ffmpeg is available on PATH."""
    return shutil.which("ffmpeg") is not None


def _detect_extension(frames_dir: Path) -> str:
    """Look at actual files on disk to find the frame extension."""
    for ext in ("jpg", "jpeg", "png"):
        if list(frames_dir.glob(f"frame_*.{ext}")):
            return ext
    return "jpg"


def stitch_frames(
    frames_dir: Path,
    output_path: Path,
    fps: int = 30,
    image_format: str = "jpg",
    crf: int = 23,
    preset: str = "medium",
    encode_mode: str = "crf",
    bitrate: str = "500k",
    on_progress: Optional[Callable[[str], None]] = None,
) -> Path:
    """
    Stitch sequential frames into an MP4 using FFmpeg.

    encode_mode: "crf" (default) or "bitrate"
    bitrate: e.g. "100k", "1M" — no artificial minimum
    """
    if not check_ffmpeg():
        raise RuntimeError(
            "FFmpeg not found. Please install FFmpeg and ensure it is on your PATH.\n"
            "  Windows : https://ffmpeg.org/download.html or `winget install ffmpeg`\n"
            "  macOS   : `brew install ffmpeg`\n"
            "  Linux   : `sudo apt install ffmpeg` (or equivalent)"
        )

    global _CURRENT_PROCESS
    frames_dir = Path(frames_dir)
    output_path = Path(output_path)

    ext = _detect_extension(frames_dir)
    if ext == "jpeg":
        ext = "jpg"
    passed = (image_format or "").lower().lstrip(".")
    if passed and passed != ext:
        logger.warning("image_format %s differs from detected extension %s; using %s", passed, ext, ext)

    pattern = str(frames_dir / f"frame_%08d.{ext}")
    if not list(frames_dir.glob(f"frame_*.{ext}")):
        if list(frames_dir.glob("frame_*.jpeg")):
            ext = "jpeg"
            pattern = str(frames_dir / f"frame_%08d.{ext}")

    cmd = [
        "ffmpeg",
        "-y",
        "-framerate", str(fps),
        "-i", pattern,
        "-c:v", "libx264",
        "-preset", preset,
    ]

    if encode_mode == "bitrate":
        rate = (bitrate or "500k").strip()
        if not rate:
            rate = "500k"
        cmd += ["-b:v", rate, "-maxrate", rate, "-bufsize", _bufsize_for(rate)]
    else:
        cmd += ["-crf", str(crf)]

    cmd += [
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
        str(output_path),
    ]

    if on_progress:
        on_progress(f"Running: {' '.join(cmd)}")

    process = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        universal_newlines=True,
    )
    _CURRENT_PROCESS = process

    if process.stdout:
        for line in process.stdout:
            line = line.strip()
            if line and on_progress:
                on_progress(line)

    return_code = process.wait()
    _CURRENT_PROCESS = None
    if return_code != 0:
        raise RuntimeError(f"FFmpeg failed with exit code {return_code}")

    if not output_path.exists():
        raise RuntimeError("FFmpeg finished but output file was not created")

    return output_path


def _bufsize_for(rate: str) -> str:
    """Rough 2x bufsize from bitrate string like 500k / 1M."""
    rate = rate.strip().lower()
    try:
        if rate.endswith("k"):
            val = float(rate[:-1]) * 2
            return f"{int(val)}k"
        if rate.endswith("m"):
            val = float(rate[:-1]) * 2
            return f"{val:g}M"
        return str(int(float(rate) * 2))
    except ValueError:
        return "1000k"


def estimate_video_duration(frame_count: int, fps: int) -> float:
    if fps <= 0:
        return 0.0
    return frame_count / fps



def terminate_ffmpeg(timeout: float = 3.0) -> None:
    global _CURRENT_PROCESS
    proc = _CURRENT_PROCESS
    if proc is None:
        return
    try:
        proc.terminate()
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=timeout)
    except Exception as exc:
        logger.exception("Failed to terminate ffmpeg: %s", exc)
    finally:
        _CURRENT_PROCESS = None


def open_in_explorer(path: Path) -> None:
    """Open the system file manager with the file selected (Windows) or folder."""
    path = Path(path).resolve()
    try:
        if sys.platform == "win32":
            if path.is_file():
                subprocess.Popen(["explorer", "/select,", str(path)])
            else:
                subprocess.Popen(["explorer", str(path)])
        elif sys.platform == "darwin":
            if path.is_file():
                subprocess.Popen(["open", "-R", str(path)])
            else:
                subprocess.Popen(["open", str(path)])
        else:
            folder = path if path.is_dir() else path.parent
            subprocess.Popen(["xdg-open", str(folder)])
    except OSError:
        pass
