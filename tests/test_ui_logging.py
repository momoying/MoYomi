from __future__ import annotations

import asyncio
import queue
import unittest
import threading
from unittest.mock import Mock
from types import SimpleNamespace

import ui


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

    async def test_rokudo_click_uses_standard_log_prefix_and_chinese_template(self) -> None:
        dashboard = _dashboard_harness()
        del dashboard._append_tool_log_now
        dashboard.settings = {}
        dashboard.tool_log_sequence = 0
        dashboard.tool_log_view = SimpleNamespace(controls=[])
        dashboard.rokudo_log_view = SimpleNamespace(controls=[])
        dashboard.ui_queue.put(("rokudo_click", ("normal_node", (1040, 361))))

        await self._run_pump_briefly(dashboard)

        [line] = dashboard.rokudo_log_view.controls
        self.assertRegex(
            line.value, r"^\d{2}:\d{2}:\d{2} \[INFO\] \[六道之门\] 模板 鏖战岛，点击位置 \(1040, 361\)$",
        )
        self.assertEqual(dashboard.tool_log_view.controls, [])

    async def test_rokudo_timing_updates_the_panel(self) -> None:
        dashboard = _dashboard_harness()
        dashboard.rokudo_timing = SimpleNamespace(value="")
        dashboard.ui_queue.put(("rokudo_timing", (62.8, 30.3, 2)))

        await self._run_pump_briefly(dashboard)

        self.assertEqual(dashboard.rokudo_timing.value, "上局用时 1 分 02 秒  ·  平均用时 30 秒（2 局）")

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
        self.assertTrue(any("等待当前登录或任务执行结束" in message for _, message in logs))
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
        self.assertTrue(any(level == "ERROR" and "界面已复位" in msg for level, msg in logs))


class UiLogRenderingTests(unittest.TestCase):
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
