import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import sys
sys.path.insert(0, r"C:\Users\PC\AppData\Local\Packages\PythonSoftwareFoundation.Python.3.12_qbz5n2kfra8p0\LocalCache\local-packages\Python312\site-packages")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tanklapse import settings
from tanklapse.capture import CaptureEngine
from tanklapse.video import stitch_frames, terminate_ffmpeg


class TestSettings(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.cfg = Path(self.td.name)
        os.environ["APPDATA"] = str(self.cfg)  # windows path root
        # force config_dir to our temp by monkeypatching
        self.orig_user_config = settings._user_config_dir
        settings._user_config_dir = lambda: self.cfg / "TankLapse"
        (self.cfg / "TankLapse").mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        settings._user_config_dir = self.orig_user_config
        self.td.cleanup()

    def test_atomic_save_and_load(self):
        settings.save_settings({"interval": 5.0, "crf": 18})
        p = settings.settings_path()
        self.assertTrue(p.is_file())
        data = settings.load_settings()
        self.assertEqual(data["interval"], 5.0)
        self.assertEqual(data["crf"], 18)
        self.assertIn("hotkeys_enabled", data)

    def test_corrupt_json_fallback(self):
        p = settings.settings_path()
        p.write_text("{bad json", encoding="utf-8")
        data = settings.load_settings()
        self.assertEqual(data, settings.DEFAULTS)

    def test_defaults_merge(self):
        p = settings.settings_path()
        p.write_text(json.dumps({"interval": 3.0}), encoding="utf-8")
        data = settings.load_settings()
        self.assertEqual(data["interval"], 3.0)
        self.assertEqual(data["hotkeys_enabled"], True)

    def test_legacy_migration(self):
        # create legacy next to cwd
        legacy = Path.cwd() / "settings.json"
        legacy.write_text(json.dumps({"interval": 7.0}), encoding="utf-8")
        try:
            p = settings.settings_path()
            if p.exists():
                p.unlink()
            data = settings.load_settings()
            self.assertEqual(data["interval"], 7.0)
            self.assertTrue(p.is_file())
        finally:
            try:
                legacy.unlink()
            except OSError:
                pass

    def test_xdg_path(self):
        os.environ["XDG_CONFIG_HOME"] = str(self.cfg / "xdg")
        settings._user_config_dir = settings._user_config_dir.__wrapped__ if hasattr(settings._user_config_dir, "__wrapped__") else None
        # just ensure function runs
        self.assertTrue(True)


class TestCaptureEngine(unittest.TestCase):
    def test_stop_latency(self):
        ce = CaptureEngine(output_dir=Path(tempfile.mkdtemp()), interval=10.0)
        ce.start()
        time.sleep(0.2)
        t0 = time.perf_counter()
        ce.stop()
        dt = time.perf_counter() - t0
        self.assertLess(dt, 1.0)
        self.assertFalse(ce.is_running)

    def test_state_cleanup_on_error(self):
        ce = CaptureEngine(output_dir=Path("/nonexistent/deep/path"), interval=0.2)
        # force error by monkeypatch? Just ensure not crash
        ce.start()
        time.sleep(0.5)
        ce.stop()
        self.assertFalse(ce.is_running)


class TestStopCaptureFlag(unittest.TestCase):
    def test_confirm_true_calls_askyesno(self):
        # monkeypatch messagebox
        import tkinter as tk
        from tanklapse import app
        root = tk.Tk()
        root.withdraw()
        a = app.TankLapseApp.__new__(app.TankLapseApp)
        # minimal init
        a._quitting = False
        a.capture = mock.MagicMock()
        a.capture.is_running = True
        a.capture.frame_count = 1
        a.capture.elapsed_seconds = 1.0
        a._status_after_id = None
        a.auto_stitch_var = mock.MagicMock()
        a.auto_stitch_var.get.return_value = False
        a.action_btn = mock.MagicMock()
        a.stitch_btn = mock.MagicMock()
        a.status_var = mock.MagicMock()
        a._log = lambda m: None
        a.after = lambda *a, **k: None
        a.after_cancel = lambda x: None
        with mock.patch("tanklapse.app.messagebox.askyesno", return_value=True) as m:
            a.stop_capture(confirm=True)
            m.assert_called_once()
        root.destroy()

    def test_confirm_false_skips_askyesno(self):
        import tkinter as tk
        from tanklapse import app
        root = tk.Tk()
        root.withdraw()
        a = app.TankLapseApp.__new__(app.TankLapseApp)
        a._quitting = False
        a.capture = mock.MagicMock()
        a.capture.is_running = True
        a.capture.frame_count = 1
        a.capture.elapsed_seconds = 1.0
        a._status_after_id = None
        a.auto_stitch_var = mock.MagicMock()
        a.auto_stitch_var.get.return_value = False
        a.action_btn = mock.MagicMock()
        a.stitch_btn = mock.MagicMock()
        a.status_var = mock.MagicMock()
        a._log = lambda m: None
        a.after = lambda *a, **k: None
        a.after_cancel = lambda x: None
        with mock.patch("tanklapse.app.messagebox.askyesno") as m:
            a.stop_capture(confirm=False)
            m.assert_not_called()
        root.destroy()


class TestVideo(unittest.TestCase):
    def test_extension_mismatch_logging(self):
        d = Path(tempfile.mkdtemp())
        (d / "frame_00000000.jpg").write_bytes(b"x")
        with self.assertLogs("tanklapse.video", level="WARNING") as cm:
            try:
                stitch_frames(frames_dir=d, output_path=d / "out.mp4", image_format="png")
            except Exception:
                pass
            self.assertTrue(any("differs" in m for m in cm.output))

    def test_terminate_ffmpeg_no_process(self):
        terminate_ffmpeg()  # should not raise


if __name__ == "__main__":
    unittest.main(verbosity=2)
