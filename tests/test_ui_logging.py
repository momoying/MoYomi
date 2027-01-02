from __future__ import annotations

import asyncio
from datetime import datetime
import queue
import unittest
import threading
from unittest.mock import Mock, patch
from types import SimpleNamespace

import flet as ft
import msgpack
from flet.controls.base_control import BaseControl
from flet.controls.object_patch import ObjectPatch, Operation
from flet.messaging.protocol import (
    configure_encode_object_for_msgpack,
    decode_ext_from_msgpack,
)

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

    async def test_startup_ocr_warmup_runs_warmup_ocr(self) -> None:
        dashboard = _dashboard_harness()
        with (
            patch("ui_app.runtime.asyncio.sleep", return_value=None),
            patch("module.ocr.warmup_ocr", return_value=True) as warmup,
        ):
            await dashboard._startup_ocr_warmup()
        warmup.assert_called_once_with()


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

    def test_log_controls_assign_unique_keys_and_preserve_same_second_tool_order(self):
        fixed_now = datetime(2027, 1, 2, 10, 5, 30, 876543)
        dashboard = SimpleNamespace(
            settings={"log_max_lines": 10},
            log_view=build_log_view(),
            tool_log_view=build_log_view(),
            tool_log_sequence=0,
        )
        rokudo = RokudoPanel({"log_max_lines": 10}, Mock())
        with patch("ui_app.runtime.datetime") as mock_datetime:
            mock_datetime.now.return_value = fixed_now
            mock_datetime.strptime = datetime.strptime
            mock_datetime.combine = datetime.combine
            ui.AssistantDashboard._append_tool_log_now(dashboard, "ERROR", "先发生的错误提示")
            ui.AssistantDashboard._append_tool_log_now(
                dashboard, "INFO", "10:05:30 [INFO] [小工具] 后发生的任务日志"
            )
            ui.AssistantDashboard._append_log_now(dashboard, "INFO", "日常一")
            ui.AssistantDashboard._append_log_now(dashboard, "ERROR", "日常二")
        rokudo.write("六道一")
        rokudo.write("六道二")

        self.assertEqual(
            [line.value for line in dashboard.tool_log_view.controls],
            [
                "10:05:30 [ERROR] [小工具] 先发生的错误提示",
                "10:05:30 [INFO] [小工具] 后发生的任务日志",
            ],
        )
        self.assertEqual([line.key for line in dashboard.log_view.controls], ["daily-log-1", "daily-log-2"])
        self.assertEqual([line.key for line in dashboard.tool_log_view.controls], ["tool-log-1", "tool-log-2"])
        self.assertEqual([line.key for line in rokudo.log.controls], ["rokudo-log-1", "rokudo-log-2"])

    def test_section_switch_keeps_flet_client_log_order_without_bottom_stale_block(self):
        """切去其他页面期间后台报错刷日志并切回后，Flet 补丁回放不能在底部残留旧日志块。"""
        encoder = configure_encode_object_for_msgpack(BaseControl)

        def pack_unpack(obj):
            return msgpack.unpackb(
                msgpack.packb(obj, default=encoder),
                ext_hook=decode_ext_from_msgpack,
                strict_map_key=False,
            )

        def apply_patch(doc, message):
            id_to_path = {}

            def build_paths(node, path):
                id_to_path[node[0]] = path
                if len(node) > 1:
                    for key, child in node[1].items():
                        build_paths(child, path + [key])

            build_paths(message[0], [])

            def resolve(node_id):
                current = doc
                for part in id_to_path[node_id]:
                    current = current[part]
                return current

            for op in message[1:]:
                kind = op[0]
                if kind == Operation.Replace.value:
                    _, pid, key, value = op
                    resolve(pid)[key] = value
                elif kind == Operation.Add.value:
                    _, pid, key, value = op
                    target = resolve(pid)
                    if isinstance(target, list):
                        target.insert(key, value)
                    else:
                        target[key] = value
                elif kind == Operation.Remove.value:
                    _, pid, key = op
                    target = resolve(pid)
                    if isinstance(target, list):
                        target.pop(key)
                    else:
                        del target[key]
                elif kind == Operation.Move.value:
                    _, src_pid, src_key, dst_pid, dst_key = op
                    moved = resolve(src_pid).pop(src_key)
                    target = resolve(dst_pid)
                    if isinstance(target, list):
                        target.insert(dst_key, moved)
                    else:
                        target[dst_key] = moved

        def find_client_control(node, control_id):
            if isinstance(node, dict):
                if node.get("_i") == control_id:
                    return node
                for value in node.values():
                    found = find_client_control(value, control_id)
                    if found is not None:
                        return found
            elif isinstance(node, list):
                for item in node:
                    found = find_client_control(item, control_id)
                    if found is not None:
                        return found
            return None

        dashboard = ui.AssistantDashboard.__new__(ui.AssistantDashboard)
        dashboard.settings = {"log_max_lines": 10}
        dashboard.active_section = "daily"
        dashboard.active_settings_section = "global"
        dashboard.log_view = build_log_view()
        dashboard.section_pages = {
            "daily": ft.Row([dashboard.log_view]),
            "tools": ft.Column([ft.Text("tools")]),
            "settings": ft.Column([ft.Text("settings")]),
        }
        dashboard.section_hosts = {
            key: ft.Container(content=page, expand=True, visible=(key == "daily"))
            for key, page in dashboard.section_pages.items()
        }
        dashboard.content_host = ft.Container(
            content=ft.Stack(list(dashboard.section_hosts.values()), fit=ft.StackFit.EXPAND, expand=True),
            expand=True,
        )
        dashboard._refresh_environment_bar = Mock()
        dashboard._apply_navigation_style = Mock()
        dashboard._safe_update = Mock()

        client = pack_unpack(dashboard.content_host)

        def sync():
            patch_obj, _, _ = ObjectPatch.from_diff(
                dashboard.content_host, dashboard.content_host, BaseControl
            )
            message = pack_unpack(patch_obj.to_message())
            if len(message) > 1:
                apply_patch(client, message)

        # 第一阶段：不满上限时切去设置页，后台报错刷日志，切回后再来新任务日志。
        for index in range(4):
            dashboard._append_log_now("INFO", f"任务A-{index}")
        sync()
        dashboard._show_section("settings", update=False)
        sync()
        for index in range(3):
            dashboard._append_log_now("ERROR", f"报错任务B-{index}")
        sync()
        dashboard._show_section("daily", update=False)
        sync()
        for index in range(2):
            dashboard._append_log_now("INFO", f"新任务C-{index}")
        sync()

        client_log_view = find_client_control(client, dashboard.log_view._i)
        self.assertIsNotNone(client_log_view)
        self.assertEqual(
            [item["value"] for item in client_log_view["controls"]],
            [item.value for item in dashboard.log_view.controls],
        )

        # 第二阶段：达到上限触发头部裁剪后再切页并切回，继续写入新日志。
        dashboard._show_section("tools", update=False)
        sync()
        for index in range(8):
            dashboard._append_log_now("ERROR", f"满限裁剪D-{index}")
        sync()
        dashboard._show_section("daily", update=False)
        sync()
        for index in range(3):
            dashboard._append_log_now("INFO", f"后续新任务E-{index}")
        sync()

        client_log_view = find_client_control(client, dashboard.log_view._i)
        self.assertEqual(len(dashboard.log_view.controls), 10)
        self.assertEqual(
            [item["value"] for item in client_log_view["controls"]],
            [item.value for item in dashboard.log_view.controls],
        )


if __name__ == "__main__":
    unittest.main()
