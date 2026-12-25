"""独立工具页面与运行线程。"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
import threading
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any, Optional

import flet as ft

from ui_app.components import *
from ui_app.constants import *
from ui_app.settings_store import *
from ui_app.rokudo_panel import RokudoPanel


class ToolsPageMixin:
    def _build_super_oni_controls(self):
        self._super_oni_runs = {}
        self._super_oni_run_results = {}
        self._super_oni_lock = threading.RLock()
        saved = self.settings.get("super_oni_instances", [])
        saved = saved if isinstance(saved, list) else []
        bonus = self.settings.get("super_oni_bonus", [True, True])
        bonus = bonus if isinstance(bonus, list) and len(bonus) == 2 else [True, True]
        self.super_oni_primary_bonus = ft.Checkbox(label="使用觉醒加成", value=bonus[0] is not False)
        self.super_oni_secondary_bonus = ft.Checkbox(label="使用觉醒加成", value=bonus[1] is not False)
        self.super_oni_primary = ft.Dropdown(
            label="模拟器 1", value=str(saved[0]) if saved else None, dense=True,
            on_select=self._on_super_oni_instance_changed, expand=True,
        )
        self.super_oni_secondary = ft.Dropdown(
            label="模拟器 2（可选）", value=str(saved[1]) if len(saved) > 1 else "", dense=True,
            on_select=self._on_super_oni_instance_changed,
        )
        self.super_oni_refresh = ft.IconButton(
            icon=ft.Icons.SYNC_ROUNDED, tooltip="刷新正在运行的 MuMu 实例",
            on_click=self._refresh_super_oni_instances,
        )
        self.super_oni_progress = ft.Text(
            "已获得：未识别 / 50 张\n本次挑战：0 次\n阶段：等待启动",
            size=12, color=COLORS["muted"],
        )
        self.super_oni_secondary_progress = ft.Text(size=12, color=COLORS["muted"], visible=False)
        self.super_oni_primary_start = ft.Button(
            content="启动模拟器 1", icon=ft.Icons.PLAY_ARROW_ROUNDED,
            on_click=lambda _event: self._toggle_super_oni_slot(0),
        )
        self.super_oni_secondary_start = ft.Button(
            content="启动模拟器 2", icon=ft.Icons.PLAY_ARROW_ROUNDED,
            on_click=lambda _event: self._toggle_super_oni_slot(1),
        )
        self._refresh_super_oni_options()
        self.super_oni_options_control = ft.Column(
            [ft.Row([self.super_oni_primary, self.super_oni_refresh]), self.super_oni_primary_bonus,
             self.super_oni_primary_start, self.super_oni_progress,
             ft.Divider(height=8, color=COLORS["border"]),
             self.super_oni_secondary, self.super_oni_secondary_bonus,
             self.super_oni_secondary_start, self.super_oni_secondary_progress,
             ft.Text("自动锁阵；勾选时开启觉醒加成，未勾选时跳过加成操作。支持中途继续，刷满后关闭使用的加成并返回觉醒一层。",
                     size=12, color=COLORS["muted"])],
            spacing=8, visible=False,
        )
        return self.super_oni_options_control

    def _refresh_super_oni_options(self):
        instances = getattr(self, "mumu_instances", [])
        indexes = {str(item["index"]) for item in instances}
        if self.super_oni_primary.value not in indexes:
            preferred = str(self.settings.get("mumu_index"))
            self.super_oni_primary.value = preferred if preferred in indexes else str(instances[0]["index"]) if instances else None
        primary = next((item for item in instances if str(item["index"]) == self.super_oni_primary.value), None)
        secondary = next((item for item in instances if str(item["index"]) == self.super_oni_secondary.value), None)
        if secondary is None or primary is not None and secondary["adb_port"] == primary["adb_port"]:
            self.super_oni_secondary.value = ""
        self.super_oni_secondary_bonus.visible = bool(self.super_oni_secondary.value)
        for field, other in ((self.super_oni_primary, self.super_oni_secondary),
                             (self.super_oni_secondary, self.super_oni_primary)):
            selected = next((item for item in instances if str(item["index"]) == other.value), None)
            field.options = ([ft.DropdownOption(key="", text="不启用")] if field is self.super_oni_secondary else []) + [
                ft.DropdownOption(key=str(item["index"]), text=f'{item["name"]} · 实例 {item["index"]}')
                for item in instances if selected is None or item["adb_port"] != selected["adb_port"]
            ]
        self._reset_super_oni_results(preserve=True)
        self._sync_super_oni_controls()

    def _refresh_super_oni_instances(self, _event=None):
        if self.tool_running:
            return
        root = getattr(getattr(self, "mumu_path_field", None), "value", None) or self.settings["mumu_path"]
        self.mumu_instances = discover_running_mumu_instances(resolve_mumu_manager_path(root))
        if hasattr(self, "mumu_instance"):
            self.mumu_instance.options = self._mumu_dropdown_options()
            self._update_mumu_status()
        self._refresh_super_oni_options()
        self._safe_update()

    def _on_super_oni_instance_changed(self, _event=None):
        if getattr(self, "tool_running", False) and self.active_tool != "super_oni":
            return
        self.super_oni_primary.error_text = None
        self.super_oni_secondary.error_text = None
        self._refresh_super_oni_options()
        self._safe_update()

    def _reset_super_oni_results(self, stage="等待启动", *, preserve=False, slots=None):
        previous = getattr(self, "_super_oni_rows", {})
        self._super_oni_rows = {}
        for slot, (field, control) in enumerate(((self.super_oni_primary, self.super_oni_progress),
                                                (self.super_oni_secondary, self.super_oni_secondary_progress))):
            index = str(field.value or "")
            if index:
                self._super_oni_rows[index] = control
            if (slots is not None and slot not in slots) or (preserve and previous.get(index) is control):
                continue
            item = next((item for item in getattr(self, "mumu_instances", []) if str(item["index"]) == index), None)
            control.visible = field is self.super_oni_primary or item is not None
            label = f'{item["name"]} · 实例 {index}\n' if item else ""
            control.value = label + f"已获得：未识别 / 50 张\n本次挑战：0 次\n阶段：{stage}"
            control.color = COLORS["muted"]

    def _selected_super_oni_targets(self, slots=None):
        indexes = [str(field.value or "") for field in (self.super_oni_primary, self.super_oni_secondary)]
        self.super_oni_primary.error_text = None
        self.super_oni_secondary.error_text = None
        if not indexes[0] and (slots is None or 0 in slots):
            self.super_oni_primary.error_text = "请选择正在运行的实例"
            raise ValueError("请至少选择一个 MuMu 实例")
        if indexes[1] and indexes[0] == indexes[1]:
            self.super_oni_secondary.error_text = "两个模拟器不能相同"
            raise ValueError("两个模拟器不能选择同一个实例")
        targets = []
        for slot, index in enumerate(indexes):
            if slots is not None and slot not in slots:
                continue
            if not index:
                if slots is not None:
                    self.super_oni_secondary.error_text = "请选择正在运行的实例"
                    raise ValueError("请先选择模拟器 2")
                continue
            target = next((item for item in getattr(self, "mumu_instances", []) if str(item["index"]) == index), None)
            if target is None:
                raise ValueError("所选 MuMu 实例已不可用，请刷新实例列表")
            bonus = self.super_oni_primary_bonus if slot == 0 else self.super_oni_secondary_bonus
            targets.append(dict(target, enable_bonus=bool(bonus.value)))
        if len({item["adb_port"] for item in targets}) != len(targets):
            raise ValueError("所选实例的 ADB 地址重复，请刷新实例列表")
        return targets

    def _sync_super_oni_controls(self):
        busy = getattr(self, "tool_running", False)
        stopping_all = busy and self.tool_stop_event.is_set()
        other_tool = busy and self.active_tool != "super_oni"
        for slot, (field, bonus, button) in enumerate((
                (self.super_oni_primary, self.super_oni_primary_bonus, self.super_oni_primary_start),
                (self.super_oni_secondary, self.super_oni_secondary_bonus, self.super_oni_secondary_start))):
            run = self._super_oni_runs.get(slot)
            stopping = run is not None and run["stop_event"].is_set()
            field.disabled = bonus.disabled = other_tool or run is not None or stopping_all
            button.disabled = other_tool or stopping_all or stopping or not field.value
            button.content = f"{'停止中' if stopping else '停止' if run else '启动'}模拟器 {slot + 1}"
            button.icon = ft.Icons.STOP_ROUNDED if run else ft.Icons.PLAY_ARROW_ROUNDED
        self.super_oni_refresh.disabled = busy

    def _toggle_super_oni_slot(self, slot):
        with self._super_oni_lock:
            run = self._super_oni_runs.get(slot)
            if run is not None:
                run["stop_event"].set()
                self._sync_super_oni_controls()
                self._safe_update()
            else:
                self._start_super_oni_slots((slot,))

    def _start_super_oni_slots(self, slots=None):
        with self._super_oni_lock:
            if self.active_tool != "super_oni" or self.running:
                self.append_tool_log("ERROR", "一键长草正在运行，不能同时启动小工具")
                return
            if self.tool_running and self.tool_stop_event.is_set():
                return
            try:
                targets = self._selected_super_oni_targets(slots)
                active_ports = {run["target"]["adb_port"] for run in self._super_oni_runs.values()}
                targets = [target for target in targets if target["adb_port"] not in active_ports]
                if not targets:
                    return
                primary = getattr(self, "mumu_instance", None)
                if primary is not None and str(primary.value) not in {str(item["index"]) for item in self.mumu_instances}:
                    primary.value = targets[0]["index"]
                if not self.save_settings():
                    self.tool_status.value = "设置保存失败，请检查设置页的 MuMu 配置"
                    self.tool_status.color = COLORS["error"]
                    self._safe_update()
                    return
            except ValueError as exc:
                self.tool_status.value = str(exc)
                self.tool_status.color = COLORS["warning"]
                self._safe_update()
                return
            if not self.tool_running:
                self._super_oni_run_results.clear()
                self.tool_stop_event.clear()
                self._begin_tool_run()
            jobs = []
            for target in targets:
                slot = 0 if str(target["index"]) == self.super_oni_primary.value else 1
                stop_event = threading.Event()
                self._super_oni_runs[slot] = {"target": target, "stop_event": stop_event}
                self._super_oni_run_results.pop(slot, None)
                self._reset_super_oni_results("运行中", slots=(slot,))
                jobs.append((slot, target, stop_event))
            self.tool_status.value = f"超鬼王刷票：{len(self._super_oni_runs)} 个模拟器运行中"
            self.tool_status.color = COLORS["active"]
            self._sync_super_oni_controls()
            self._safe_update()
            for slot, target, stop_event in jobs:
                try:
                    self.page.run_thread(self._super_oni_worker, slot, target, stop_event, dict(self.settings))
                except Exception as exc:
                    self._apply_super_oni_result({"slot": slot, "run_token": stop_event,
                        "instance_index": str(target["index"]), "success": False, "stopped": False, "reason": str(exc)})
                    self._apply_super_oni_finished(slot, stop_event,
                        {"success": False, "stopped": False, "reason": str(exc)})
                    self._safe_update()

    def _super_oni_worker(self, slot, target, stop_event, settings):
        from ui_app.tool_sessions import run_super_oni_targets

        def emit(kind, payload):
            if kind != "tool_log":
                payload = dict(payload, slot=slot, run_token=stop_event)
            self.ui_queue.put((kind, payload))

        try:
            result = run_super_oni_targets(settings, [target], stop_event, self._load_tool_module, emit)
        except Exception as exc:
            result = {"success": False, "stopped": stop_event.is_set(), "reason": str(exc)}
            emit("super_oni_result", dict(result, instance_index=str(target["index"])))
        self.ui_queue.put(("super_oni_finished", {"slot": slot, "run_token": stop_event, "result": result}))

    def _apply_super_oni_finished(self, slot, run_token, result):
        with self._super_oni_lock:
            if self._super_oni_runs.get(slot, {}).get("stop_event") is not run_token:
                return
            del self._super_oni_runs[slot]
            self._super_oni_run_results[slot] = result
            if self._super_oni_runs:
                self.tool_status.value = f"超鬼王刷票：{len(self._super_oni_runs)} 个模拟器运行中"
                self._sync_super_oni_controls()
                return
            results = list(self._super_oni_run_results.values())
            failures = [item.get("reason") or "执行失败" for item in results if not item["success"]]
            self._apply_tool_finished(success=not failures, stopped=any(item["stopped"] for item in results),
                                      tool_name="super_oni", reason="；".join(failures) or None)

    def _super_oni_event_is_current(self, payload):
        return ("run_token" not in payload or
                self._super_oni_runs.get(payload["slot"], {}).get("stop_event") is payload["run_token"])

    def _set_super_oni_controls_disabled(self, disabled):
        for name in ("super_oni_primary", "super_oni_secondary", "super_oni_refresh",
                     "super_oni_primary_bonus", "super_oni_secondary_bonus",
                     "super_oni_primary_start", "super_oni_secondary_start"):
            control = getattr(self, name, None)
            if control is not None:
                control.disabled = disabled

    def _apply_super_oni_progress(self, progress):
        if self.active_tool != "super_oni" or not self._super_oni_event_is_current(progress):
            return
        tickets = progress.get("tickets")
        count = "未识别" if tickets is None else str(tickets)
        index = str(progress.get("instance_index", ""))
        control = getattr(self, "_super_oni_rows", {}).get(index, self.super_oni_progress)
        label = f'{progress["instance_name"]}\n' if progress.get("instance_name") else ""
        control.value = (label + f"已获得：{count} / 50 张\n"
                                         f"本次挑战：{progress.get('attempts', 0)} 次\n"
                                         f"阶段：{progress.get('stage', '等待启动')}")

    def _apply_super_oni_result(self, result):
        if not self._super_oni_event_is_current(result):
            return
        completed = ("已刷满，已关闭加成并返回觉醒一层" if result.get("enable_bonus", True)
                     else "已刷满，已返回觉醒一层")
        stage = ("已安全停止" if result["stopped"] else completed
                 if result["success"] else "失败：" + str(result.get("reason") or "执行失败"))
        self._apply_super_oni_progress(dict(result, stage=stage))
        control = self._super_oni_rows.get(str(result["instance_index"]))
        if control is not None:
            control.color = COLORS["done"] if result["success"] else COLORS["error"]

    def _build_baigui_controls(self):
        self.baigui_preset_field = ft.TextField(
            label="阵容", value="六级金鱼姬（荒川）", read_only=True, dense=True,
        )
        self.baigui_nickname_field = ft.TextField(
            label="当前账号完整游戏昵称", value=self.settings.get("baigui_nickname", ""), dense=True,
            helper="用于定位本人血量；留空时无法触发低血策略。", helper_max_lines=2,
        )
        self.baigui_return_home_field = ft.Checkbox(
            label="完成后返回庭院", value=self.settings.get("baigui_return_home", True),
        )
        self.baigui_progress = ft.Text("阶段：未确认 · 回目：未确认\n本局：未完成 · 周币：未确认\n血量：未确认 · 经营：未确认", size=12, color=COLORS["muted"])
        self.baigui_options_control = ft.Column(
            [self.baigui_preset_field, ft.Text("每次完成一局后停止", size=12, color=COLORS["muted"]),
             self.baigui_nickname_field, self.baigui_return_home_field, self.baigui_progress], spacing=8, visible=False,
        )
        return self.baigui_options_control

    def _baigui_settings_values(self):
        if type(self.baigui_return_home_field.value) is not bool:
            raise ValueError("返回庭院必须为勾选状态")
        return {"baigui_preset_name": DEFAULT_SETTINGS["baigui_preset_name"], "baigui_return_home": self.baigui_return_home_field.value,
                "baigui_nickname": str(self.baigui_nickname_field.value or "").strip()}

    def _set_baigui_controls_disabled(self, disabled):
        for name in ('baigui_preset_field', 'baigui_nickname_field', 'baigui_return_home_field'):
            control = getattr(self, name, None)
            if control is not None:
                control.disabled = disabled

    def _apply_baigui_progress(self, progress):
        if self.active_tool != "baigui":
            return
        def value(key):
            item = progress.get(key)
            return "未确认" if item is None else str(item)
        completed = progress.get('completed_matches')
        match_status = '已完成' if type(completed) is int and completed == 1 else '未完成' if type(completed) is int and completed == 0 else '未确认'
        late = progress.get('late_game')
        mode = '低血不留本金' if late is True else '保留50金币' if late is False else '未确认'
        self.baigui_progress.value = (f"阶段：{value('stage')} · 回目：{value('round')}\n"
                                      f"本局：{match_status} · 周币：{value('weekly')}\n"
                                      f"血量：{value('life')} · 经营：{mode}")

    def _build_tool_selector(self) -> ft.Container:
        controls = []
        for key, label in TOOL_LABELS.items():
            item = ft.Container(
                data=key,
                padding=ft.Padding.symmetric(horizontal=20, vertical=10),
                border_radius=8,
                bgcolor="#171E2A",
                content=ft.Text(label, size=13, color=COLORS["text"]),
                on_click=self._on_tool_selected,
            )
            self.tool_nav_items[key] = item
            controls.append(item)
        self._apply_tool_navigation_style()
        return ft.Container(
            bgcolor="#20232B",
            border_radius=10,
            padding=4,
            content=ft.Row(controls, spacing=4, scroll=ft.ScrollMode.AUTO),
        )


    def _apply_tool_navigation_style(self) -> None:
        for key, item in self.tool_nav_items.items():
            selected = key == self.active_tool
            item.bgcolor = COLORS["active_bg"] if selected else "#171E2A"
            item.content.color = COLORS["active"] if selected else COLORS["text"]
            item.border = ft.Border.all(
                1,
                COLORS["active"] if selected else "transparent",
            )


    def _on_tool_selected(self, event: Any) -> None:
        if self.tool_running:
            return
        tool_name = str(event.control.data)
        if tool_name not in TOOL_LABELS:
            return
        self.active_tool = tool_name
        self._apply_tool_navigation_style()
        self.tool_title.value = TOOL_LABELS[tool_name]
        self.tool_description.value = TOOL_DESCRIPTIONS[tool_name]
        self.secret_attempts_control.visible = tool_name == "secret_battle"
        self.market_refresh_count_control.visible = tool_name == "market_sniper"
        self.super_oni_options_control.visible = tool_name == "super_oni"
        self.baigui_options_control.visible = tool_name == "baigui"
        self._show_rokudo_panel()
        self.tool_start_button.content = "全部启动" if tool_name == "super_oni" else "开始"
        self.tool_start_button.disabled = False
        if tool_name == "super_oni":
            self.tool_status.value = "请停留在觉醒一层界面，游戏将自动上阵"
            self.tool_status.color = COLORS["muted"]
        elif tool_name == "baigui":
            from tasks.Baigui.baigui import availability
            status = availability()
            self.tool_start_button.disabled = not status["ready"]
            self.tool_status.value = status["reason"]
            self.tool_status.color = COLORS["warning"]
        else:
            self.tool_status.value = "等待启动"
            self.tool_status.color = COLORS["muted"]
        self._safe_update()


    _capture_continuous = False
    _capture_message = ""
    _capture_color = "muted"
    _capture_directory: Optional[Path] = None
    _capture_hide_timer: Optional[asyncio.TimerHandle] = None

    def _hide_capture_result(self):
        self._capture_hide_timer = None
        if self.screenshot_stop_event is not None:
            return
        self._capture_message = ""
        self._capture_directory = None
        self._sync_capture_controls()
        self._safe_update()

    def _schedule_capture_hide(self):
        if self._capture_hide_timer is not None:
            self._capture_hide_timer.cancel()
        delay = 8 if self._capture_color in ("error", "warning") else 4
        self._capture_hide_timer = asyncio.get_running_loop().call_later(delay, self._hide_capture_result)

    def _build_capture_controls(self):
        self.screenshot_button = ft.Button(
            content="截图", icon=ft.Icons.PHOTO_CAMERA_OUTLINED, on_click=self._take_tool_screenshot,
        )
        self.screenshot_series_button = ft.Button(
            on_click=self._toggle_tool_screenshots,
        )
        self.screenshot_status = ft.Text(size=13, selectable=True, expand=True)
        self.screenshot_folder = ft.IconButton(
            icon=ft.Icons.FOLDER_OPEN, tooltip="打开保存目录", on_click=self._open_capture_directory,
        )
        self.screenshot_result = ft.Row([self.screenshot_status, self.screenshot_folder])
        self._sync_capture_controls()
        return ft.Row([self.screenshot_button, self.screenshot_series_button], spacing=8)

    def _sync_capture_controls(self):
        stop = self.screenshot_stop_event
        series = stop is not None and self._capture_continuous
        self.screenshot_button.disabled = stop is not None
        button = self.screenshot_series_button
        button.disabled = stop is not None and (not series or stop.is_set())
        button.content = "停止连续截图" if series else "开始连续截图"
        button.icon = ft.Icons.STOP_CIRCLE_ROUNDED if series else ft.Icons.PHOTO_LIBRARY_OUTLINED
        button.icon_color = COLORS["error"] if series else None
        self.screenshot_status.value = self._capture_message
        self.screenshot_status.color = COLORS[self._capture_color]
        self.screenshot_result.visible = self.screenshot_status.visible = bool(self._capture_message)
        self.screenshot_folder.visible = self._capture_directory is not None
        target = self._selected_mumu()
        hint = f"截图目标 · 设置中的实例 {target['index']}" if target else "请先在设置中选择 MuMu 实例"
        self.screenshot_button.tooltip = hint
        button.tooltip = "停止本次连续截图" if series else hint

    async def _open_capture_directory(self, _event):
        if self._capture_directory is None:
            return
        try:
            os.startfile(self._capture_directory)
        except OSError as exc:
            self._capture_message = f"无法打开保存目录 · {exc}"
            self._capture_color = "warning"
            self._schedule_capture_hide()
            self._sync_capture_controls()
            self._safe_update()

    def _show_rokudo_panel(self):
        visible = self.active_tool == "rokudo"
        self.rokudo.show(visible)
        self.duel_options.visible = self.active_tool == "duel_drop"
        self.standard_tool_status.visible = self.tool_log_view.visible = not visible

    def _build_tools_page(self) -> ft.Control:
        capture_actions = self._build_capture_controls()
        if not hasattr(self, "rokudo"):
            self.rokudo = RokudoPanel(self.settings, self._save_ui_changes)
            self.duel_target = ft.TextField(
                value=str(self.settings.get("duel_target", "")), hint_text="输入目标分数",
                keyboard_type=ft.KeyboardType.NUMBER, dense=True, width=168,
                border=ft.InputBorder.NONE, border_radius=6, filled=True, fill_color="#10FFFFFF",
                hover_color="transparent", text_size=14, color=COLORS["text"],
                content_padding=ft.Padding.only(left=8, right=8, top=5),
                height=34, text_vertical_align=.5,
            )
            self.duel_score = ft.Text("当前分数 —", size=15, color=COLORS["text"])
            self.duel_record = ft.Text("0 胜 · 0 负", size=13, color=COLORS["muted"])
            self.duel_options = ft.Column([
                ft.Row([ft.Text("目标分数", size=14, expand=True), self.duel_target]),
                ft.Row([self.duel_score, self.duel_record], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
            ], spacing=14)
        self.standard_tool_status = ft.Column([
            ft.Divider(height=8, color=COLORS["border"]),
            ft.Row([ft.Icon(ft.Icons.INFO_OUTLINE_ROUNDED, size=16, color=COLORS["active"]),
                    self.tool_status], spacing=7),
        ], spacing=12)
        self._show_rokudo_panel()
        self.tool_title = ft.Text(
            TOOL_LABELS[self.active_tool],
            size=18,
            weight=ft.FontWeight.BOLD,
            color=COLORS["text"],
        )
        selector = self._build_tool_selector()
        tool_card = self._panel(
            "工具控制",
            ft.Icons.BUILD_ROUNDED,
            ft.Column(
                [
                    self.tool_title,
                    self.tool_description,
                    self.secret_attempts_control,
                    self.market_refresh_count_control,
                    self._build_super_oni_controls(),
                    self.rokudo.options,
                    self.duel_options,
                    self._build_baigui_controls(),
                    self.standard_tool_status,
                ],
                spacing=12,
                scroll=ft.ScrollMode.AUTO,
                expand=True,
            ),
            actions=self.tool_start_button,
        )
        tool_log_panel = self._panel(
            "小工具日志",
            ft.Icons.TERMINAL_ROUNDED,
            ft.Column([self.screenshot_result, self.tool_log_view, self.rokudo.logs], expand=True),
            expand=True,
            actions=capture_actions,
        )
        content = ft.Row(
            [
                ft.Container(tool_card, width=440),
                tool_log_panel,
            ],
            spacing=14,
            expand=True,
            vertical_alignment=ft.CrossAxisAlignment.STRETCH,
        )
        return ft.Column([selector, content], spacing=14, expand=True)


    async def _take_tool_screenshot(self, _event: Any = None) -> None:
        self._start_tool_capture(continuous=False)

    async def _toggle_tool_screenshots(self, _event: Any = None) -> None:
        if self.screenshot_stop_event is None:
            self._start_tool_capture(continuous=True)
        elif self._capture_continuous and not self.screenshot_stop_event.is_set():
            self.screenshot_stop_event.set()
            self._capture_message = "正在停止连续截图…"
            self._sync_capture_controls()
            self._safe_update()

    def _start_tool_capture(self, *, continuous: bool) -> None:
        if self.screenshot_stop_event is not None:
            return
        if self._capture_hide_timer is not None:
            self._capture_hide_timer.cancel()
            self._capture_hide_timer = None
        self._capture_directory = None
        target = self._selected_mumu()
        if target is None:
            self._capture_message = "请先在设置中选择运行中的 MuMu 实例"
            self._capture_color = "warning"
            self._schedule_capture_hide()
            self._sync_capture_controls()
            self._safe_update()
            return
        settings = dict(self.settings)
        stop_event = self.screenshot_stop_event = threading.Event()
        self._capture_continuous = continuous
        if continuous:
            self._capture_message = f"连续截图中 · 实例 {target['index']} · 间隔 {settings['screenshot_interval']:g} 秒"
        else:
            self._capture_message = f"正在截图 · 实例 {target['index']}"
        self._capture_color = "active"
        self._sync_capture_controls()
        self._safe_update()
        self.page.run_thread(self._tool_capture_worker, settings, dict(target), stop_event, continuous)

    def _tool_capture_worker(self, settings, target, stop_event, continuous):
        from ui_app.tool_sessions import capture_tool_screenshots

        path = None
        error = None
        try:
            directory = capture_tool_screenshots(settings, target, stop_event, continuous=continuous)
            if directory is not None and (directory / "00001.png").is_file():
                path = directory if continuous else directory / "00001.png"
        except Exception as exc:
            error = str(exc)
        self.ui_queue.put(("tool_capture_finished", (stop_event, path, error)))

    def _apply_tool_capture_finished(self, stop_event, path, error):
        if stop_event is not self.screenshot_stop_event:
            return
        self.screenshot_stop_event = None
        if error:
            self._capture_message = f"截图失败 · {error}"
            self._capture_color = "error"
        elif path is not None:
            self._capture_directory = Path(path) if self._capture_continuous else Path(path).parent
            self._capture_message = f"已保存 · {path}"
            self._capture_color = "done"
        else:
            self._capture_message = "已停止，未保存截图"
            self._capture_color = "muted"
        self._capture_continuous = False
        self._schedule_capture_hide()
        self._sync_capture_controls()


    def _load_tool_module(self, tool_name: str):
        path = TOOL_MODULE_PATHS[tool_name]
        if not path.is_file():
            raise FileNotFoundError(f"小工具脚本不存在：{path}")
        module_name = f"yyshelper_tool_{tool_name}"
        spec = importlib.util.spec_from_file_location(module_name, path)
        if spec is None or spec.loader is None:
            raise ImportError(f"无法加载小工具：{path}")
        module = importlib.util.module_from_spec(spec)
        # 临时模块名用于每次重新加载，包路径仍须保留，供运行期相对导入使用。
        module.__package__ = '.'.join(path.parent.relative_to(ROOT_DIR).parts)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
        return module


    def start_selected_tool(self, _event: Any = None) -> None:
        if self.active_tool == "super_oni":
            self._start_super_oni_slots()
            return
        if self.tool_running:
            return
        if self.running:
            if self.active_tool == "rokudo":
                self.rokudo.show_issue("请先停止一键长草，再启动六道之门")
                self._safe_update()
                return
            self.append_tool_log("ERROR", "一键长草正在运行，不能同时启动小工具")
            return
        if self.active_tool == "baigui":
            from tasks.Baigui.baigui import availability
            status = availability()
            if not status["ready"]:
                self.tool_status.value = status["reason"]
                self.tool_status.color = COLORS["warning"]
                self._safe_update()
                return
        if self.active_tool == "secret_battle":
            try:
                attempts = int(str(self.secret_attempts_field.value).strip())
            except ValueError:
                attempts = 0
            if attempts <= 0:
                self.tool_status.value = "请填写大于 0 的协战次数"
                self.tool_status.color = COLORS["warning"]
                self.append_tool_log("WARN", "协战次数为 0，请先填写可用次数")
                self._safe_update()
                return
        if self.active_tool == "market_sniper":
            try:
                refresh_count = int(str(self.market_refresh_count_field.value).strip())
            except ValueError:
                refresh_count = 0
            if refresh_count <= 0:
                self.tool_status.value = "请填写大于 0 的刷新次数"
                self.tool_status.color = COLORS["warning"]
                self.append_tool_log("WARN", "刷新次数需大于 0")
                self._safe_update()
                return
        if self.active_tool == "rokudo" and not self.rokudo.validate():
            self._safe_update()
            return
        if self.active_tool == "duel_drop":
            value = (self.duel_target.value or "").strip()
            if not value.isdecimal() or len(value) > 5:
                self.tool_status.value = "请输入 0 至 99999 的整数分数"
                self.tool_status.color = COLORS["warning"]
                self._safe_update()
                return
            self.duel_run_target = int(value)
        self.refresh_mumu_instances()
        if not self.save_settings():
            self.tool_status.value = "请先在设置页选择可用的 MuMu 实例"
            self.tool_status.color = COLORS["error"]
            if self.active_tool == "rokudo":
                self.rokudo.show_issue(self.settings_message.value or self.tool_status.value)
            self._show_section("settings")
            return

        self.tool_stop_event.clear()
        if self.active_tool == 'baigui':
            self._apply_baigui_progress({'stage': '启动检查', 'completed_matches': 0})
        self._begin_tool_run()
        self._safe_update()
        self.page.run_thread(self._tool_worker, self.active_tool)

    def _begin_tool_run(self):
        self.tool_running = True
        self.tool_start_button.content = "全部停止" if self.active_tool == "super_oni" else "停止"
        self.tool_start_button.disabled = False
        self.tool_start_button.icon = ft.Icons.STOP_ROUNDED
        self.tool_start_button.bgcolor = COLORS["error_bg"]
        self.tool_start_button.color = COLORS["error"]
        self.start_button.disabled = True
        self.refresh_button.disabled = True
        self.secret_attempts_field.disabled = True
        self.market_refresh_count_field.disabled = True
        self._set_baigui_controls_disabled(True)
        self._set_super_oni_controls_disabled(True)
        self._set_global_settings_disabled(True)
        self.running_badge.visible = True
        self.running_badge_text.value = f"{TOOL_LABELS[self.active_tool]}运行中"
        self.tool_status.value = f"{TOOL_LABELS[self.active_tool]}正在运行"
        self.tool_status.color = COLORS["active"]
        if self.active_tool == "duel_drop":
            self.duel_target.read_only = True
            self._apply_duel_progress("识别大厅分数", None, 0, 0)
        if self.active_tool == "rokudo":
            self.rokudo.begin()
            self.tool_start_button.content = ft.Row([
                ft.ProgressRing(width=14, height=14, stroke_width=2, color=COLORS["error"]),
                ft.Text("停止")], tight=True)
        else:
            self.append_tool_log("INFO", f"准备启动{TOOL_LABELS[self.active_tool]}")


    def _apply_duel_progress(self, stage, score, wins, losses):
        self.duel_score.value = f"当前分数 {score if score is not None else '—'}"
        self.duel_record.value = f"{wins} 胜 · {losses} 负"
        if not self.tool_stop_event.is_set():
            self.tool_status.value = stage

    def _signal_tool_stop(self) -> None:
        self.tool_stop_event.set()
        with self._super_oni_lock:
            for run in self._super_oni_runs.values():
                run["stop_event"].set()

    def stop_selected_tool(self, _event: Any = None) -> None:
        if not self.tool_running:
            return
        self._signal_tool_stop()
        if self.active_tool == "super_oni":
            with self._super_oni_lock:
                self._sync_super_oni_controls()
        self.tool_start_button.disabled = True
        self.tool_start_button.content = "停止中"
        self.tool_status.value = "正在等待当前截图步骤结束"
        self.tool_status.color = COLORS["warning"]
        if self.active_tool == "rokudo":
            self.tool_start_button.content = "正在停止…"
            self.rokudo.stop()
        else:
            self.append_tool_log("WARN", "已请求安全停止小工具")
        self._safe_update()


    def toggle_selected_tool(self, event: Any = None) -> None:
        if self.tool_running:
            self.stop_selected_tool(event)
        else:
            self.start_selected_tool(event)


    def _tool_worker(self, tool_name: str) -> None:
        from module.game_restart import GameExited
        from module.task_execution import ExecutionReport, ScreenshotUnavailable, run_task_call
        from ui_app.tool_sessions import restart_failed_tool

        def log(level, message):
            if tool_name != "rokudo":
                self.append_tool_log(level, message)

        writer = LineWriter(lambda line: log("INFO", line))
        success = False
        failure_reason = None
        failure_stage = "failed"
        error_picture = None
        report = ExecutionReport(stage="初始化工具")
        previous_interval: Optional[float] = None
        try:
            from module import automation
            from module.diagnostics import configure_error_screenshots

            configure_error_screenshots(
                int(self.settings["error_screenshot_keep_count"])
            )

            automation.configure_runtime_paths(
                str(self.settings["adb_path"]),
                str(self.settings["mumu_path"]),
            )
            if not automation.configure_mumu_target(
                str(self.settings["adb_port"]),
                str(self.settings["mumu_index"]),
            ):
                raise OSError(f"无法连接 MuMu ADB：{self.settings['adb_port']}")
            previous_interval = automation.config.get("screenshot_speed", 0.5)
            module = self._load_tool_module(tool_name)
            battle_interval = float(self.settings["battle_detection_interval"])
            if hasattr(module, "BATTLE_SCREENSHOT_INTERVAL"):
                module.BATTLE_SCREENSHOT_INTERVAL = battle_interval
            if tool_name == "secret_battle" and hasattr(
                module,
                "SCREENSHOT_INTERVAL",
            ):
                module.SCREENSHOT_INTERVAL = battle_interval
            if tool_name == "market_sniper" and hasattr(
                module,
                "SCREENSHOT_INTERVAL",
            ):
                module.SCREENSHOT_INTERVAL = float(
                    self.settings["screenshot_interval"]
                )
            with redirect_stdout(writer), redirect_stderr(writer):
                if tool_name == "secret_battle":
                    runner = lambda: module.run(
                        stop_event=self.tool_stop_event, attempts=int(self.settings["secret_battle_attempts"]),
                        attempts_callback=self._queue_secret_attempts,
                    )
                elif tool_name == "market_sniper":
                    runner = lambda: module.run(
                        refresh_count=int(self.settings["market_sniper_refresh_count"]),
                        stop_event=self.tool_stop_event,
                    )
                elif tool_name == "baigui":
                    runner = lambda: module.run(
                        stop_event=self.tool_stop_event,
                        preset_name=self.settings["baigui_preset_name"], return_home=self.settings["baigui_return_home"],
                        nickname=self.settings.get("baigui_nickname", ""),
                        progress_callback=lambda progress: self.ui_queue.put(("baigui_progress", dict(progress))),
                    )
                elif tool_name == "duel_drop":
                    runner = lambda: module.run(
                        target=self.duel_run_target, stop_event=self.tool_stop_event,
                        progress_callback=lambda *values: self.ui_queue.put(("duel_progress", values)),
                    )
                elif tool_name == "rokudo":
                    def publish(kind, *values):
                        self.ui_queue.put(("rokudo", (kind, *values)))

                    runner = lambda: module.run(
                        max_runs=self.rokudo.target,
                        stop_event=self.tool_stop_event,
                        accept_bounty_magatama=self.rokudo.accept_jade,
                        click_callback=lambda *args: publish("click", *args),
                        timing_callback=lambda *args: publish("timing", *args),
                        touch_callback=lambda mode: publish("touch", mode),
                        progress_callback=publish,
                    )
                else:
                    runner = lambda: module.run(stop_event=self.tool_stop_event)
                with automation.touch_session(self.settings.get("touch_method")):
                    result, report = run_task_call(runner, stop_event=self.tool_stop_event)
                if (report.exception is not None and not report.cancelled
                        and not isinstance(report.exception, (ScreenshotUnavailable, GameExited))):
                    raise report.exception
                success = bool(getattr(result, "completed", result)) or report.cancelled
                if not success:
                    failure_reason = report.reason or '执行失败'
                    log("ERROR", f"{TOOL_LABELS.get(tool_name, tool_name)}/{report.stage or '执行'}：{report.reason or '执行失败'}")
        except Exception as exc:
            failure_stage = "exception"
            if self.tool_stop_event.is_set():
                success = True
            else:
                failure_reason = str(exc)
                log(
                    "ERROR",
                    f"{TOOL_LABELS.get(tool_name, tool_name)}/{report.stage or '初始化'}发生异常：{exc}",
                )
                self._report_ui_exception(
                    f"小工具线程 {TOOL_LABELS.get(tool_name, tool_name)}",
                    exc,
                )
        finally:
            if not success and not self.tool_stop_event.is_set():
                try:
                    from module.diagnostics import capture_error_screenshot

                    error_picture = capture_error_screenshot(
                        tool_name, report.stage or failure_stage,
                        **({"frame": report.frame} if report.frame is not None else {}),
                    )
                except Exception as exc:
                    log("ERROR", f"报错截图保存失败：{exc}")
                if previous_interval is not None:
                    message = restart_failed_tool(automation, report, self.tool_stop_event)
                    if message:
                        failure_reason = f"{failure_reason}。{message}"
                        log("WARN", message)
            if previous_interval is not None:
                try:
                    from module import automation

                    automation.config["screenshot_speed"] = previous_interval
                except Exception:
                    pass
            writer.flush()
            self.ui_queue.put(
                (
                    "tool_finished",
                    {
                        "success": success,
                        "stopped": self.tool_stop_event.is_set(),
                        "tool_name": tool_name,
                        "reason": failure_reason,
                        **({"error_picture": error_picture} if tool_name == "rokudo" else {}),
                    },
                )
            )


    def _queue_secret_attempts(self, remaining: int) -> None:
        self.ui_queue.put(("secret_attempts", max(0, int(remaining))))


    def _apply_secret_attempts(self, remaining: int) -> None:
        remaining = max(0, int(remaining))
        self.secret_attempts_field.value = str(remaining)
        try:
            self._save_ui_changes({"secret_battle_attempts": remaining})
        except OSError as exc:
            self._append_tool_log_now("ERROR", f"保存剩余协战次数失败：{exc}")


    def _apply_tool_finished(
        self,
        success: bool,
        stopped: bool,
        tool_name: str,
        reason: str | None = None,
        error_picture: str | None = None,
    ) -> None:
        self.tool_running = False
        self.tool_start_button.disabled = False
        self.tool_start_button.content = "全部启动" if tool_name == "super_oni" else "开始"
        self.tool_start_button.icon = ft.Icons.PLAY_ARROW_ROUNDED
        self.tool_start_button.bgcolor = COLORS["active"]
        self.tool_start_button.color = "#07111F"
        self.start_button.disabled = False
        self.refresh_button.disabled = False
        self.secret_attempts_field.disabled = False
        self.market_refresh_count_field.disabled = False
        if tool_name == "rokudo":
            self.rokudo.finish(success, stopped, reason, error_picture)
        if tool_name == "duel_drop":
            self.duel_target.read_only = False
        self._set_baigui_controls_disabled(False)
        self._set_super_oni_controls_disabled(False)
        if tool_name == "super_oni":
            self._sync_super_oni_controls()
        self._set_global_settings_disabled(False)
        self.running_badge.visible = False
        if tool_name == "rokudo":
            return
        label = TOOL_LABELS.get(tool_name, tool_name)
        if stopped and success:
            self.tool_status.value = "已安全停止"
            self.tool_status.color = COLORS["done"]
            self._append_tool_log_now("SUCCESS", f"{label}已安全停止")
        elif success:
            self.tool_status.value = {
                "duel_drop": "已达目标，已返回斗技大厅",
                "super_oni": "已刷满 50/50，已返回觉醒一层",
            }.get(tool_name, "运行结束")
            self.tool_status.color = COLORS["done"]
            self._append_tool_log_now("SUCCESS", f"{label}运行结束")
        else:
            self.tool_status.value = "执行失败" + (f"：{reason}" if reason else "")
            self.tool_status.color = COLORS["error"]
