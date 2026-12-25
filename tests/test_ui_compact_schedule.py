from __future__ import annotations

import asyncio
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import flet as ft
import main as controller
from controller import state_store
from ui_app.components import AccountCardView
from ui_app.constants import COLORS, DEFAULT_SETTINGS
from ui_app.dashboard import AssistantDashboard
from ui_app.pages.daily import DailyPageMixin, _task_availability, parse_one_shot_run_at
from ui_app.settings_store import load_ui_settings


TZ = timezone(timedelta(hours=8))


class AccountCardResultTests(unittest.TestCase):
    def test_ordinary_completion_is_short_before_and_after_refresh(self):
        now = datetime(2026, 8, 12, 10, tzinfo=TZ)
        state = state_store._empty_system_state()
        key = ("角色一", "IOS")
        page = DailyPageMixin()
        page.cards = {key: AccountCardView(*key, state, now)}
        page._apply_task_visibility = page._refresh_task_summary = lambda: None
        event = dict(type="task_completed", account=key[0], system=key[1], task="liked",
                     detail="同区好友、跨区好友各 1 位已点赞")
        page._apply_controller_event(event)
        self.assertEqual(page.cards[key].task_views["liked"].detail.value, "已完成")
        state_store.record_task_completion("liked", state, now)
        self.assertEqual(AccountCardView(*key, state, now).task_views["liked"].detail.value, "已完成")
        page._apply_controller_event(dict(event, warning="需检查"))
        self.assertEqual(page.cards[key].task_views["liked"].detail.value, "需检查")
        page._apply_controller_event(dict(event, task=controller.BOUNTY_TASK, detail="普勾（同）"))
        self.assertEqual(page.cards[key].task_views[controller.BOUNTY_TASK].detail.value, "普勾（同）")

    def test_overall_status_distinguishes_completed_unavailable_and_mixed(self):
        now = datetime(2026, 8, 14, 10, 0, tzinfo=TZ)
        card = AccountCardView("角色一", "IOS", state_store._empty_system_state(), now)

        for view in card.task_views.values():
            view.set_status("done", "已完成")
        card.refresh_overall()
        self.assertEqual(card.status_text.value, "全部完成")
        self.assertEqual(card.status_text.color, COLORS["done"])

        for view in card.task_views.values():
            view.set_status("disabled", "已禁用")
        card.refresh_overall()
        self.assertEqual(card.status_text.value, "无可执行任务")
        self.assertEqual(card.status_text.color, COLORS["muted"])

        next(iter(card.task_views.values())).set_status("done", "已完成")
        card.refresh_overall()
        self.assertEqual(card.status_text.value, "无待办")
        self.assertEqual(card.status_text.color, COLORS["muted"])

    def test_empty_card_collapses_and_restores_with_visibility_switch(self):
        state = state_store._empty_system_state()
        state["task_enabled"] = {name: False for name in controller.TASK_ORDER}
        card = AccountCardView("角色一", "IOS", state, datetime(2026, 8, 14, 10, tzinfo=TZ))
        page = SimpleNamespace(
            cards={("角色一", "IOS"): card},
            single_task_mode=False,
            show_important_only=False,
            hide_unavailable_tasks=SimpleNamespace(value=True),
        )

        DailyPageMixin._apply_task_visibility(page)
        self.assertTrue(card.control.visible)
        self.assertFalse(card.task_grid.visible)
        self.assertFalse(card.task_divider.visible)
        self.assertEqual(card.status_text.value, "无可执行任务")

        page.hide_unavailable_tasks.value = False
        DailyPageMixin._apply_task_visibility(page)
        self.assertTrue(card.task_grid.visible)
        self.assertTrue(card.task_divider.visible)

    def test_card_keeps_original_three_column_layout_and_all_nine_tasks(self):
        now = datetime(2026, 8, 12, 10, 0, tzinfo=TZ)  # 周三
        card = AccountCardView("角色一", "IOS", state_store._empty_system_state(), now)

        self.assertTrue(card.task_grid.visible)
        self.assertEqual(card.control.col["md"], 4)
        self.assertEqual(len(card.task_views), 9)
        self.assertTrue(
            all(control.col == 6 for control in card.task_grid.controls)
        )

    def test_daily_layout_and_shared_navigation_build_with_flet_controls(self):
        dashboard = AssistantDashboard.__new__(AssistantDashboard)
        dashboard.single_task_mode = False
        dashboard.single_task_selector = ft.Dropdown()
        dashboard.task_mode_selector = ft.SegmentedButton(
            segments=[ft.Segment(value="daily", label="日常")], selected=["daily"]
        )
        dashboard.hide_unavailable_tasks = ft.Switch()
        dashboard.single_task_mode_switch = ft.Switch()
        dashboard.important_summary_text = ft.Text()
        dashboard.important_filter_button = ft.Button(content="只看有结果")
        dashboard.cards_grid = ft.ResponsiveRow()
        dashboard.summary_text = ft.Text()
        dashboard.refresh_button = ft.IconButton(icon=ft.Icons.REFRESH_ROUNDED)
        dashboard.schedule_button = ft.IconButton(icon=ft.Icons.SCHEDULE_ROUNDED)
        dashboard.start_button = ft.Button(content="开始")
        dashboard.log_view = ft.ListView()
        dashboard.nav_items = {}
        dashboard.active_section = "daily"

        body = dashboard._build_daily_page()
        navigation = dashboard._build_navigation()
        dashboard._apply_navigation_style()

        self.assertEqual(body.controls[1].width, 410)
        self.assertEqual(len(navigation.content.controls), 3)
        self.assertEqual(navigation.bgcolor, "#E6111827")
        self.assertEqual(
            dashboard.nav_items["daily"].content.color,
            COLORS["active"],
        )

    def test_important_results_use_compact_chips_with_rare_results_emphasized(self):
        now = datetime(2026, 8, 12, 10, 0, tzinfo=TZ)
        state = state_store._empty_system_state()
        state_store.record_task_completion(
            controller.BOUNTY_TASK, state, now, region=controller.SAME_REGION
        )
        state_store.set_task_record_result(
            state, controller.BOUNTY_TASK, "sharing_magatama_collaboration",
            region=controller.SAME_REGION,
        )
        state_store.record_task_completion(controller.MERCHANT_TASK, state, now)
        state_store.set_task_record_result(state, controller.MERCHANT_TASK, "blue_ticket_50")
        card = AccountCardView("角色一", "IOS", state, now)
        page = SimpleNamespace(
            cards={("角色一", "IOS"): card},
            single_task_mode=False,
            single_task_name=None,
            single_task_selector=SimpleNamespace(options=[]),
            task_mode=controller.DAILY_MODE,
            important_results_bar=ft.Container(),
            important_summary_text=ft.Text(),
            important_results_chips=ft.Row(),
            important_filter_button=ft.Button(),
            summary_text=ft.Text(),
            show_important_only=False,
        )

        DailyPageMixin._refresh_task_summary(page)

        self.assertFalse(page.important_summary_text.visible)
        self.assertEqual(page.important_filter_button.bgcolor, "transparent")
        page.show_important_only = True
        DailyPageMixin._refresh_task_summary(page)
        self.assertEqual(page.important_filter_button.content, "显示全部")
        self.assertEqual(page.important_filter_button.bgcolor, COLORS["active"])
        self.assertEqual(len(page.important_results_chips.controls), 2)
        self.assertEqual(
            [chip.content.value for chip in page.important_results_chips.controls],
            ["现世勾协", "发现50蓝票（同）"],
        )
        self.assertTrue(
            all(
                chip.bgcolor == COLORS["warning_bg"]
                for chip in page.important_results_chips.controls
            )
        )

    def test_merchant_follows_unavailable_visibility_setting(self):
        friday = datetime(2026, 8, 14, 10, 0, tzinfo=TZ)
        wednesday = datetime(2026, 8, 12, 10, 0, tzinfo=TZ)
        state = state_store._empty_system_state()

        friday_card = AccountCardView("角色一", "IOS", state, friday)
        wednesday_card = AccountCardView("角色一", "IOS", state, wednesday)
        merchant = friday_card.task_views[controller.MERCHANT_TASK]
        kirin = friday_card.task_views[controller.GUILD_KIRIN_TASK]
        self.assertEqual(merchant.status, "unavailable")
        self.assertEqual(merchant.detail.value, "今日未开放")
        self.assertTrue(merchant.control.visible)
        self.assertTrue(kirin.control.visible)
        self.assertTrue(
            wednesday_card.task_views[controller.MERCHANT_TASK].control.visible
        )

        page = SimpleNamespace(
            cards={("角色一", "IOS"): friday_card},
            single_task_mode=False,
            show_important_only=False,
            hide_unavailable_tasks=SimpleNamespace(value=True),
        )
        DailyPageMixin._apply_task_visibility(page)
        self.assertFalse(merchant.control.visible)
        self.assertFalse(kirin.control.visible)

    def test_key_findings_remain_available_on_compact_card(self):
        now = datetime(2026, 8, 12, 10, 0, tzinfo=TZ)
        state = state_store._empty_system_state()
        state_store.record_task_completion(
            controller.BOUNTY_TASK,
            state,
            now,
            region=controller.SAME_REGION,
        )
        state_store.set_task_record_result(
            state,
            controller.BOUNTY_TASK,
            "sharing_magatama_collaboration",
            region=controller.SAME_REGION,
        )
        state_store.record_task_completion(controller.MERCHANT_TASK, state, now)
        state_store.set_task_record_result(
            state,
            controller.MERCHANT_TASK,
            "blue_ticket_50",
        )

        card = AccountCardView("角色一", "IOS", state, now)

        self.assertIn("现世勾协", card.important_result_labels())
        self.assertIn("发现50蓝票（同）", card.important_result_labels())

    def test_unknown_merchant_price_is_shown_on_compact_card(self):
        now = datetime(2026, 8, 12, 10, 0, tzinfo=TZ)
        state = state_store._empty_system_state()
        state_store.record_task_completion(controller.MERCHANT_TASK, state, now)
        state_store.set_task_record_result(state, controller.MERCHANT_TASK, "unknown_price")

        card = AccountCardView("角色一", "IOS", state, now)

        merchant_view = card.task_views[controller.MERCHANT_TASK]
        self.assertEqual(merchant_view.status, "done")
        self.assertEqual(merchant_view.detail.value, "蓝票价格未知（同）")

    def test_merchant_labels_keep_region_during_live_updates_and_after_rebuild(self):
        now = datetime(2026, 8, 12, 10, 0, tzinfo=TZ)
        state = state_store._empty_system_state()
        task = controller.MERCHANT_TASK
        state["cross_region_enabled"] = True
        state["cross_region_task_enabled"][task] = True
        card = AccountCardView("角色一", "IOS", state, now, single_task_name=task)
        view = card.task_views[task]
        page = DailyPageMixin()
        page.cards = {("角色一", "IOS"): card}
        page.task_mode = controller.DAILY_MODE
        page.single_task_mode = False
        page.show_important_only = True
        page.hide_unavailable_tasks = SimpleNamespace(value=False)
        page.summary_text = SimpleNamespace()
        page.important_summary_text = SimpleNamespace()
        page.important_results_chips = SimpleNamespace(controls=[])
        page.important_filter_button = SimpleNamespace()

        def complete(region, result):
            state_store.record_task_completion(task, state, now, region=region)
            state_store.set_task_record_result(state, task, result, region=region)
            page._apply_controller_event({"type": "task_completed", "account": "角色一", "system": "IOS",
                                          "task": task, "region": region, "result": result})

        complete(controller.CROSS_REGION, "blue_ticket_50")
        self.assertEqual(view.status, "pending")
        self.assertEqual(view.detail.value, "50蓝票（跨）")
        self.assertIsNotNone(view.tile.gradient)
        self.assertTrue(card.control.visible)
        self.assertEqual(card.important_result_labels(), ["发现50蓝票（跨）"])
        self.assertEqual(page.important_results_chips.controls[0].bgcolor, COLORS["warning_bg"])

        complete(controller.SAME_REGION, "blue_ticket_70")
        self.assertEqual(view.status, "done")
        self.assertEqual(view.detail.value, "70蓝票（同）\n50蓝票（跨）")
        self.assertEqual(view.detail.max_lines, 2)
        self.assertEqual(view.highlight_style, "merchant_50")
        reloaded = AccountCardView("角色一", "IOS", state, now, single_task_name=task)
        self.assertEqual(reloaded.task_views[task].detail.value, view.detail.value)
        self.assertEqual(reloaded.important_result_labels(), ["发现70蓝票（同）", "发现50蓝票（跨）"])

        complete(controller.SAME_REGION, "blue_ticket_50")
        self.assertEqual(card.important_result_labels(), ["发现50蓝票（双）"])
        state["task_enabled"][task] = False
        cross_only = AccountCardView("角色一", "IOS", state, now, single_task_name=task)
        self.assertEqual(cross_only.important_result_labels(), ["发现50蓝票（跨）"])

    def test_merchant_labels_hide_negative_region_and_summarize_two_negatives(self):
        now = datetime(2026, 8, 12, 10, 0, tzinfo=TZ)
        state = state_store._empty_system_state()
        task = controller.MERCHANT_TASK
        state["cross_region_enabled"] = True
        state["cross_region_task_enabled"][task] = True
        for region in controller.VALID_REGIONS:
            state_store.record_task_completion(task, state, now, region=region)
            state_store.set_task_record_result(state, task, "no_blue_ticket", region=region)

        card = AccountCardView("角色一", "IOS", state, now)
        view = card.task_views[task]
        self.assertEqual(view.detail.value, "无蓝票")
        self.assertFalse(view.highlighted)
        self.assertEqual(card.important_result_labels(), [])

        card.set_merchant_result(controller.CROSS_REGION, "blue_ticket_70")
        self.assertEqual(view.detail.value, "70蓝票（跨）")
        self.assertEqual(view.highlight_style, "merchant_70")
        self.assertEqual(card.important_result_labels(), ["发现70蓝票（跨）"])


class OneShotAlarmTests(unittest.TestCase):
    def test_alarm_parses_hour_and_minute_for_today(self):
        now = datetime(2026, 8, 15, 5, 20, 30, tzinfo=TZ)

        candidate = parse_one_shot_run_at("5", "30", now)

        self.assertEqual(candidate, datetime(2026, 8, 15, 5, 30, tzinfo=TZ))

    def test_current_minute_is_allowed_for_immediate_trigger(self):
        now = datetime(2026, 8, 12, 5, 30, 30, tzinfo=TZ)

        candidate = parse_one_shot_run_at("05", "30", now)

        self.assertEqual(candidate, datetime(2026, 8, 12, 5, 30, tzinfo=TZ))

    def test_past_time_rolls_to_tomorrow_even_at_year_end(self):
        now = datetime(2026, 12, 31, 18, 1, tzinfo=TZ)

        self.assertEqual(
            parse_one_shot_run_at("18", "00", now),
            datetime(2027, 1, 1, 18, 0, tzinfo=TZ),
        )

    def test_invalid_hour_or_minute_is_rejected(self):
        now = datetime(2026, 8, 15, 5, 31, tzinfo=TZ)
        for hour, minute in (("24", "0"), ("18", "60"), ("", "05"), ("18", "")):
            with self.subTest(hour=hour, minute=minute), self.assertRaisesRegex(ValueError, "小时可填"):
                parse_one_shot_run_at(hour, minute, now)

    def test_six_pm_shortcut_previews_next_day_without_saving(self):
        dashboard = AssistantDashboard.__new__(AssistantDashboard)
        dashboard.schedule_hour_field = SimpleNamespace(value="")
        dashboard.schedule_minute_field = SimpleNamespace(value="")
        dashboard.schedule_mode_selector = SimpleNamespace(selected=[controller.DAILY_MODE])
        dashboard.schedule_message = SimpleNamespace(value="", color=None)
        dashboard._safe_update = lambda: None
        saved_at = datetime(2026, 9, 1, 8, 0, tzinfo=TZ)
        dashboard._scheduled_run_at = saved_at

        for hour, minute, expected_day in (
            (17, 59, "今天"),
            (18, 0, "今天"),
            (18, 1, "明天"),
        ):
            with self.subTest(hour=hour, minute=minute), patch("ui_app.pages.daily.datetime") as clock:
                clock.now.return_value.astimezone.return_value = datetime(
                    2026, 8, 31, hour, minute, 30, tzinfo=TZ,
                )
                dashboard._fill_schedule_at_six()
                self.assertEqual(dashboard.schedule_hour_field.value, "18")
                self.assertEqual(dashboard.schedule_minute_field.value, "00")
                self.assertEqual(dashboard.schedule_message.value, f"预计 {expected_day} 18:00 运行")
                self.assertEqual(dashboard._scheduled_run_at, saved_at)

    def test_alarm_is_not_part_of_persistent_settings(self):
        self.assertFalse(
            any(key.startswith("scheduled_run_") for key in DEFAULT_SETTINGS)
        )

    def test_legacy_saved_schedule_is_ignored(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "ui_settings.json"
            path.write_text(
                '{"scheduled_run_enabled": true, "scheduled_run_time": "05:30"}',
                encoding="utf-8",
            )

            loaded = load_ui_settings(path)

        self.assertFalse(
            any(key.startswith("scheduled_run_") for key in loaded)
        )


class OneShotAlarmRuntimeTests(unittest.IsolatedAsyncioTestCase):
    def test_availability_signature_changes_at_merchant_and_kirin_boundaries(self):
        self.assertEqual(
            _task_availability(datetime(2026, 8, 12, 5, 59, tzinfo=TZ)),
            (True, False),
        )
        self.assertEqual(
            _task_availability(datetime(2026, 8, 12, 6, 0, tzinfo=TZ)),
            (True, True),
        )
        self.assertEqual(
            _task_availability(datetime(2026, 8, 12, 23, 0, tzinfo=TZ)),
            (True, False),
        )
        self.assertEqual(
            _task_availability(datetime(2026, 8, 14, 23, 59, tzinfo=TZ)),
            (False, False),
        )
        self.assertEqual(
            _task_availability(datetime(2026, 8, 15, 0, 0, tzinfo=TZ)),
            (True, False),
        )

    async def test_availability_change_refreshes_after_run_finishes(self):
        dashboard = AssistantDashboard.__new__(AssistantDashboard)
        dashboard.task_mode = controller.DAILY_MODE
        dashboard.running = True
        dashboard._last_task_availability = (True, False)
        dashboard._scheduled_run_at = None
        refreshed = []
        dashboard.refresh_cards = lambda: refreshed.append(True) or True
        now = datetime(2026, 8, 12, 6, 0, tzinfo=TZ)
        sleep_calls = 0

        async def advance(_seconds):
            nonlocal sleep_calls
            sleep_calls += 1
            if sleep_calls == 2:
                self.assertEqual(refreshed, [])
                dashboard.running = False
            if sleep_calls == 4:
                raise asyncio.CancelledError

        with patch("ui_app.pages.daily.datetime") as clock, patch(
            "ui_app.pages.daily.asyncio.sleep", side_effect=advance
        ):
            clock.now.return_value = now
            await dashboard._schedule_pump()

        self.assertEqual(refreshed, [True])
        self.assertEqual(dashboard._last_task_availability, (True, True))

    async def test_busy_alarm_is_cleared_without_persistence_or_retry(self):
        dashboard = AssistantDashboard.__new__(AssistantDashboard)
        dashboard._scheduled_run_at = datetime.now().astimezone()
        dashboard._scheduled_run_mode = controller.DAILY_MODE
        dashboard.running = True
        dashboard.tool_running = False
        dashboard.schedule_button = SimpleNamespace(
            content=None,
            bgcolor=None,
            color=None,
            tooltip=None,
        )
        logs = []
        dashboard.append_log = lambda level, message: logs.append((level, message))
        dashboard._safe_update = lambda: None

        sleep_calls = 0

        async def stop_after_trigger(_seconds):
            nonlocal sleep_calls
            sleep_calls += 1
            if sleep_calls >= 2:
                raise asyncio.CancelledError

        with patch("ui_app.pages.daily.asyncio.sleep", side_effect=stop_after_trigger):
            await dashboard._schedule_pump()

        self.assertIsNone(dashboard._scheduled_run_at)
        self.assertTrue(any("本次预约已取消" in message for _, message in logs))


if __name__ == "__main__":
    unittest.main()
