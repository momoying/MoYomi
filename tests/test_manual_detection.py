from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import flet as ft

import main as controller
from controller.state_store import _empty_system_state
from ui_app.components import AccountCardView
from ui_app.pages.daily import DailyPageMixin


TZ = timezone(timedelta(hours=8))
NOW = datetime(2026, 8, 12, 10, tzinfo=TZ)  # 周三


def state_with_accounts(*names: str) -> dict:
    return {
        "version": controller.STATUS_VERSION,
        "accounts": {
            name: {"systems": {"IOS": _empty_system_state()}}
            for name in names
        },
    }


class ManualDetectionTests(unittest.TestCase):
    def test_shard_editor_keeps_other_region_and_same_cycle_ticket_correction(self):
        state = state_with_accounts("甲")
        role = state["accounts"]["甲"]["systems"]["IOS"]
        task = controller.MERCHANT_TASK
        role["cross_region_enabled"] = True
        role["cross_region_task_enabled"][task] = True
        dashboard = DailyPageMixin()
        dashboard.running = False
        dashboard.task_mode = controller.DAILY_MODE
        dashboard.page = SimpleNamespace(show_dialog=Mock(), pop_dialog=Mock())
        dashboard._safe_update = dashboard.refresh_cards = dashboard.append_log = Mock()
        with tempfile.TemporaryDirectory() as tmp, patch("ui_app.pages.daily.datetime") as clock:
            clock.now.return_value = NOW
            path = Path(tmp) / "accounts.json"
            controller.save_state(state, path)
            with patch.object(controller, "STATUS_PATH", path):
                dashboard._show_detection_dialog("甲", "IOS", task)
                dialog = dashboard.page.show_dialog.call_args.args[0]
                dialog.content.controls[1].content.controls[-2].on_click(None)
                editor = dialog.content.controls
                editor[1].value = "blue_ticket_70"
                rows = editor[4].content.controls
                rows[0].controls[0].value = "2"
                rows[0].controls[1].value = "120"
                editor[5].on_click(None)
                rows[1].controls[2].on_click(None)
                editor[-1].controls[1].on_click(None)
                dashboard.page.pop_dialog.assert_called_once()
            saved, _ = controller.load_state(path)
        role = saved["accounts"]["甲"]["systems"]["IOS"]
        self.assertEqual(controller.merchant_special_shards(role), ())
        self.assertEqual(controller.task_record_result(role, task, controller.CROSS_REGION), "blue_ticket_70")
        self.assertEqual(controller.merchant_special_shards(role, controller.CROSS_REGION),
                         ({"count": 2, "price": 120},))
        card = AccountCardView("甲", "IOS", role, NOW)
        self.assertIn("每张 60 勾玉", card.task_views[task].tile.tooltip)
        controller.set_manual_detection_result(saved, "甲", "IOS", task, "no_blue_ticket", NOW,
                                               region=controller.CROSS_REGION)
        self.assertTrue(controller.merchant_special_shards(role, controller.CROSS_REGION))
        controller.set_manual_detection_result(saved, "甲", "IOS", task, None, NOW, region=controller.CROSS_REGION)
        self.assertFalse(controller.merchant_special_shards(role, controller.CROSS_REGION))

    def test_bounty_regions_are_independent_and_reset_returns_to_queue(self):
        state = state_with_accounts("角色一")
        role = state["accounts"]["角色一"]["systems"]["IOS"]
        role["cross_region_enabled"] = True

        controller.set_manual_detection_result(
            state, "角色一", "IOS", controller.BOUNTY_TASK,
            "sharing_magatama_collaboration", NOW,
        )
        self.assertFalse(controller.bounty_is_due(role, NOW))
        self.assertTrue(controller.bounty_is_due(role, NOW, controller.CROSS_REGION))

        controller.set_manual_detection_result(
            state, "角色一", "IOS", controller.BOUNTY_TASK,
            "normal_magatama_collaboration", NOW,
            region=controller.CROSS_REGION,
        )
        self.assertEqual(controller.combined_task_runs_due(controller.BOUNTY_TASK, role, NOW), 0)
        self.assertTrue(controller.bounty_is_due(role, NOW.replace(hour=18)))
        self.assertTrue(controller.bounty_is_due(role, NOW.replace(hour=18), controller.CROSS_REGION))

        controller.set_manual_detection_result(
            state, "角色一", "IOS", controller.BOUNTY_TASK, None, NOW,
            region=controller.CROSS_REGION,
        )
        self.assertFalse(controller.bounty_is_due(role, NOW))
        self.assertTrue(controller.bounty_is_due(role, NOW, controller.CROSS_REGION))
        self.assertEqual(
            controller.task_record_result(role, controller.BOUNTY_TASK),
            "sharing_magatama_collaboration",
        )

    def test_manual_fifty_does_not_skip_any_other_shelf(self):
        state = state_with_accounts("甲", "乙")
        task = controller.MERCHANT_TASK
        for data in state["accounts"].values():
            role = data["systems"]["IOS"]
            role["cross_region_enabled"] = True
            role["cross_region_task_enabled"][task] = True
        controller.set_manual_detection_result(state, "甲", "IOS", task, "blue_ticket_50", NOW,
                                               region=controller.CROSS_REGION)
        queue = controller.build_single_task_work_queue(state, NOW, task)
        self.assertEqual({(item.account_name, item.region) for item in queue},
                         {("甲", "same"), ("乙", "same"), ("乙", "cross")})
        self.assertFalse(controller.merchant_plan(state, NOW).complete)
        controller.set_manual_detection_result(state, "甲", "IOS", task, None, NOW, region="cross")
        self.assertEqual(len(controller.build_single_task_work_queue(state, NOW, task)), 4)

    def test_dialog_choice_persists_and_reload_updates_card(self):
        state = state_with_accounts("角色一")
        role = state["accounts"]["角色一"]["systems"]["IOS"]
        role["cross_region_enabled"] = True
        role["cross_region_task_enabled"][controller.MERCHANT_TASK] = True
        dashboard = DailyPageMixin()
        dashboard.running = False
        dashboard.task_mode = controller.DAILY_MODE
        dashboard.refresh_cards = Mock(return_value=True)
        dashboard.append_log = Mock()
        dashboard.page = SimpleNamespace(show_dialog=Mock(), pop_dialog=Mock())
        card = AccountCardView(
            "角色一", "IOS", role, NOW,
            on_detection_open=dashboard._show_detection_dialog,
        )
        bounty_tile = card.task_views[controller.BOUNTY_TASK].control
        merchant_tile = card.task_views[controller.MERCHANT_TASK].control
        self.assertIsInstance(bounty_tile, ft.GestureDetector)
        self.assertIsInstance(merchant_tile, ft.GestureDetector)
        self.assertEqual(bounty_tile.col, 6)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "account_status.json"
            controller.save_state(state, path)
            with patch.object(controller, "STATUS_PATH", path), patch(
                "ui_app.pages.daily.datetime"
            ) as fake_datetime:
                fake_datetime.now.return_value = NOW
                bounty_tile.on_secondary_tap(None)
                self.assertIsNotNone(
                    dashboard.page.show_dialog.call_args,
                    dashboard.append_log.call_args_list,
                )
                dialog = dashboard.page.show_dialog.call_args.args[0]
                self.assertFalse(dialog.modal)
                self.assertEqual(dialog.actions, [])
                panels = dialog.content.controls
                self.assertEqual(len(panels), 2)
                self.assertEqual(
                    [panel.content.controls[0].value for panel in panels],
                    [controller.REGION_LABELS[region] for region in controller.VALID_REGIONS],
                )
                self.assertEqual(len(panels[0].content.controls), 5)
                panels[0].content.controls[2].on_click(None)  # 同区现世勾协

                bounty_tile.on_secondary_tap(None)
                dialog = dashboard.page.show_dialog.call_args.args[0]
                dialog.content.controls[1].content.controls[3].on_click(None)

                merchant_tile.on_secondary_tap(None)
                dialog = dashboard.page.show_dialog.call_args.args[0]
                self.assertFalse(dialog.modal)
                self.assertEqual(dialog.actions, [])
                self.assertEqual([panel.content.controls[0].value for panel in dialog.content.controls],
                                 [controller.REGION_LABELS[region] for region in controller.VALID_REGIONS])
                price_row = dialog.content.controls[0].content.controls[1]
                self.assertEqual(len(price_row.controls), 5)
                price_row.controls[0].on_click(None)  # 50 蓝票

                merchant_tile.on_secondary_tap(None)
                dialog = dashboard.page.show_dialog.call_args.args[0]
                same, cross = dialog.content.controls
                self.assertEqual(len(same.content.controls[1].controls[0].content.controls), 2)
                self.assertEqual(len(cross.content.controls[1].controls[0].content.controls), 1)
                cross.content.controls[1].controls[2].on_click(None)  # 跨区 70 蓝票

            loaded, _ = controller.load_state(path)
            saved_role = loaded["accounts"]["角色一"]["systems"]["IOS"]
            self.assertEqual(
                controller.task_record_result(saved_role, controller.BOUNTY_TASK),
                "sharing_magatama_collaboration",
            )
            self.assertEqual(
                controller.task_record_result(
                    saved_role, controller.BOUNTY_TASK, controller.CROSS_REGION
                ),
                "no_magatama_collaboration",
            )
            updated = AccountCardView("角色一", "IOS", saved_role, NOW)
            self.assertIn("现世勾（同）", updated.important_result_labels())
            self.assertIn("发现50蓝票（同）", updated.important_result_labels())
            self.assertIn("发现70蓝票（跨）", updated.important_result_labels())
            self.assertEqual(dashboard.refresh_cards.call_count, 4)
            self.assertEqual(dashboard.page.pop_dialog.call_count, 4)

    def test_cross_only_merchant_shows_only_its_panel_and_reset_clears_its_record(self):
        state = state_with_accounts("角色一")
        role = state["accounts"]["角色一"]["systems"]["IOS"]
        task = controller.MERCHANT_TASK
        cross = controller.CROSS_REGION
        role["task_enabled"][task] = False
        role["cross_region_enabled"] = role["cross_region_task_enabled"][task] = True
        controller.set_manual_detection_result(state, "角色一", "IOS", task, "blue_ticket_70", NOW, region=cross)
        dashboard = DailyPageMixin()
        dashboard.running = False
        dashboard.task_mode = controller.DAILY_MODE
        dashboard.refresh_cards = Mock()
        dashboard.append_log = Mock()
        dashboard.page = SimpleNamespace(show_dialog=Mock(), pop_dialog=Mock())

        with (
            patch.object(controller, "load_state", return_value=(state, False)),
            patch.object(controller, "save_state") as save,
            patch("ui_app.pages.daily.datetime") as fake_datetime,
        ):
            fake_datetime.now.return_value = NOW
            dashboard._show_detection_dialog("角色一", "IOS", task)
            [panel] = dashboard.page.show_dialog.call_args.args[0].content.controls
            self.assertEqual(panel.content.controls[0].value, controller.REGION_LABELS[cross])
            panel.content.controls[-1].on_click(None)

        save.assert_called_once()
        self.assertIsNone(controller.task_record_time(role, task, cross))
        dashboard.page.pop_dialog.assert_called_once()

    def test_save_failure_does_not_refresh_cards(self):
        dashboard = SimpleNamespace(
            running=False,
            task_mode=controller.DAILY_MODE,
            refresh_cards=Mock(),
            append_log=Mock(),
        )
        state = state_with_accounts("角色一")
        with patch.object(controller, "load_state", return_value=(state, False)), patch.object(
            controller, "save_state", side_effect=OSError("disk full")
        ):
            DailyPageMixin._set_manual_detection_result(
                dashboard, "角色一", "IOS", controller.BOUNTY_TASK,
                controller.SAME_REGION, "normal_magatama_collaboration"
            )
        dashboard.refresh_cards.assert_not_called()
        self.assertIn("disk full", dashboard.append_log.call_args.args[1])

    def test_running_controller_rejects_manual_change(self):
        dashboard = SimpleNamespace(
            running=True,
            task_mode=controller.DAILY_MODE,
            refresh_cards=Mock(),
            append_log=Mock(),
        )
        with patch.object(controller, "load_state") as load_state:
            DailyPageMixin._set_manual_detection_result(
                dashboard, "角色一", "IOS", controller.BOUNTY_TASK,
                controller.SAME_REGION, "normal_magatama_collaboration"
            )
        load_state.assert_not_called()
        dashboard.refresh_cards.assert_not_called()


if __name__ == "__main__":
    unittest.main()
