"""组合各页面 mixin 的 Flet 主面板。"""

from __future__ import annotations

import queue
import threading
from datetime import datetime
from typing import Any, Optional

import flet as ft

import main as controller

from module.appearance import DEFAULT_ACCENT
from module import updater
from ui_app.components import *
from ui_app.constants import *
from ui_app.pages.daily import DailyPageMixin
from ui_app.pages.layout import LayoutMixin
from ui_app.pages.settings import SettingsPageMixin
from ui_app.pages.theme import ThemePageMixin
from ui_app.pages.tools import ToolsPageMixin
from ui_app.runtime import UiRuntimeMixin
from ui_app.settings_store import *


class AssistantDashboard(
    DailyPageMixin,
    ToolsPageMixin,
    SettingsPageMixin,
    ThemePageMixin,
    UiRuntimeMixin,
    LayoutMixin,
):
    def __init__(self, page: ft.Page) -> None:
        self.page = page
        self.settings = load_ui_settings()
        saved_palette = self.settings.get("monet_palette", {})
        self._monet_palette_path = (
            str(self.settings.get("wallpaper_path", "")) if saved_palette else ""
        )
        if self.settings.get("monet_enabled") and saved_palette:
            COLORS["active"] = str(saved_palette.get("primary", DEFAULT_ACCENT))
            COLORS["active_bg"] = with_alpha(COLORS["active"], "28")
            COLORS["panel"] = str(saved_palette.get("surface", COLORS["panel"]))
            COLORS["panel_alt"] = str(
                saved_palette.get("surface_variant", COLORS["panel_alt"])
            )
            COLORS["border"] = str(saved_palette.get("outline", COLORS["border"]))
        self.stop_event = threading.Event()
        self.tool_stop_event = threading.Event()
        self.screenshot_stop_event: Optional[threading.Event] = None
        self.running = False
        self.tool_running = False
        self.active_section = "daily"
        self.task_mode = controller.DAILY_MODE
        self.single_task_mode = False
        self.single_task_name: Optional[str] = None
        self._run_single_task_name: Optional[str] = None
        self.show_important_only = False
        self._scheduled_run_at: Optional[datetime] = None
        self._scheduled_run_mode = controller.DAILY_MODE
        self.active_settings_section = "global"
        self.active_tool = "story_skip"
        self.current_key: Optional[tuple[str, str]] = None
        self.cards: dict[tuple[str, str], AccountCardView] = {}
        self.ui_queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.tool_log_sequence = 0
        self._reported_ui_errors: set[tuple[str, str, str]] = set()
        self.nav_items: dict[str, ft.Container] = {}
        self.tool_nav_items: dict[str, ft.Container] = {}
        self.settings_nav_items: dict[str, ft.Container] = {}

        self.page.title = "MoYomi"
        self.page.theme_mode = ft.ThemeMode.DARK
        self.page.bgcolor = COLORS["page"]
        self.page.padding = 0
        self.page.theme = ft.Theme(
            font_family="Microsoft YaHei UI",
            color_scheme_seed=COLORS["active"],
        )
        self._configure_window()

        self.summary_text = ft.Text(size=12, color=COLORS["muted"])
        self.running_badge_text = ft.Text(
            "正在运行",
            size=11,
            color=COLORS["active"],
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        self.running_badge = ft.Container(
            visible=False,
            ink=True,
            tooltip="点击查看运行日志",
            on_click=self._on_running_badge_click,
            bgcolor=COLORS["active_bg"],
            border_radius=999,
            padding=ft.Padding.symmetric(horizontal=10, vertical=5),
            content=ft.Row(
                [
                    ft.ProgressRing(width=14, height=14, stroke_width=2, color=COLORS["active"]),
                    self.running_badge_text,
                ],
                tight=True,
                spacing=7,
            ),
        )
        self.start_button = ft.Button(
            content="开始",
            icon=ft.Icons.PLAY_ARROW_ROUNDED,
            bgcolor=COLORS["active"],
            color=COLORS["on_active"],
            on_click=self.toggle_daily_run,
        )
        self.refresh_button = ft.IconButton(
            icon=ft.Icons.REFRESH_ROUNDED,
            icon_color=COLORS["muted"],
            width=40,
            height=40,
            tooltip="重新读取账号状态",
            on_click=self.refresh_status,
        )
        self.schedule_button = ft.IconButton(
            icon=ft.Icons.SCHEDULE_ROUNDED,
            icon_color=COLORS["muted"],
            width=40,
            height=40,
            tooltip="预约日常或周常",
            on_click=self.open_schedule_dialog,
        )
        self.important_summary_text = ft.Text(
            size=11,
            color=COLORS["muted"],
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        self._important_filter_all_text = ft.Text(
            "全部",
            size=12,
            weight=ft.FontWeight.W_600,
            color=COLORS["on_active"],
            no_wrap=True,
        )
        self._important_filter_hits_text = ft.Text(
            "出货 (0)",
            size=12,
            weight=ft.FontWeight.W_500,
            color=COLORS["muted"],
            no_wrap=True,
        )
        self._important_filter_all_tab = ft.Container(
            content=self._important_filter_all_text,
            padding=ft.Padding.symmetric(horizontal=10, vertical=4),
            border_radius=7,
            bgcolor=COLORS["active"],
            ink=True,
            tooltip="显示全部角色",
            on_click=lambda _event: self._set_important_filter(False),
        )
        self._important_filter_hits_tab = ft.Container(
            content=self._important_filter_hits_text,
            padding=ft.Padding.symmetric(horizontal=10, vertical=4),
            border_radius=7,
            bgcolor="transparent",
            ink=True,
            tooltip="只显示发现勾协、蓝票或特惠黑碎的角色",
            on_click=lambda _event: self._set_important_filter(True),
        )
        self.important_filter_button = ft.Container(
            bgcolor=with_alpha(COLORS["panel"], "CC"),
            border=ft.Border.all(1, with_alpha(COLORS["active"], "55")),
            border_radius=9,
            padding=2,
            content=ft.Row(
                [
                    self._important_filter_all_tab,
                    self._important_filter_hits_tab,
                ],
                spacing=2,
                tight=True,
            ),
        )
        self.hide_unavailable_tasks = ft.Switch(
            value=bool(self.settings.get("hide_unavailable_tasks", False)),
            active_color=COLORS["active"],
            width=58,
            height=32,
            on_change=self._on_hide_unavailable_changed,
        )
        self.task_mode_selector = ft.SegmentedButton(
            segments=[
                ft.Segment(value=controller.DAILY_MODE, label="日常"),
                ft.Segment(value=controller.WEEKLY_MODE, label="周常"),
            ],
            selected=[controller.DAILY_MODE],
            show_selected_icon=False,
            on_change=self._on_task_mode_changed,
        )
        self.single_task_selector = ft.Dropdown(
            hint_text="请选择",
            options=[],
            dense=True,
            width=135,
            menu_width=140,
            on_select=self._on_single_task_selected,
        )
        self.single_task_mode_switch = ft.Switch(
            value=False,
            active_color=COLORS["active"],
            width=58,
            height=32,
            on_change=self._on_single_task_mode_changed,
        )

        self.schedule_hour_field, self.schedule_minute_field = (
            ft.TextField(
                label=label,
                hint_text="00",
                keyboard_type=ft.KeyboardType.NUMBER,
                input_filter=ft.NumbersOnlyInputFilter(),
                max_length=2,
                counter="",
                text_align=ft.TextAlign.CENTER,
                text_size=25,
                text_style=ft.TextStyle(weight=ft.FontWeight.W_600),
                content_padding=ft.Padding.symmetric(horizontal=8, vertical=10),
                border_radius=10,
                border_color=COLORS["border"],
                focused_border_color=COLORS["active"],
                filled=True,
                fill_color=COLORS["panel"],
                width=76,
                on_change=self._on_schedule_draft_changed,
            )
            for label in ("小时", "分钟")
        )
        self.schedule_mode_selector = ft.SegmentedButton(
            segments=[
                ft.Segment(value=controller.DAILY_MODE, label="日常"),
                ft.Segment(value=controller.WEEKLY_MODE, label="周常"),
            ],
            selected=[controller.DAILY_MODE],
            show_selected_icon=False,
            on_change=self._on_schedule_draft_changed,
        )
        self.schedule_message = ft.Text(size=13, color=COLORS["text"], expand=True)
        self.cancel_schedule_button = ft.TextButton(
            content="取消预约",
            style=ft.ButtonStyle(color=COLORS["error"]),
            visible=False,
            on_click=self.cancel_schedule,
        )
        self.schedule_dialog = ft.AlertDialog(
            modal=True,
            bgcolor=COLORS["panel"],
            shape=ft.RoundedRectangleBorder(radius=20),
            title=ft.Row(
                [
                    ft.Container(
                        content=ft.Icon(ft.Icons.SCHEDULE_ROUNDED, size=21, color=COLORS["active"]),
                        alignment=ft.Alignment.CENTER,
                        bgcolor=COLORS["active_bg"],
                        border_radius=10,
                        width=38,
                        height=38,
                    ),
                    ft.Text("预约运行", size=19, weight=ft.FontWeight.W_600),
                ],
                spacing=11,
            ),
            content=ft.Column(
                [
                    ft.Container(
                        content=ft.Row(
                            [
                                ft.Row(
                                    [
                                        self.schedule_hour_field,
                                        ft.Text(":", size=23, color=COLORS["muted"]),
                                        self.schedule_minute_field,
                                    ],
                                    spacing=8,
                                ),
                                ft.TextButton(
                                    content="下午 6 点",
                                    height=44,
                                    style=ft.ButtonStyle(color=COLORS["active"]),
                                    on_click=self._fill_schedule_at_six,
                                ),
                            ],
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        ),
                        bgcolor=COLORS["panel_alt"],
                        border_radius=12,
                        padding=ft.Padding.symmetric(horizontal=14, vertical=15),
                    ),
                    ft.Row(
                        [
                            ft.Text("任务类型", size=13, color=COLORS["muted"]),
                            self.schedule_mode_selector,
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    ),
                    ft.Container(
                        content=ft.Row(
                            [
                                ft.Icon(ft.Icons.EVENT_AVAILABLE_OUTLINED, size=18, color=COLORS["active"]),
                                self.schedule_message,
                            ],
                            spacing=9,
                        ),
                        border=ft.Border.all(1, COLORS["border"]),
                        border_radius=10,
                        padding=ft.Padding.symmetric(horizontal=12, vertical=9),
                    ),
                    ft.Text("到点运行一次，请保持 MoYomi 开着。", size=12, color=COLORS["muted"]),
                ],
                spacing=13,
                tight=True,
                width=340,
            ),
            actions=[
                ft.TextButton(content="关闭", on_click=self.close_schedule_dialog),
                self.cancel_schedule_button,
                ft.FilledButton(content="保存预约", on_click=self.save_schedule),
            ],
        )

        self.cards_grid = ft.ResponsiveRow(
            expand=True,
            columns=12,
            spacing=14,
            run_spacing=14,
            scroll=ft.ScrollMode.AUTO,
        )
        self.adb_file_picker = ft.FilePicker()
        self.mumu_directory_picker = ft.FilePicker()
        self.wallpaper_file_picker = ft.FilePicker()
        self.page.services.extend(
            [
                self.adb_file_picker,
                self.mumu_directory_picker,
                self.wallpaper_file_picker,
            ]
        )
        self.adb_path_field = ft.TextField(
            label="ADB 路径",
            value=str(self.settings["adb_path"]),
            hint_text="请选择 adb.exe",
            border_radius=10,
            dense=True,
            expand=True,
        )
        self.adb_path_button = ft.IconButton(
            icon=ft.Icons.FOLDER_OPEN_ROUNDED,
            tooltip="选择 adb.exe",
            on_click=self.pick_adb_path,
        )
        self.touch_method = ft.Dropdown(
            label="触控方式",
            value=self.settings["touch_method"],
            options=[ft.DropdownOption(key="minitouch", text="Minitouch"), ft.DropdownOption(key="adb", text="ADB")],
            data="touch_method",
            on_select=self._autosave_global_field,
        )
        self.mumu_path_field = ft.TextField(
            label="MuMu 路径",
            value=str(self.settings["mumu_path"]),
            hint_text="请选择 MuMu 安装根目录",
            border_radius=10,
            dense=True,
            expand=True,
        )
        self.mumu_path_button = ft.IconButton(
            icon=ft.Icons.FOLDER_OPEN_ROUNDED,
            tooltip="选择 MuMu 安装目录",
            on_click=self.pick_mumu_path,
        )
        self.mumu_instances = discover_running_mumu_instances(
            resolve_mumu_manager_path(self.mumu_path_field.value)
        )
        saved_index = str(self.settings.get("mumu_index") or "")
        saved_address = str(self.settings.get("adb_port") or "")
        selection_key, selection_value = ("index", saved_index) if saved_index else ("adb_port", saved_address)
        selected_index = next(
            (item["index"] for item in self.mumu_instances if item[selection_key] == selection_value),
            None,
        )
        if selected_index is None and len(self.mumu_instances) == 1:
            selected_index = self.mumu_instances[0]["index"]
        self.mumu_instance = ft.Dropdown(
            label="MuMu 模拟器",
            hint_text="请选择正在运行的实例",
            value=selected_index,
            options=self._mumu_dropdown_options(),
            leading_icon=ft.Icons.SMARTPHONE_ROUNDED,
            dense=True,
            border_radius=10,
            expand=True,
            data="mumu_index",
            on_select=self._on_mumu_selected,
        )
        self.mumu_refresh_button = ft.IconButton(
            icon=ft.Icons.SYNC_ROUNDED,
            icon_color=COLORS["muted"],
            tooltip="重新扫描 MuMu 实例",
            on_click=self._on_mumu_refresh,
        )
        self.mumu_status = ft.Text(size=11, color=COLORS["muted"])
        self._update_mumu_status()
        self.same_region_name = ft.TextField(
            label="同区区名",
            value=str(self.settings["same_region_name"]),
            border_radius=10,
            dense=True,
            expand=True,
        )
        self.cross_region_name = ft.TextField(
            label="跨区区名",
            value=str(self.settings["cross_region_name"]),
            border_radius=10,
            dense=True,
            expand=True,
        )
        self.screenshot_interval = ft.TextField(
            label="截图间隔（秒）",
            helper="默认 0.5 · 越小反应越快，占用越高",
            helper_max_lines=1,
            value=str(self.settings["screenshot_interval"]),
            keyboard_type=ft.KeyboardType.NUMBER,
            border_radius=10,
            dense=True,
            expand=True,
        )
        self.battle_detection_interval = ft.TextField(
            label="战斗检测间隔（秒）",
            helper="默认 2 · 战斗中检查是否结束",
            helper_max_lines=1,
            value=str(self.settings["battle_detection_interval"]),
            keyboard_type=ft.KeyboardType.NUMBER,
            border_radius=10,
            dense=True,
            expand=True,
        )
        self.recovery_retry_count = ft.TextField(
            label="任务恢复重试次数",
            helper="默认 1 · 任务失败后尝试恢复的次数",
            helper_max_lines=1,
            value=str(self.settings["recovery_retry_count"]),
            keyboard_type=ft.KeyboardType.NUMBER,
            border_radius=10,
            dense=True,
            expand=True,
        )
        self.recovery_timeout_seconds = ft.TextField(
            label="恢复最长时间（秒）",
            helper="默认 90 · 超时后放弃恢复",
            helper_max_lines=1,
            value=str(self.settings["recovery_timeout_seconds"]),
            keyboard_type=ft.KeyboardType.NUMBER,
            border_radius=10,
            dense=True,
            expand=True,
        )
        self.recovery_unknown_grace_seconds = ft.TextField(
            label="未知界面容忍时间（秒）",
            helper="默认 10 · 认不出界面时的等待时间",
            helper_max_lines=1,
            value=str(self.settings["recovery_unknown_grace_seconds"]),
            keyboard_type=ft.KeyboardType.NUMBER,
            border_radius=10,
            dense=True,
            expand=True,
        )
        self.error_screenshot_keep_count = ft.TextField(
            label="报错截图保留数量",
            helper="默认 20 · 0 表示不保留",
            helper_max_lines=1,
            value=str(self.settings["error_screenshot_keep_count"]),
            keyboard_type=ft.KeyboardType.NUMBER,
            border_radius=10,
            dense=True,
            expand=True,
        )
        self.log_max_lines = ft.TextField(
            label="日志行数",
            helper="默认 300 · 超出后丢弃最早的日志",
            helper_max_lines=1,
            value=str(self.settings["log_max_lines"]),
            keyboard_type=ft.KeyboardType.NUMBER,
            border_radius=10,
            dense=True,
            expand=True,
        )
        for key, field in (
            ("adb_path", self.adb_path_field),
            ("mumu_path", self.mumu_path_field),
            ("same_region_name", self.same_region_name),
            ("cross_region_name", self.cross_region_name),
            *((key, getattr(self, key)) for key in self.GLOBAL_NUMBERS),
        ):
            field.data = key
            field.on_blur = self._autosave_global_field
            field.on_submit = self._autosave_global_field
        self.global_setting_controls = [
            self.touch_method,
            self.adb_path_field,
            self.adb_path_button,
            self.mumu_path_field,
            self.mumu_path_button,
            self.mumu_instance,
            self.mumu_refresh_button,
            self.same_region_name,
            self.cross_region_name,
            self.screenshot_interval,
            self.battle_detection_interval,
            self.recovery_retry_count,
            self.recovery_timeout_seconds,
            self.recovery_unknown_grace_seconds,
            self.error_screenshot_keep_count,
            self.log_max_lines,
        ]
        self.settings_message = ft.Text("修改自动保存", size=11, color=COLORS["muted"])
        self.serverchan_enabled = ft.Switch(
            label="使用 Server酱 推送",
            value=bool(self.settings.get("serverchan_enabled", False)),
            active_color=COLORS["active"],
            on_change=self._on_serverchan_enabled_changed,
        )
        self.serverchan_sendkey = ft.TextField(
            label="Server酱 SendKey / API",
            password=True,
            can_reveal_password=True,
            dense=True,
            border_radius=10,
            expand=True,
            on_blur=self._autosave_serverchan_key,
            on_submit=self._autosave_serverchan_key,
        )
        self.serverchan_clear_key_button = ft.Button(
            content="清除 API",
            icon=ft.Icons.DELETE_OUTLINE_ROUNDED,
            on_click=self.clear_serverchan_key,
        )
        self.serverchan_status = ft.Text(size=11, color=COLORS["muted"])
        self._refresh_serverchan_status()
        self.available_update: Optional[updater.ReleaseInfo] = None
        self._update_cancel_event: Optional[threading.Event] = None
        self._update_downloading = False
        self.update_status = ft.Text(
            f"当前版本 {updater.APP_VERSION_LABEL}",
            size=11,
            color=COLORS["muted"],
            expand=True,
        )
        self.update_progress = ft.ProgressBar(
            value=None,
            height=6,
            border_radius=999,
            color=COLORS["active"],
            bgcolor=COLORS["border"],
            visible=False,
        )
        self.update_progress_percent = ft.Text(
            "",
            size=12,
            weight=ft.FontWeight.W_600,
            color=COLORS["active"],
        )
        self.update_progress_bytes = ft.Text("", size=11, color=COLORS["muted"])
        self.update_progress_speed = ft.Text("", size=11, color=COLORS["muted"])
        self.update_check_button = ft.Button(
            content="检查更新",
            icon=ft.Icons.SYSTEM_UPDATE_ALT_ROUNDED,
            on_click=self.check_for_updates,
        )
        self._redundant_dependencies = updater.RedundantDependencies()
        self.cleanup_deps_status = ft.Text(
            "",
            size=12,
            color=COLORS["muted"],
            expand=True,
        )
        self.cleanup_deps_button = ft.Button(
            content="清理冗余依赖",
            icon=ft.Icons.CLEANING_SERVICES_ROUNDED,
            on_click=self.open_dependency_cleanup_dialog,
        )
        self.cleanup_deps_section = ft.Column(
            [
                ft.Divider(height=10, color=COLORS["border"]),
                ft.Row(
                    [
                        self.cleanup_deps_status,
                        self.cleanup_deps_button,
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    spacing=12,
                ),
            ],
            spacing=8,
            visible=False,
        )
        self.cleanup_dialog_summary = ft.Text("", size=13, color=COLORS["text"])
        self.cleanup_dialog_detail = ft.Text("", size=11, color=COLORS["muted"])
        self.cleanup_dialog_message = ft.Text("", size=12, color=COLORS["muted"])
        self.cleanup_confirm_button = ft.Button(
            content="开始清理并重启",
            icon=ft.Icons.CLEANING_SERVICES_ROUNDED,
            bgcolor=COLORS["active"],
            color=COLORS["on_active"],
            on_click=self.confirm_dependency_cleanup,
        )
        self.cleanup_dialog = ft.AlertDialog(
            modal=True,
            bgcolor=COLORS["panel"],
            shape=ft.RoundedRectangleBorder(radius=20),
            title=ft.Row(
                [
                    ft.Container(
                        content=ft.Icon(
                            ft.Icons.CLEANING_SERVICES_ROUNDED,
                            size=21,
                            color=COLORS["active"],
                        ),
                        alignment=ft.Alignment.CENTER,
                        bgcolor=COLORS["active_bg"],
                        border_radius=10,
                        width=38,
                        height=38,
                    ),
                    ft.Text(
                        "清理旧版冗余依赖",
                        size=19,
                        weight=ft.FontWeight.W_600,
                        color=COLORS["text"],
                    ),
                ],
                spacing=11,
            ),
            content=ft.Column(
                [
                    self.cleanup_dialog_summary,
                    self.cleanup_dialog_detail,
                    ft.Text(
                        "清理只作用于当前项目专属虚拟环境，不会影响系统全局 Python；过程会自动关闭并重启软件。",
                        size=11,
                        color=COLORS["muted"],
                    ),
                    self.cleanup_dialog_message,
                ],
                spacing=10,
                tight=True,
                width=420,
            ),
            actions=[
                ft.TextButton(content="取消", on_click=self.close_dependency_cleanup_dialog),
                self.cleanup_confirm_button,
            ],
        )
        self.update_notice = ft.TextButton(
            content="",
            icon=ft.Icons.SYSTEM_UPDATE_ALT_ROUNDED,
            visible=False,
            on_click=self.show_available_update,
        )
        self.update_dialog_title = ft.Text(
            "发现新版本",
            size=19,
            weight=ft.FontWeight.W_600,
            color=COLORS["text"],
        )
        self.update_dialog_version_badge = ft.Text(
            "",
            size=13,
            weight=ft.FontWeight.W_600,
            color=COLORS["active"],
        )
        self.update_dialog_notes = ft.Text(
            "更新完成后会自动重启，账号记录与配置会保留；详细说明可点击「打开发布页」查看。",
            size=12,
            color=COLORS["muted"],
        )
        self.update_dialog_message = ft.Text(size=12, color=COLORS["muted"])
        self.update_progress_panel = ft.Container(
            visible=False,
            bgcolor=COLORS["panel_alt"],
            border=ft.Border.all(1, COLORS["border"]),
            border_radius=12,
            padding=12,
            content=ft.Column(
                [
                    ft.Row(
                        [
                            ft.Text("下载进度", size=12, color=COLORS["muted"]),
                            self.update_progress_percent,
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    ),
                    self.update_progress,
                    ft.Row(
                        [self.update_progress_bytes, self.update_progress_speed],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    ),
                ],
                spacing=8,
                tight=True,
            ),
        )
        self.update_close_button = ft.TextButton(
            content="稍后",
            on_click=self.close_update_dialog,
        )
        self.update_cancel_button = ft.TextButton(
            content="取消下载",
            style=ft.ButtonStyle(color=COLORS["error"]),
            visible=False,
            on_click=self.cancel_available_update,
        )
        self.update_install_button = ft.FilledButton(
            content="立即更新",
            icon=ft.Icons.DOWNLOAD_ROUNDED,
            on_click=self.install_available_update,
        )
        self.update_dialog = ft.AlertDialog(
            modal=True,
            bgcolor=COLORS["panel"],
            shape=ft.RoundedRectangleBorder(radius=20),
            title=ft.Row(
                [
                    ft.Container(
                        content=ft.Icon(
                            ft.Icons.SYSTEM_UPDATE_ALT_ROUNDED,
                            size=21,
                            color=COLORS["active"],
                        ),
                        alignment=ft.Alignment.CENTER,
                        bgcolor=COLORS["active_bg"],
                        border_radius=10,
                        width=38,
                        height=38,
                    ),
                    self.update_dialog_title,
                ],
                spacing=11,
            ),
            content=ft.Column(
                [
                    ft.Container(
                        bgcolor=COLORS["panel_alt"],
                        border_radius=12,
                        padding=ft.Padding.symmetric(horizontal=14, vertical=12),
                        content=ft.Row(
                            [
                                ft.Text(
                                    f"当前版本 {updater.APP_VERSION_LABEL}",
                                    size=13,
                                    color=COLORS["muted"],
                                ),
                                ft.Icon(
                                    ft.Icons.ARROW_FORWARD_ROUNDED,
                                    size=16,
                                    color=COLORS["muted"],
                                ),
                                ft.Container(
                                    bgcolor=COLORS["active_bg"],
                                    border_radius=999,
                                    padding=ft.Padding.symmetric(horizontal=10, vertical=3),
                                    content=self.update_dialog_version_badge,
                                ),
                            ],
                            alignment=ft.MainAxisAlignment.CENTER,
                            spacing=10,
                        ),
                    ),
                    self.update_dialog_notes,
                    self.update_progress_panel,
                    self.update_dialog_message,
                ],
                spacing=12,
                tight=True,
                width=420,
            ),
            actions=[
                self.update_close_button,
                self.update_cancel_button,
                ft.TextButton(content="打开发布页", on_click=self.open_release_page),
                self.update_install_button,
            ],
        )
        self.wallpaper_path_field = ft.TextField(
            label="壁纸图片",
            value=str(self.settings.get("wallpaper_path", "")),
            hint_text="选择 PNG、JPG、JPEG、WebP 或 BMP 图片",
            read_only=True,
            border_radius=10,
            dense=True,
            expand=True,
        )
        self.wallpaper_path_button = ft.IconButton(
            icon=ft.Icons.FOLDER_OPEN_ROUNDED,
            tooltip="选择壁纸图片",
            on_click=self.pick_wallpaper_path,
        )
        self.wallpaper_opacity = ft.Slider(
            min=0,
            max=100,
            divisions=100,
            value=float(self.settings.get("wallpaper_opacity", 0.46)) * 100,
            label="{value}%",
            active_color=COLORS["active"],
            on_change=self.preview_wallpaper_settings,
            on_change_end=self._autosave_wallpaper_settings,
        )
        self.wallpaper_blur = ft.Slider(
            min=0,
            max=30,
            divisions=30,
            value=float(self.settings.get("wallpaper_blur", 4.0)),
            label="{value}px",
            active_color=COLORS["active"],
            on_change=self.preview_wallpaper_settings,
            on_change_end=self._autosave_wallpaper_settings,
        )
        self.wallpaper_fit = ft.Dropdown(
            label="背景填充模式",
            value=str(self.settings.get("wallpaper_fit", "cover")),
            options=[
                ft.DropdownOption(key="none", text="无拉伸"),
                ft.DropdownOption(key="fill", text="拉伸填充"),
                ft.DropdownOption(key="contain", text="等比适应"),
                ft.DropdownOption(key="cover", text="等比适应（裁剪）"),
            ],
            dense=True,
            border_radius=10,
            on_select=self._autosave_wallpaper_settings,
        )
        self.monet_enabled = ft.Switch(
            label="莫奈取色",
            value=bool(self.settings.get("monet_enabled", True)),
            active_color=COLORS["active"],
            on_change=self._autosave_wallpaper_settings,
        )
        self.wallpaper_message = ft.Text("修改自动保存", size=11, color=COLORS["muted"])
        self.monet_palette_row = ft.Row(spacing=8)
        self._refresh_monet_palette_preview()
        self.global_setting_controls.extend(
            [
                self.wallpaper_path_field,
                self.wallpaper_path_button,
                self.wallpaper_opacity,
                self.wallpaper_blur,
                self.wallpaper_fit,
                self.monet_enabled,
                self.serverchan_enabled,
                self.serverchan_sendkey,
                self.serverchan_clear_key_button,
                self.update_check_button,
            ]
        )
        self.task_settings_state: Optional[dict[str, Any]] = None
        self.task_settings_role = ft.Dropdown(
            label="账号 / 系统角色",
            hint_text="请选择需要配置的角色",
            options=[],
            dense=True,
            border_radius=10,
            expand=True,
            on_select=self._on_task_settings_role_selected,
        )
        self.task_settings_checks = {
            task_name: ft.Checkbox(
                label=controller.TASK_LABELS[task_name],
                value=True,
                on_change=self._autosave_task_settings,
            )
            for task_name in UI_TASK_ORDER
        }
        self.cross_region_enabled = ft.Switch(
            label="启用跨区账号",
            value=False,
            active_color=COLORS["active"],
            on_change=self._autosave_task_settings,
        )
        self.cross_region_weekly_enabled = ft.Switch(
            label="启用跨区周常",
            value=False,
            disabled=True,
            active_color=COLORS["active"],
            on_change=self._autosave_task_settings,
        )
        self.cross_region_task_checks = {
            task: ft.Checkbox(label=controller.TASK_LABELS[task], value=True, on_change=self._autosave_task_settings)
            for task in UI_TASK_ORDER
        }
        self.cross_region_heart_role = ft.Dropdown(
            label="跨区同心队身份", value="none", dense=True,
            on_select=self._autosave_task_settings,
            options=[ft.DropdownOption(key="none", text="未配置"),
                     ft.DropdownOption(key="leader", text="队长"), ft.DropdownOption(key="member", text="成员")],
        )
        self.cross_region_tasks_control = ft.Column(
            [ft.Text("跨区任务", size=13, weight=ft.FontWeight.BOLD),
             ft.ResponsiveRow(
                 [ft.Container(checkbox, col={"sm": 6, "md": 6})
                  for checkbox in self.cross_region_task_checks.values()],
                 columns=12, spacing=4, run_spacing=2,
             ),
             self.cross_region_heart_role], visible=False, spacing=4,
        )
        self.heart_team_role_setting = ft.Dropdown(
            label="同心队身份",
            hint_text="请选择当前角色在同心队中的身份",
            value="none",
            options=[
                ft.DropdownOption(key="none", text="未配置"),
                ft.DropdownOption(key="leader", text="队长"),
                ft.DropdownOption(key="member", text="成员"),
            ],
            dense=True,
            border_radius=10,
            on_select=self._autosave_task_settings,
        )
        self.task_settings_message = ft.Text(size=11, color=COLORS["muted"])
        self.log_view = build_log_view()
        self.tool_log_view = build_log_view()
        self.tool_status = ft.Text(
            "等待启动",
            size=12,
            color=COLORS["muted"],
            expand=True,
        )
        self.tool_description = ft.Text(
            TOOL_DESCRIPTIONS[self.active_tool],
            size=12,
            color=COLORS["muted"],
        )
        self.secret_attempts_field = ft.TextField(
            label="协战次数",
            value=str(self.settings.get("secret_battle_attempts", 0)),
            hint_text="每次点击挑战消耗 1 次",
            keyboard_type=ft.KeyboardType.NUMBER,
            border_radius=10,
            dense=True,
        )
        self.secret_attempts_control = ft.Column(
            [
                self.secret_attempts_field,
                ft.Text(
                    "获得黑蛋或手动停止后保留剩余次数，可继续修改后再次使用。",
                    size=11,
                    color=COLORS["muted"],
                ),
            ],
            spacing=5,
            visible=False,
        )
        self.market_refresh_count_field = ft.TextField(
            label="最大刷新次数",
            value=str(self.settings.get("market_sniper_refresh_count", 0)),
            hint_text="发现商品后会提前停止",
            keyboard_type=ft.KeyboardType.NUMBER,
            border_radius=10,
            dense=True,
        )
        self.market_refresh_count_control = ft.Column(
            [
                self.market_refresh_count_field,
                ft.Text(
                    "先检查一次当前列表；仍无商品时最多刷新指定次数。",
                    size=11,
                    color=COLORS["muted"],
                ),
            ],
            spacing=5,
            visible=False,
        )
        self.tool_start_button = ft.Button(
            content="开始",
            icon=ft.Icons.PLAY_ARROW_ROUNDED,
            bgcolor=COLORS["active"],
            color=COLORS["on_active"],
            on_click=self.toggle_selected_tool,
        )

        self._reload_task_settings_roles(update=False)
        self.page.add(self._build_layout())
        self.load_update_result()
        self.refresh_cards()
        self._refresh_schedule_summary()
        self.page.run_task(self._ui_update_pump)
        self.page.run_task(self._schedule_pump)
        self.page.run_task(self._startup_update_check)
        self.page.run_task(self._startup_dependency_scan)
        self.page.run_task(self._startup_ocr_warmup)
