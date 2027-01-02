import asyncio
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, Mock, patch

import flet as ft
import main as controller
from controller.heart_teams import EXTERNAL, HeartTeams
from ui_app.dashboard import AssistantDashboard


TASK = controller.HEART_TEAM_TASK
IOS = ("甲", "IOS")
ANDROID = ("甲", "Android")
OTHER = ("乙", "IOS")


class HeartTeamTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "accounts.json"
        path = patch.object(controller, "STATUS_PATH", self.path)
        path.start()
        self.addCleanup(path.stop)
        self.state = {"version": controller.STATUS_VERSION, "accounts": {}}
        for account, system in (IOS, ANDROID, OTHER):
            record = controller._empty_system_state()
            record["task_enabled"] = dict.fromkeys(controller.TASK_ORDER, False)
            record["cross_region_enabled"] = system == "IOS"
            record["cross_region_task_enabled"] = dict.fromkeys(controller.TASK_ORDER, False)
            self.state["accounts"].setdefault(account, {"systems": {}})["systems"][system] = record
        controller.save_state(self.state, self.path)

    def read(self, region="same"):
        state, _ = controller.load_state(self.path)
        return HeartTeams(state, region)

    def test_independent_regions_keep_legacy_configuration_and_history(self):
        same = HeartTeams(self.state, "same")
        now = datetime.now().astimezone()
        controller.set_battle_progress(same.roles[IOS], TASK, now, 9, 20)
        controller.set_heart_team_role(same.roles[OTHER], "member")
        same.roles[OTHER]["task_enabled"][TASK] = True
        cross = controller.cross_region_task_state(same.roles[IOS], TASK)
        cross[TASK].update(completed_at=now.isoformat(), reserve_warning="未补满")
        self.assertEqual(same.positions(), {})
        same.add()
        same.rename(0, "  主力  ")
        same.move(IOS, (0, 0))
        same.move(ANDROID, (0, 1))
        same.move(EXTERNAL, (0, 2))
        same.apply()
        other = HeartTeams(self.state, "cross")
        other.add()
        other.move(IOS, (0, 1))
        with self.assertRaises(ValueError):
            other.move(ANDROID, (0, 0))
        other.apply()
        controller.save_state(self.state, self.path)
        saved = self.read()
        self.assertEqual(saved.teams[0]["name"], "主力")
        self.assertEqual(saved.teams[0]["slots"], [IOS, ANDROID, EXTERNAL])
        self.assertEqual(self.read("cross").positions(), {IOS: (0, 1)})
        self.assertEqual(controller.battle_progress(saved.roles[IOS], TASK, now), (9, 20))
        self.assertEqual(controller.heart_team_role(saved.roles[IOS]), "leader")
        self.assertEqual(controller.heart_team_role(saved.roles[ANDROID]), "member")
        self.assertEqual(controller.heart_team_role(saved.roles[OTHER]), "member")
        self.assertTrue(saved.roles[OTHER]["task_enabled"][TASK])
        self.assertFalse(saved.roles[ANDROID]["cross_region_enabled"])
        self.assertEqual(saved.roles[IOS]["cross_region_tasks"][TASK]["role"], "member")
        self.assertEqual(saved.roles[IOS]["cross_region_tasks"][TASK]["reserve_warning"], "未补满")
        self.assertEqual(saved.roles[IOS]["cross_region_tasks"][TASK]["completed_at"], now.isoformat())

    def test_swap_replace_remove_and_pause_affect_only_own_team(self):
        model = self.read()
        model.add()
        model.add()
        model.move(IOS, (0, 0))
        model.move(ANDROID, (1, 1))
        model.teams[1]["enabled"] = False
        model.apply()
        with self.assertRaises(ValueError):
            model.move(IOS, (1, 0))
        with self.assertRaises(ValueError):
            model.remove(1)
        with self.assertRaises(ValueError):
            model.rename(1, "第 1 队")
        model.move((0, 0), (1, 1))
        model.apply()
        self.assertFalse(model.roles[IOS]["task_enabled"][TASK])
        self.assertEqual(controller.heart_team_role(model.roles[IOS]), "member")
        self.assertTrue(model.roles[ANDROID]["task_enabled"][TASK])
        self.assertEqual(controller.heart_team_role(model.roles[ANDROID]), "leader")
        queue = controller.build_work_queue(model.state, datetime.now().astimezone())
        self.assertEqual([(item.account_name, item.system) for item in queue], [ANDROID])
        model.move(OTHER, (0, 0))
        model.move((1, 1), None)
        model.remove(1)
        model.apply()
        self.assertEqual(model.positions(), {OTHER: (0, 0)})
        for key in (ANDROID, IOS):
            self.assertFalse(model.roles[key]["task_enabled"][TASK])
            self.assertIsNone(controller.heart_team_role(model.roles[key]))

    def dashboard(self):
        page = SimpleNamespace(window=SimpleNamespace(), services=[], controls=[],
                               add=Mock(), run_task=Mock(), update=Mock())
        with patch("ui_app.dashboard.discover_running_mumu_instances", return_value=[]):
            ui = AssistantDashboard(page)
        ui._show_section("settings")
        ui._on_settings_navigation_click(SimpleNamespace(control=ui.settings_nav_items["heart"]))
        return ui

    def test_editor_search_drag_click_switch_and_task_settings(self):
        ui = self.dashboard()
        editor = ui.heart_editor
        self.assertTrue(ui.settings_section_hosts["heart"].visible)
        self.assertIs(ui.settings_section_hosts["heart"].content, editor.panel)
        self.assertIsNone(ui.settings_viewport.scroll)
        editor.search.value = "android"
        editor.search.on_change(None)
        self.assertEqual([card.data for card in editor.pool.controls], [ANDROID])
        editor.search.value = ""
        with patch.object(editor.teams, "scroll_to", new=AsyncMock()):
            asyncio.run(editor.add_button.on_click(None))
        source = editor.pool.controls[0]
        slots = editor.teams.controls[0].content.controls[1].controls
        target = slots[0].controls[1]
        drag = SimpleNamespace(control=target, src=source, accept=True)
        target.on_will_accept(drag)
        self.assertTrue(target.content.bgcolor)
        target.on_accept(drag)
        self.assertIsNone(target.content.bgcolor)
        self.assertEqual(self.read().positions(), {IOS: (0, 0)})
        self.assertTrue(ui.heart_team_role_setting.disabled)
        self.assertTrue(ui.task_settings_checks[TASK].disabled)
        self.assertFalse(ui.cross_region_heart_role.disabled)
        editor.pool.controls[0].content.on_click(None)
        editor._slot((0, 1), None).content.content.on_click(None)
        self.assertEqual(self.read().positions()[ANDROID], (0, 1))
        editor._card(ANDROID, (0, 1)).content.on_click(None)
        editor._card(IOS, (0, 0)).content.on_click(None)
        self.assertEqual(self.read().positions(), {ANDROID: (0, 0), IOS: (0, 1)})
        editor.drop_pool.on_accept(SimpleNamespace(control=editor.drop_pool, src=editor._card(IOS, (0, 1))))
        self.assertFalse(ui.heart_team_role_setting.disabled)
        self.assertEqual(self.read().positions(), {ANDROID: (0, 0)})
        tab = editor.tabs.controls[1]
        tab.on_click(SimpleNamespace(control=tab))
        self.assertEqual([card.data for card in editor.pool.controls], [IOS, OTHER])
        self.assertEqual(editor.model.teams, [])
        editor._save(HeartTeams.add)
        editor._drop(drag, (0, 0))
        self.assertEqual(self.read("cross").positions(), {})
        ui._on_settings_navigation_click(SimpleNamespace(control=ui.settings_nav_items["tasks"]))
        self.assertEqual(ui.settings_viewport.scroll, ft.ScrollMode.AUTO)

    def test_preserve_fresh_data_and_reject_stale_or_running_edits(self):
        ui = self.dashboard()
        editor = ui.heart_editor
        other = self.read()
        controller.set_battle_progress(other.roles[IOS], TASK, datetime.now().astimezone(), 6, 20)
        controller.save_state(other.state, self.path)
        self.assertTrue(editor._save(HeartTeams.add))
        self.assertEqual(self.read().roles[IOS][TASK]["battles_completed"], 6)
        stale = self.read()
        stale.rename(0, "新队名")
        stale.apply()
        controller.save_state(stale.state, self.path)
        self.assertFalse(editor._save(HeartTeams.add))
        self.assertEqual(editor.model.teams[0]["name"], "新队名")
        with patch.object(controller, "save_state", side_effect=OSError("只读")):
            self.assertFalse(editor._save(HeartTeams.add))
        self.assertEqual(len(editor.model.teams), 1)
        ui.running = True
        ui._set_global_settings_disabled(True)
        self.assertTrue(editor.panel.disabled)
        self.assertFalse(editor._save(HeartTeams.add))
        self.assertEqual(len(self.read().teams), 1)

    def test_bulk_changes_and_cross_account_switch_preserve_team_choices(self):
        ui = self.dashboard()
        editor = ui.heart_editor
        editor._save(HeartTeams.add)
        editor._save(lambda model: model.move(IOS, (0, 0)))
        editor._switch(SimpleNamespace(control=editor.tabs.controls[1]))
        editor._save(HeartTeams.add)
        editor._save(lambda model: model.move(IOS, (0, 2)))
        editor._save(lambda model: model.teams[0].update(enabled=False))
        self.assertTrue(ui.cross_region_task_checks[TASK].disabled)
        for enabled in (True, False):
            asyncio.run(ui._set_all_task_settings(enabled))
            record = self.read().roles[IOS]
            self.assertTrue(record["task_enabled"][TASK])
            self.assertFalse(record["cross_region_task_enabled"][TASK])
        for enabled in (False, True):
            ui.cross_region_enabled.value = enabled
            asyncio.run(ui._autosave_task_settings())
            saved = self.read("cross")
            self.assertEqual(saved.positions(), {IOS: (0, 2)})
            self.assertEqual(saved.available(IOS), enabled)
            self.assertTrue(ui.cross_region_heart_role.disabled)
            self.assertEqual(controller.heart_team_role(saved.roles[IOS]["cross_region_tasks"]), "member")
