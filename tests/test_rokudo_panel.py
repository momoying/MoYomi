from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import threading
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, patch

import flet as ft

from ui_app.constants import COLORS
from ui_app.dashboard import AssistantDashboard
from ui_app.rokudo_panel import RokudoPanel
from ui_app.settings_store import load_ui_settings, save_ui_settings


class RokudoPanelTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.save = Mock()
        self.panel = RokudoPanel({"rokudo_max_runs": 2}, self.save)

    async def test_rebuild_while_exploring_and_switch_after_stop(self):
        ui = AssistantDashboard.__new__(AssistantDashboard)
        ui.settings = {"rokudo_max_runs": 2}
        ui.active_tool = "rokudo"
        ui.tool_nav_items = {}
        ui.tool_running = ui.running = False
        ui.screenshot_stop_event = None
        ui.tool_stop_event = threading.Event()
        ui.global_setting_controls = []
        ui._selected_mumu = lambda: None
        ui._safe_update = Mock()
        ui.tool_log_view = ft.ListView()
        ui.tool_start_button = ft.Button(content="开始")
        ui.running_badge_text = ft.Text()
        ui.tool_description = ft.Text()
        ui.tool_status = ft.Text()
        for name in ("start_button", "refresh_button", "secret_attempts_field", "market_refresh_count_field",
                     "running_badge", "secret_attempts_control", "market_refresh_count_control"):
            setattr(ui, name, ft.Container())
        ui._build_tools_page()
        panel = ui.rokudo
        self.assertTrue(panel.empty.visible)
        self.assertFalse(panel.stats.visible)
        self.assertEqual(panel.max_runs.border, ft.InputBorder.NONE)
        self.assertFalse(panel.max_runs.filled)
        self.assertEqual(panel.max_runs.hover_color, "transparent")
        self.assertEqual(panel.policy.tooltip, "")
        self.assertEqual(panel.max_runs.height, panel.policy.height)
        self.assertEqual(panel.max_runs.width, panel.policy.width)
        self.assertEqual(ui.screenshot_button.height, ui.tool_start_button.height)
        self.assertIsNone(ui.screenshot_series_button.style)
        self.assertIsNone(ui.screenshot_button.style)
        ui._begin_tool_run()
        panel.event("completed", 1)
        panel.event("page", "boss", None)
        ui._build_tools_page()
        self.assertIs(panel, ui.rokudo)
        self.assertTrue(panel.options.visible and panel.logs.visible and panel.max_runs.read_only)
        self.assertEqual(panel.count.value, "1 / 2")
        self.assertFalse(panel.metrics[3].visible)
        self.assertTrue(any("途中接管" in row.controls[1].value for row in panel.log.controls))
        ui.stop_selected_tool()
        panel.event("page", "results", None)
        self.assertFalse(panel.issue.visible)
        ui._apply_tool_finished(True, True, "rokudo")
        self.assertFalse(panel.max_runs.read_only)
        self.assertFalse(panel.issue.visible)
        self.assertIn("已停止", panel.log.controls[-1].controls[-1].value)
        for name in ("story_skip", "rokudo"):
            ui._on_tool_selected(SimpleNamespace(control=SimpleNamespace(data=name)))
            self.assertEqual(panel.logs.visible, name == "rokudo")
            self.assertEqual(ui.standard_tool_status.visible, name != "rokudo")
            for button in (ui.tool_start_button, ui.screenshot_button, ui.screenshot_series_button):
                self.assertIsNone(button.style)
                self.assertIsNone(button.height)
        self.assertEqual(panel.count.value, "1 / 2")

    async def test_only_failure_shows_reason_and_picture(self):
        p = self.panel
        p.begin()
        p.event("action", "elite_challenge", None)
        p.event("bounty", True)
        self.assertFalse(p.issue.visible)
        p.event("action", "bounty_accept")
        p.event("bounty", False)
        self.assertFalse(p.issue.visible)
        self.assertEqual(p.log.controls[-1].controls[-1].value, "接受勾协")
        p.finish(False, False, "等待超时（已补点 0 次）", "failure.png")
        self.assertIn("已补点 0 次", p.log.controls[-1].controls[-1].value)
        self.assertTrue(p.issue.visible)
        self.assertEqual(p.reason.value, "等待超时")
        self.assertTrue(p.picture.visible)
        with patch("os.startfile", create=True) as opened:
            await p.open_picture(None)
            opened.assert_called_once_with("failure.png")
        p.begin()
        self.assertFalse(p.issue.visible)
        self.assertFalse(p.picture.visible)
        self.assertEqual(p.count.value, "0 / 2")

    async def test_actual_time_and_progress_freeze_after_completion(self):
        p = self.panel
        with patch("ui_app.rokudo_panel.time.monotonic") as clock:
            clock.return_value = 0
            p.begin()
            for n in (1, 2):
                clock.return_value = n * 80
                p.event("timing", 78, 78, n)
                p.event("completed", n)
                clock.return_value += .4
                p.tick()
                self.assertEqual(p.bar.value, n / 2)
            p.finish(True, False, None, None)
            clock.return_value += 10
            p.tick()
            self.assertEqual(p.values[0].value, "02:40")
            self.assertFalse(p.issue.visible)
            self.assertEqual(p.bar.color, COLORS["done"])
            self.assertFalse(p.metrics[3].visible)

    async def test_manual_input_and_lock_during_run(self):
        p = self.panel
        for invalid in ("", "0", "-1", "1.5"):
            p.max_runs.value = invalid
            self.assertFalse(p.validate())
        p.max_runs.value = "36"
        await p.persist(None)
        self.assertFalse(p.validation.visible)
        self.assertEqual(self.save.call_args.args[0]["rokudo_max_runs"], 36)
        p.begin()
        self.assertEqual(p.target, 36)
        self.assertTrue(p.max_runs.read_only)
        p.finish(True, True, None, None)
        self.assertFalse(p.max_runs.read_only)
        self.assertEqual(p.max_runs.value, "36")

    async def test_persist_and_restore_valid_options(self):
        await self.panel.select_policy(SimpleNamespace(control=self.panel.policy.items[1]))
        self.assertEqual(self.panel.policy_label.value, "仅接受勾协")
        self.assertEqual([item.checked for item in self.panel.policy.items], [False, True])
        saved = self.save.call_args.args[0]
        with TemporaryDirectory() as temp:
            path = Path(temp) / "settings.json"
            save_ui_settings(saved, path)
            restored = RokudoPanel(load_ui_settings(path), self.save)
        restored.begin()
        self.assertTrue(restored.accept_jade)
        self.assertTrue(restored.policy.disabled)
        await restored.select_policy(SimpleNamespace(control=restored.policy.items[0]))
        self.assertEqual(restored.policy_label.value, "仅接受勾协")
        restored.finish(True, True, None, None)
        self.assertFalse(restored.policy.disabled)
        self.assertEqual(restored.target, 2)
