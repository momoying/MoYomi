from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

import ui
from module import automation
from module.diagnostics import ErrorScreenshotManager
from module.notifications import STATE_PATH


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class _Backend:
    def __init__(self, *, cached=None, captured=None, fail_write=False):
        self.cached = cached
        self.captured = captured
        self.fail_write = fail_write
        self.capture_calls = 0
        self.saved_frames = []

    def get_last_screenshot(self):
        return self.cached

    def take_screenshot(self):
        self.capture_calls += 1
        return self.captured

    def save_screenshot(self, output_path, frame=None):
        if self.fail_write:
            raise OSError("disk unavailable")
        self.saved_frames.append(frame)
        path = Path(output_path)
        path.write_bytes(b"png")
        return str(path)


class ErrorScreenshotTests(unittest.TestCase):
    def test_timed_capture_saves_fresh_frames_in_separate_runs(self):
        now = 0.0

        def advance(seconds):
            nonlocal now
            now += seconds

        frames = [np.full((3, 5, 3), i, dtype=np.uint8) for i in (30, 60, 90)]
        with (
            tempfile.TemporaryDirectory() as temp_dir,
            patch.object(automation, "__file__", str(Path(temp_dir) / "automation.py")),
            patch.dict(automation.config, screenshot_speed=.5),
            patch.object(automation.time, "monotonic", side_effect=lambda: now),
            patch.object(automation.time, "sleep", side_effect=advance),
            patch.object(automation, "take_screenshot", side_effect=frames) as capture,
        ):
            first = automation.capture_screenshots(.8)
            second = automation.capture_screenshots(.2)
            self.assertAlmostEqual(now, 1)
            self.assertNotEqual(first, second)
            self.assertEqual(first.parent, Path(temp_dir).resolve() / "截图")
            self.assertEqual(capture.call_count, 3)
            for directory, expected in ((first, frames[:2]), (second, frames[2:])):
                paths = sorted(directory.glob("*.png"))
                self.assertEqual(len(paths), len(expected))
                for path, frame in zip(paths, expected):
                    decoded = cv2.imdecode(np.frombuffer(path.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)
                    np.testing.assert_array_equal(decoded, frame)

    def test_manual_capture_stops_without_saving_an_inflight_frame(self):
        stop = threading.Event()
        first = np.full((3, 5, 3), 30, dtype=np.uint8)
        second = np.full_like(first, 60)
        attempts = iter((first, second, None))

        def capture():
            frame = next(attempts)
            if frame is None:
                stop.set()
                return np.full_like(first, 90)
            return frame

        with (
            tempfile.TemporaryDirectory() as temp_dir,
            patch.object(automation, "__file__", str(Path(temp_dir) / "automation.py")),
            patch.dict(automation.config, screenshot_speed=.5),
            patch.object(automation, "take_screenshot", side_effect=capture),
            patch.object(stop, "wait", return_value=False) as wait,
        ):
            directory = automation.capture_screenshots(stop_event=stop)
            paths = sorted(directory.glob("*.png"))
            self.assertEqual([path.name for path in paths], ["00001.png", "00002.png"])
            self.assertEqual(wait.call_count, 2)
            for path, frame in zip(paths, (first, second)):
                decoded = cv2.imdecode(np.frombuffer(path.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)
                np.testing.assert_array_equal(decoded, frame)

    def test_single_capture_takes_one_fresh_frame_without_waiting(self):
        with (
            tempfile.TemporaryDirectory() as temp_dir,
            patch.object(automation, "__file__", str(Path(temp_dir) / "automation.py")),
            patch.object(automation, "take_screenshot", return_value=np.zeros((3, 5, 3), dtype=np.uint8)) as capture,
            patch.object(automation.time, "sleep") as sleep,
        ):
            directory = automation.capture_screenshots(single=True)
            self.assertEqual([path.name for path in directory.iterdir()], ["00001.png"])
        capture.assert_called_once_with()
        sleep.assert_not_called()

    def test_failure_reporting_does_not_request_new_frame(self):
        backend = _Backend(captured="fresh")
        manager = ErrorScreenshotManager(backend=backend, warning=lambda _: None)
        self.assertIsNone(manager.save("task", "failed", capture_if_missing=False))
        self.assertEqual(backend.capture_calls, 0)

    def test_chinese_directory_and_filename_are_written_without_encoding_conversion(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir) / "报错截图"
            frame = np.full((12, 20, 3), 123, dtype=np.uint8)
            manager = ErrorScreenshotManager(backend=automation, directory=directory)
            saved = Path(manager.save("超鬼王刷票", "票数识别失败", frame=frame))
            self.assertTrue(saved.is_file())
            self.assertIn("超鬼王刷票_票数识别失败", saved.name)
            decoded = cv2.imdecode(np.frombuffer(saved.read_bytes(), dtype=np.uint8), cv2.IMREAD_COLOR)
            np.testing.assert_array_equal(decoded, frame)
            capture = object.__new__(automation._MuMuIpcCapture)
            capture.capture_frame = lambda: frame
            legacy_path = directory / "旧截图接口.png"
            self.assertEqual(capture.capture_to_file(str(legacy_path)), str(legacy_path))
            self.assertTrue(legacy_path.is_file())

    def test_cached_frame_is_preferred_and_filename_contains_context(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            backend = _Backend(cached="cached", captured="fresh")
            manager = ErrorScreenshotManager(
                backend=backend,
                directory=Path(temp_dir),
                keep_count=20,
            )
            saved = manager.save("merchant_task", "failed", attempt=2)

            self.assertIsNotNone(saved)
            self.assertEqual(backend.capture_calls, 0)
            self.assertEqual(backend.saved_frames, ["cached"])
            self.assertRegex(
                Path(saved).name,
                r"^merchant_task_failed_attempt_2_\d{8}_\d{6}_\d{3}\.png$",
            )

    def test_missing_cache_falls_back_to_live_capture(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            backend = _Backend(cached=None, captured="fresh")
            manager = ErrorScreenshotManager(
                backend=backend,
                directory=Path(temp_dir),
            )
            manager.save("task", "exception")
            self.assertEqual(backend.capture_calls, 1)
            self.assertEqual(backend.saved_frames, ["fresh"])

    def test_global_retention_and_zero_retention(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            backend = _Backend(cached="frame")
            manager = ErrorScreenshotManager(
                backend=backend,
                directory=directory,
                keep_count=2,
            )
            for index in range(3):
                path = directory / f"old_{index}.png"
                path.write_bytes(b"png")
                os.utime(path, (index + 1, index + 1))

            manager.prune()
            self.assertEqual(len(list(directory.glob("*.png"))), 2)
            self.assertIsNone(manager.save("task", "failed", keep_count=0))
            self.assertEqual(list(directory.glob("*.png")), [])

    def test_write_failure_is_non_fatal(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            warnings = []
            manager = ErrorScreenshotManager(
                backend=_Backend(cached="frame", fail_write=True),
                directory=Path(temp_dir),
                warning=warnings.append,
            )
            self.assertIsNone(manager.save("task", "failed"))
            self.assertTrue(any("写入失败" in warning for warning in warnings))


class RuntimeMigrationTests(unittest.TestCase):
    def test_old_screenshot_setting_is_migrated(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "settings.json"
            path.write_text(
                json.dumps({"timeout_screenshot_keep_count": 7}),
                encoding="utf-8",
            )
            settings = ui.load_ui_settings(path)
            self.assertEqual(settings["error_screenshot_keep_count"], 7)
            self.assertNotIn("timeout_screenshot_keep_count", settings)

    def test_serverchan_state_is_under_config(self):
        self.assertEqual(
            STATE_PATH,
            PROJECT_ROOT / "config" / "serverchan_notification_state.json",
        )


if __name__ == "__main__":
    unittest.main()
