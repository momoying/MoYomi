from __future__ import annotations

import importlib
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import main
import flet as ft
import ui
from controller import scheduler, state_store, task_services
from module import notifications
from ui_app.dashboard import AssistantDashboard
from ui_app.settings_store import load_ui_settings, save_ui_settings


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class ControllerCompatibilityTests(unittest.TestCase):
    def test_root_main_reexports_controller_api(self):
        required = {
            "ControllerServices",
            "TaskWork",
            "WorkItem",
            "build_services",
            "build_work_queue",
            "build_weekly_work_queue",
            "load_state",
            "save_state",
            "load_weekly_state",
            "save_weekly_state",
            "run",
            "run_weekly",
            "_empty_system_state",
        }
        self.assertTrue(required.issubset(vars(main)))
        self.assertIs(main.load_state, state_store.load_state)
        self.assertIs(main.build_work_queue, scheduler.build_work_queue)
        self.assertIs(main.build_services, task_services.build_services)

    def test_controller_modules_import_independently(self):
        modules = (
            "controller.constants",
            "controller.types",
            "controller.state_store",
            "controller.scheduler",
            "controller.task_services",
            "controller.daily_runner",
            "controller.weekly_runner",
        )
        for name in modules:
            self.assertIsNotNone(importlib.import_module(name))

    def test_root_main_is_only_a_compatibility_entrypoint(self):
        self.assertLessEqual(len((PROJECT_ROOT / "main.py").read_text(encoding="utf-8").splitlines()), 30)

    def test_heart_team_runner_receives_role_from_state_store(self):
        system_state = state_store._empty_system_state()
        state_store.set_heart_team_role(system_state, "leader")
        received = {}

        def runner(**kwargs):
            received.update(kwargs)
            return True

        outcome = task_services._invoke_task_runner(
            main.HEART_TEAM_TASK,
            runner,
            1,
            1,
            system_state,
        )

        self.assertTrue(outcome.completed)
        self.assertIsNone(outcome.result)
        self.assertEqual(received["role"], "leader")

    def test_unknown_merchant_price_is_a_successful_task_result(self):
        outcome = task_services._invoke_task_runner(
            main.MERCHANT_TASK,
            lambda: SimpleNamespace(value="unknown_price"),
            1,
            1,
            state_store._empty_system_state(),
        )

        self.assertTrue(outcome.completed)
        self.assertEqual(outcome.result, "unknown_price")

    def test_merchant_notification_reports_unknown_instead_of_no(self):
        now = datetime(2026, 8, 12, 12).astimezone()
        system_state = state_store._empty_system_state()
        state_store.record_task_completion(
            main.BOUNTY_TASK,
            system_state,
            now,
            region=main.SAME_REGION,
        )
        state_store.set_task_record_result(
            system_state,
            main.BOUNTY_TASK,
            "no_magatama_collaboration",
            region=main.SAME_REGION,
        )
        state_store.record_task_completion(main.MERCHANT_TASK, system_state, now)
        state_store.set_task_record_result(system_state, main.MERCHANT_TASK, "unknown_price")
        state = {"accounts": {"account": {"systems": {"IOS": system_state}}}}

        summary = notifications.build_detection_summary(state, now)

        self.assertIsNotNone(summary)
        self.assertIn("- 50 蓝票：未知", summary[2])

    def test_merchant_skip_helpers_live_in_scheduler(self):
        system_state = state_store._empty_system_state()
        state = {
            "accounts": {
                "account": {
                    "systems": {"IOS": system_state},
                }
            }
        }
        now = datetime.now().astimezone()
        now -= timedelta(days=(now.weekday() - 2) % 7)

        self.assertEqual(
            scheduler.mark_remaining_merchant_tasks_skipped(state, now),
            1,
        )
        self.assertTrue(
            scheduler.merchant_task_was_globally_skipped(system_state, now)
        )
        self.assertNotIn("task_is_enabled", vars(state_store))
        self.assertNotIn("task_is_due", vars(state_store))


class UiCompatibilityTests(unittest.TestCase):
    def test_root_ui_reexports_existing_entrypoints(self):
        self.assertIs(ui.AssistantDashboard, AssistantDashboard)
        self.assertIs(ui.load_ui_settings, load_ui_settings)
        self.assertIs(ui.save_ui_settings, save_ui_settings)
        self.assertTrue(callable(ui.main))

    def test_settings_store_still_writes_and_loads_atomically(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "ui_settings.json"
            settings = dict(ui.DEFAULT_SETTINGS)
            settings["error_screenshot_keep_count"] = 9
            save_ui_settings(settings, path)
            self.assertEqual(load_ui_settings(path)["error_screenshot_keep_count"], 9)

    def test_ui_page_modules_import_independently(self):
        modules = (
            "ui_app.components",
            "ui_app.runtime",
            "ui_app.pages.layout",
            "ui_app.pages.daily",
            "ui_app.pages.tools",
            "ui_app.pages.settings",
            "ui_app.pages.theme",
            "ui_app.dashboard",
        )
        for name in modules:
            self.assertIsNotNone(importlib.import_module(name))

    def test_dashboard_can_build_with_page_mixins(self):
        class FakePage:
            def __init__(self):
                self.window = SimpleNamespace(
                    width=None,
                    height=None,
                    min_width=None,
                    min_height=None,
                )
                self.services = []
                self.controls = []

            def add(self, *controls):
                self.controls.extend(controls)

            def run_task(self, *_args, **_kwargs):
                return None

            def update(self):
                return None

        page = FakePage()
        with patch(
            "ui_app.dashboard.discover_running_mumu_instances",
            return_value=[],
        ):
            dashboard = AssistantDashboard(page)
        self.assertEqual(len(page.controls), 1)
        self.assertTrue(dashboard.cards)
        with patch.object(dashboard, "_panel", side_effect=lambda _title, _icon, content, **_kwargs: content):
            settings = dashboard._build_task_settings_panel()
        controls = settings.controls
        same_heading = next(c for c in controls if isinstance(c, ft.Text) and c.value == "同区任务")
        same_grid = next(c for c in controls if isinstance(c, ft.ResponsiveRow))
        cross_grid = next(c for c in dashboard.cross_region_tasks_control.controls if isinstance(c, ft.ResponsiveRow))
        switches = next(c for c in controls if isinstance(c, ft.Row) and dashboard.cross_region_enabled in c.controls)
        self.assertEqual(dashboard.cross_region_enabled.label, "启用跨区账号")
        self.assertEqual(dashboard.cross_region_weekly_enabled.label, "启用跨区周常")
        self.assertEqual(switches.controls, [dashboard.cross_region_enabled, dashboard.cross_region_weekly_enabled])
        self.assertLess(controls.index(same_heading), controls.index(switches))
        self.assertLess(controls.index(same_grid), controls.index(dashboard.cross_region_tasks_control))
        for grid, checks in ((same_grid, dashboard.task_settings_checks),
                             (cross_grid, dashboard.cross_region_task_checks)):
            self.assertEqual(grid.columns, 12)
            self.assertEqual([cell.content for cell in grid.controls], list(checks.values()))
            self.assertTrue(all(cell.col == {"sm": 6, "md": 6} for cell in grid.controls))
            self.assertEqual((grid.spacing, grid.run_spacing), (4, 2))

    def test_root_ui_is_only_a_compatibility_entrypoint(self):
        self.assertLessEqual(len((PROJECT_ROOT / "ui.py").read_text(encoding="utf-8").splitlines()), 25)


class OcrModelPathTests(unittest.TestCase):
    @unittest.skipUnless(
        (PROJECT_ROOT / "models").is_dir(),
        "本地 OCR 模型不纳入版本控制，未安装时跳过模型完整性检查",
    )
    def test_models_directory_was_renamed_without_losing_models(self):
        models = PROJECT_ROOT / "models"
        self.assertTrue(models.is_dir())
        self.assertFalse((PROJECT_ROOT / ("mod" + "le")).exists())
        expected = {
            "ch_PP-OCRv4_det_infer",
            "ch_PP-OCRv4_rec_infer",
            "ch_ppocr_mobile_v2.0_cls_infer",
        }
        self.assertTrue(expected.issubset({path.name for path in models.iterdir()}))

    def test_source_files_do_not_reference_old_model_directory(self):
        old_name = "mod" + "le"
        for base in (PROJECT_ROOT / "module", PROJECT_ROOT / "tasks"):
            for path in base.rglob("*.py"):
                self.assertNotIn(old_name, path.read_text(encoding="utf-8"), path)


if __name__ == "__main__":
    unittest.main()
