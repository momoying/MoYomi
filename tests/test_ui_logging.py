from __future__ import annotations

import asyncio
import queue
import unittest
import threading
from unittest.mock import Mock
from types import SimpleNamespace

import ui
from ui_app.components import build_log_view
from ui_app.rokudo_panel import RokudoPanel


class _FakePage:
    def __init__(self, *, fail_first_update: bool = False) -> None:
        self.fail_first_update = fail_first_update
        self.update_calls = 0

    def update(self) -> None:
        self.update_calls += 1
        if self.fail_first_update and self.update_calls == 1:
            raise RuntimeError("temporary page failure")


def _dashboard_harness(*, fail_first_update: bool = False):
    dashboard = ui.AssistantDashboard.__new__(ui.AssistantDashboard)
    dashboard.page = _FakePage(fail_first_update=fail_first_update)
    dashboard.ui_queue = queue.Queue()
    dashboard._reported_ui_errors = set()
    dashboard.rendered_logs = []
    dashboard._append_log_now = lambda level, message: dashboard.rendered_logs.append(
        (level, message)
    )
    dashboard._append_tool_log_now = dashboard._append_log_now
    dashboard._apply_worker_finished = lambda **payload: None
    dashboard._apply_tool_finished = lambda **payload: None
    dashboard._apply_secret_attempts = lambda payload: None
    return dashboard


class UiLogPumpTests(unittest.IsolatedAsyncioTestCase):
    async def _run_pump_briefly(self, dashboard, seconds: float = 0.15) -> None:
        task = asyncio.create_task(dashboard._ui_update_pump())
        await asyncio.sleep(seconds)
        task.cancel()
        await task

    async def test_bad_event_does_not_drop_following_log(self) -> None:
        dashboard = _dashboard_harness()

        def fail_event(_payload) -> None:
            raise KeyError("bad controller event")

        dashboard._apply_controller_event = fail_event
        dashboard.ui_queue.put(("controller_event", {"type": "bad"}))
        dashboard.ui_queue.put(("log", ("INFO", "still visible")))

        await self._run_pump_briefly(dashboard)

        self.assertTrue(
            any("UI 事件处理失败" in message for _, message in dashboard.rendered_logs)
        )
        self.assertIn(("INFO", "still visible"), dashboard.rendered_logs)

    async def test_rokudo_log_includes_fallback_warning_and_click_details(self) -> None:
        dashboard = _dashboard_harness()
        panel = dashboard.rokudo = RokudoPanel({"rokudo_max_runs": 3, "log_max_lines": 3}, Mock())
        panel.begin()
        dashboard.ui_queue.put(("rokudo", ("touch", "Minitouch 不可用，改用 ADB")))
        dashboard.ui_queue.put(("rokudo", ("click", "normal_node", (1040, 361))))
        dashboard.ui_queue.put(("rokudo", ("action", "map", "鏖战")))
        await self._run_pump_briefly(dashboard)
        self.assertEqual(panel.log.controls[-1].controls[-1].value, "前往鏖战之岛")
        self.assertEqual(len(panel.log.controls), 3)
        self.assertEqual(panel.log.controls[0].controls[-1].value, "Minitouch 不可用，改用 ADB")
        self.assertEqual(panel.log.controls[-2].controls[-1].value, "模板 鏖战岛，点击位置 (1040, 361)")

    async def test_rokudo_timing_updates_the_panel(self) -> None:
        dashboard = _dashboard_harness()
        panel = dashboard.rokudo = RokudoPanel({"rokudo_max_runs": 4}, Mock())
        panel.begin()
        for payload in [("completed", 1), ("timing", 62.8, 62.8, 1), ("completed", 2)]:
            dashboard.ui_queue.put(("rokudo", payload))
        await self._run_pump_briefly(dashboard)
        self.assertEqual(panel.count.value, "2 / 4")
        self.assertEqual([v.value for v in panel.values[1:]], ["01:02", "01:02", "约 3 分钟"])

    async def test_page_update_failure_does_not_stop_pump(self) -> None:
        dashboard = _dashboard_harness(fail_first_update=True)
        dashboard._apply_controller_event = lambda payload: None
        dashboard.ui_queue.put(("log", ("INFO", "first")))

        task = asyncio.create_task(dashboard._ui_update_pump())
        await asyncio.sleep(0.1)
        dashboard.ui_queue.put(("log", ("INFO", "second")))
        await asyncio.sleep(0.1)
        task.cancel()
        await task

        self.assertIn(("INFO", "first"), dashboard.rendered_logs)
        self.assertIn(("INFO", "second"), dashboard.rendered_logs)
        self.assertGreaterEqual(dashboard.page.update_calls, 2)


class UiWorkerFinishedTests(unittest.TestCase):
    def test_stop_request_keeps_ui_running_until_current_call_finishes(self):
        card = SimpleNamespace(set_phase=Mock())
        logs = []
        dashboard = SimpleNamespace(
            running=True, stop_event=threading.Event(), current_key=("account", "IOS"),
            cards={("account", "IOS"): card}, start_button=SimpleNamespace(disabled=False, content="停止"),
            append_log=lambda level, message: logs.append((level, message)), _safe_update=Mock(),
        )
        ui.AssistantDashboard.request_stop(dashboard)
        self.assertTrue(dashboard.running)
        self.assertTrue(dashboard.stop_event.is_set())
        self.assertTrue(dashboard.start_button.disabled)
        self.assertEqual(dashboard.start_button.content, "停止中")
        card.set_phase.assert_called_once_with("warning", "等待当前登录或任务完成")
        self.assertIn(("WARN", "停止中，等待当前操作结束"), logs)
        self.assertFalse(any("已安全停止" in message for _, message in logs))

    def test_failure_rebuilds_cards_and_clears_transient_current_task(self) -> None:
        dashboard = ui.AssistantDashboard.__new__(ui.AssistantDashboard)
        dashboard.running = True
        dashboard.current_key = ("account", "IOS")
        dashboard.start_button = SimpleNamespace(
            disabled=True,
            content="停止",
            icon=None,
            bgcolor=None,
            color=None,
        )
        dashboard.refresh_button = SimpleNamespace(disabled=True)
        dashboard.tool_start_button = SimpleNamespace(disabled=True)
        dashboard.running_badge = SimpleNamespace(visible=True)
        disabled_states: list[bool] = []
        refreshes: list[bool] = []
        logs: list[tuple[str, str]] = []
        dashboard._set_global_settings_disabled = disabled_states.append
        dashboard.refresh_cards = lambda update=False: refreshes.append(update) or True
        dashboard._append_log_now = lambda level, message: logs.append(
            (level, message)
        )

        dashboard._apply_worker_finished(success=False, stopped=False)

        self.assertFalse(dashboard.running)
        self.assertIsNone(dashboard.current_key)
        self.assertEqual(refreshes, [False])
        self.assertEqual(disabled_states, [False])
        self.assertIn(("ERROR", "本轮执行失败"), logs)


class UiLogRenderingTests(unittest.TestCase):
    def test_log_views_follow_latest_without_scroll_animation(self):
        dashboard = SimpleNamespace(
            settings={"log_max_lines": 3}, log_view=build_log_view(),
            tool_log_view=build_log_view(), tool_log_sequence=0,
        )
        for i in range(5):
            ui.AssistantDashboard._append_log_now(dashboard, "INFO", f"日志 {i}")
            ui.AssistantDashboard._append_tool_log_now(dashboard, "INFO", f"日志 {i}")
        for view in (dashboard.log_view, dashboard.tool_log_view):
            self.assertEqual([line.value[-1] for line in view.controls], ["2", "3", "4"])
        for view in (dashboard.log_view, dashboard.tool_log_view, RokudoPanel({}, Mock()).log):
            self.assertTrue(view.auto_scroll)
            self.assertEqual(view.auto_scroll_animation, 0)

    def test_daily_log_removes_duplicated_headers_and_preserves_diagnostics(self):
        dashboard = SimpleNamespace(settings={}, log_view=SimpleNamespace(controls=[]))
        for message in ("10:05:30 [INFO] [中控] 待执行队列：", "10:05:32 [INFO] [中控] ",
                        "10:05:33 [INFO] [领取邮件] 开始领取", "[WARN] 未找到领取按钮",
                        "[ERROR] 模拟器断开", "10:05:34 [INFO] [中控] 领取邮件完成时间已写入: 123",
                        "10:05:35 [INFO] [好友点赞/进入好友页] 开始好友点赞任务（同区好友 1 位），截图间隔 0.5 秒"):
            ui.AssistantDashboard._append_log_now(dashboard, "INFO", message)
        lines = [line.value for line in dashboard.log_view.controls]
        self.assertEqual(lines[0], "10:05:33 [领取邮件] 开始领取")
        self.assertEqual([line[9:] for line in lines[1:]],
                         ["提醒 · 未找到领取按钮", "错误 · 模拟器断开", "领取邮件 · 已完成",
                          "[好友点赞] 开始（同区好友 1 位）"])

    def test_debug_lines_are_not_wrapped_with_another_timestamp(self):
        dashboard = SimpleNamespace(
            settings={}, log_view=SimpleNamespace(controls=[]),
            tool_log_view=SimpleNamespace(controls=[]), tool_log_sequence=0,
        )
        message = "00:33:47 [DEBUG] [协战奖励/挑战] 匹配分数 0.990"
        ui.AssistantDashboard._append_log_now(dashboard, "INFO", message)
        ui.AssistantDashboard._append_tool_log_now(dashboard, "INFO", message)
        for view in (dashboard.log_view, dashboard.tool_log_view):
            [line] = view.controls
            self.assertEqual(line.value, message)
            self.assertEqual(line.size, 14)
            self.assertIsNone(line.font_family)
            self.assertTrue(line.selectable)


if __name__ == "__main__":
    unittest.main()
