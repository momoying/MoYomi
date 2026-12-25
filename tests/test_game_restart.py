"""离线验证前台探测、实例保护与重开后的任务续跑。"""

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from module import automation, startup
from module.game_restart import GameExited, GameSession
from module.task_execution import (
    ExecutionReport, ScreenshotUnavailable, TaskCancelled, record_frame, report_game_stall, run_task_call,
)
from ui_app.tool_sessions import restart_failed_tool


GAME = "com.netease.onmyoji.wyzymnqsd_cps"
HOME = "app.lawnchair"
COMPONENT = GAME + "/com.netease.onmyoji.tag2"


class GameSessionTests(unittest.TestCase):
    def setUp(self):
        self.stop = threading.Event()
        self.session = GameSession("fake-adb", "fake-port", "0")
        self.cmd = self.enterContext(patch("module.game_restart.subprocess.run"))
        self.focus = HOME
        self.installed = [GAME]
        self.component = COMPONENT
        self.started = []

        def shell(argv, **kwargs):
            self.assertEqual(argv[:4], ["fake-adb", "-s", "fake-port", "shell"])
            args = argv[4:]
            if args[0].startswith("dumpsys"):
                title = self.focus if self.focus.startswith("Application ") else self.focus + "/.Main"
                data = f"mCurrentFocus=Window{{123 u0 {title}}}"
            elif args[0] == "pm":
                data = "\n".join("package:" + x for x in self.installed)
            elif args[0] == "cmd":
                data = HOME + "/.Launcher" if args[-1].endswith(".HOME") else self.component
            elif args[:3] == ["am", "start", "-S"]:
                self.started.append(args[-1])
                self.focus = GAME
                data = "Starting"
            else:
                self.fail(args)
            return SimpleNamespace(returncode=0, stdout=data, stderr="")

        self.cmd.side_effect = shell

    def test_desktop_even_when_game_service_alive(self):
        self.session.restart(self.stop, only_if_exited=True)
        self.assertEqual(self.started, [COMPONENT])
        self.assertEqual(self.session.game, GAME)

    def test_use_seen_package_among_several_and_check_foreground_after_start(self):
        self.installed.append("com.netease.onmyoji")
        self.focus = GAME
        self.session.next_probe = 0
        self.session.probe()
        self.focus = HOME
        self.session.restart(self.stop)
        self.assertEqual(self.started, [COMPONENT])
        self.assertIn("mCurrentFocus", self.cmd.call_args.args[0][-1])

    def test_no_cross_app_or_ambiguous_restart(self):
        for focus, installed, component in [
            ("com.android.systemui", [GAME], COMPONENT),
            ("Application Not Responding: com.android.systemui", [GAME], COMPONENT),
            ("Application Error: " + GAME + ":push", [GAME], COMPONENT),
            (HOME, [GAME, "com.netease.onmyoji"], COMPONENT),
            (HOME, ["com.netease.onmyojitest"], COMPONENT),
            (GAME, [GAME], "other.game/.Activity"),
        ]:
            self.focus, self.installed, self.component = focus, installed, component
            with self.assertRaises(OSError):
                self.session.restart(self.stop)
        self.assertEqual(self.started, [])

    def test_android_error_must_identify_the_game(self):
        for title in ("Application Error: ", "Application Not Responding: "):
            self.focus = title + GAME
            self.session.next_probe = 0
            with self.assertRaises(GameExited):
                self.session.probe()
            self.session.restart(self.stop, only_if_exited=True)
        self.assertEqual(self.started, [COMPONENT, COMPONENT])

    def test_startup_does_not_stop_an_active_game(self):
        self.focus = GAME
        with self.assertRaises(OSError):
            self.session.restart(self.stop, only_if_exited=True)
        self.assertEqual(self.started, [])

    def test_stalled_game_in_foreground_restarts(self):
        self.focus = GAME
        self.session.restart(self.stop)
        self.assertEqual(self.started, [COMPONENT])

    def test_stop_and_stale_binding_do_not_send_start(self):
        self.stop.set()
        with self.assertRaises(TaskCancelled):
            self.session.restart(self.stop)
        with patch.multiple(automation, adb_path="fake-adb", adb_port="fake-port",
                            _game_session=self.session, _adb_connected_key=self.session.target[:2]), \
             patch.dict(automation.config, mumu_index="0"), \
             patch.object(automation, "discover_running_mumu_instances", return_value=[
                 {"index": "1", "adb_port": "fake-port"}]), \
             patch.object(automation, "resolve_mumu_manager_path", return_value=Mock(is_file=lambda: True)):
            with self.assertRaisesRegex(OSError, "绑定已失效"):
                automation.restart_game()
        self.cmd.assert_not_called()

    def test_probe_throttles_and_requires_two_desktop_checks(self):
        self.session.next_probe = 0
        with patch("module.game_restart.time.monotonic", side_effect=[0, .1, 1, 2, 9, 10]):
            self.session.probe()
            self.session.probe()
            self.assertEqual(self.cmd.call_count, 2)
            self.focus = GAME
            self.session.probe()
            self.focus = HOME
            self.session.probe()
            self.session.probe()
            with self.assertRaises(GameExited):
                self.session.probe()

    def test_capture_never_queries_foreground_even_when_probe_is_due(self):
        backend = automation.create_session()
        backend.config.update(screenshot_speed=0, mumu_index="0")
        backend.adb_path, backend.adb_port = self.session.target[:2]
        backend._game_session = self.session
        backend._adb_connected_key = self.session.target[:2]
        backend._capture_frame = Mock(return_value=object())
        self.session.next_probe = 0
        backend.take_screenshot()
        _, report = run_task_call(lambda: [backend.take_screenshot() for _ in range(20)])
        self.assertIsNone(report.exception)
        self.assertEqual(backend._capture_frame.call_count, 21)
        self.cmd.assert_not_called()
        self.session.next_probe = float("inf")
        self.assertIn("桌面", backend.game_exit_reason())
        self.assertEqual(sum("mCurrentFocus" in c.args[0][-1] for c in self.cmd.call_args_list), 1)

    def test_story_skip_explicitly_checks_before_capture(self):
        from tasks.StorySkip import story_skip

        with patch.object(story_skip.utils, "connect_to_mumu", return_value=True), \
             patch.object(story_skip.utils, "probe_game", side_effect=GameExited()), \
             patch.object(story_skip.DEVICE, "screenshot") as capture:
            _, report = run_task_call(story_skip.run)
        self.assertIsInstance(report.exception, GameExited)
        capture.assert_not_called()

    def test_probe_adb_failure_is_not_a_crash(self):
        self.session.next_probe = 0
        self.session.on_desktop = True
        self.cmd.side_effect = OSError("device offline")
        self.session.probe()
        self.assertFalse(self.session.on_desktop)
        with self.assertRaises(OSError):
            self.session.restart(self.stop)
        self.assertEqual(self.started, [])

    def test_cold_start_waits_for_login_without_blind_click(self):
        frame = object()
        with patch.object(startup.utils, "connect_to_mumu"), \
             patch.object(startup, "_wait_for_known_frame", return_value=(frame, frame)) as wait, \
             patch.object(startup, "_match", side_effect=lambda f, name: (1, (1,2,3,4)) if name == "login" else (0,None)):
            self.assertTrue(startup.recover_to_login(Mock(), cold_start=True).success)
        self.assertEqual(wait.call_args.args[1], startup.RECOVERY_TIMEOUT_SECONDS)

    def test_tool_only_restarts_on_crash_or_stalled_scene(self):
        backend = Mock()
        def stall():
            record_frame(object())
            report_game_stall("界面超时")
        _, report = run_task_call(stall)
        self.assertIn("暂停", restart_failed_tool(backend, report, self.stop))
        self.assertIn("暂停", restart_failed_tool(backend, ExecutionReport(exception=GameExited()), self.stop))
        for other in [ExecutionReport(reason="挑战失败"), ExecutionReport(exception=ScreenshotUnavailable()),
                      ExecutionReport(exception=ValueError()), ExecutionReport(cancelled=True)]:
            self.assertIsNone(restart_failed_tool(backend, other, self.stop))
        self.stop.set()
        self.assertIsNone(restart_failed_tool(backend, report, self.stop))
        self.assertEqual(backend.restart_game.call_count, 2)
