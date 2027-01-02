"""全局、任务、通知与模拟器设置页面。"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import queue
import re
import shutil
import sys
import threading
import traceback
import webbrowser
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any, Callable, Optional

import flet as ft

import main as controller
from controller.heart_teams import HeartTeams
from ui_app.heart_teams import HeartTeamEditor
from module.appearance import DEFAULT_ACCENT, extract_monet_palette
from module.notifications import clear_project_sendkey, get_serverchan_sendkey, set_project_sendkey
from module import updater
from ui_app.constants import *
from ui_app.settings_store import *
from ui_app.components import *


_UI_SETTINGS_LOCK = threading.Lock()


def _format_bytes(size: int) -> str:
    value = float(max(0, size))
    if value < 1024:
        return f"{int(value)} B"
    if value < 1024 * 1024:
        return f"{value / 1024:.1f} KB"
    return f"{value / (1024 * 1024):.2f} MB"


def _format_speed(bps: float) -> str:
    if bps <= 0:
        return ""
    if bps < 1024:
        return f"{int(bps)} B/s"
    if bps < 1024 * 1024:
        return f"{bps / 1024:.0f} KB/s"
    return f"{bps / (1024 * 1024):.2f} MB/s"


class SettingsPageMixin:
    GLOBAL_NUMBERS = {
        "screenshot_interval": (float, 0.1, 10),
        "battle_detection_interval": (float, 0.1, 10),
        "log_max_lines": (int, 50, 2000),
        "recovery_retry_count": (int, 0, 5),
        "recovery_timeout_seconds": (float, 10, 600),
        "recovery_unknown_grace_seconds": (float, 1, 60),
        "error_screenshot_keep_count": (int, 0, 500),
    }

    def _build_settings_page(self) -> ft.Control:
        self.heart_editor = HeartTeamEditor(self)
        self.settings_sections = {
            "global": self._build_global_settings_panel(),
            "tasks": self._build_task_settings_panel(),
            "heart": self.heart_editor.panel,
            "wallpaper": self._build_wallpaper_settings_panel(),
            "update": self._build_update_settings_panel(),
        }
        # 常驻挂载各设置子页并通过 visible 切换，避免切回时触发 Flet 0.86.1 双重补丁。
        self.settings_section_hosts = {
            key: ft.Container(
                content=section_control,
                expand=(key == "heart"),
                visible=(key == self.active_settings_section),
            )
            for key, section_control in self.settings_sections.items()
        }
        self.settings_content_host = ft.Container(
            content=ft.Column(
                list(self.settings_section_hosts.values()),
                spacing=0,
            ),
            expand=True,
        )
        self.settings_viewport = ft.Column(
            [self.settings_content_host], expand=True,
            scroll=None if self.active_settings_section == "heart" else ft.ScrollMode.AUTO,
        )
        return ft.Row(
            [
                self._build_settings_navigation(),
                ft.VerticalDivider(width=1, color=COLORS["border"]),
                self.settings_viewport,
            ],
            spacing=14,
            expand=True,
            vertical_alignment=ft.CrossAxisAlignment.START,
        )


    def _build_settings_navigation(self) -> ft.Container:
        entries = (
            ("global", "全局设置", ft.Icons.SETTINGS_ROUNDED),
            ("tasks", "任务设置", ft.Icons.TUNE_ROUNDED),
            ("heart", "同心队", ft.Icons.GROUPS_ROUNDED),
            ("wallpaper", "壁纸设置", ft.Icons.WALLPAPER_ROUNDED),
            ("update", "更新设置", ft.Icons.SYSTEM_UPDATE_ALT_ROUNDED),
        )
        controls: list[ft.Control] = []
        for key, label, icon in entries:
            item = ft.Container(
                data=key,
                height=48,
                border_radius=10,
                padding=ft.Padding.symmetric(horizontal=12),
                content=ft.Row(
                    [
                        ft.Icon(icon, size=19),
                        ft.Text(label, size=14, weight=ft.FontWeight.W_600),
                    ],
                    spacing=10,
                ),
                on_click=self._on_settings_navigation_click,
            )
            self.settings_nav_items[key] = item
            controls.append(item)
        self._apply_settings_navigation_style()
        return ft.Container(
            width=210,
            padding=10,
            bgcolor=with_alpha(COLORS["panel"], "C9"),
            border=ft.Border.all(1, COLORS["border"]),
            border_radius=14,
            content=ft.Column(controls, spacing=4),
        )


    def _apply_settings_navigation_style(self) -> None:
        for key, item in self.settings_nav_items.items():
            selected = key == self.active_settings_section
            item.bgcolor = COLORS["active_bg"] if selected else "transparent"
            item.border = ft.Border.all(
                1, COLORS["active"] if selected else "transparent"
            )
            for control in item.content.controls:
                control.color = COLORS["active"] if selected else COLORS["text"]


    def _on_settings_navigation_click(self, event: Any) -> None:
        section = str(event.control.data)
        if section not in self.settings_sections:
            return
        self.active_settings_section = section
        self.settings_viewport.scroll = None if section == "heart" else ft.ScrollMode.AUTO
        if section == "heart":
            self.heart_editor.reload()
        hosts = getattr(self, "settings_section_hosts", None)
        if hosts is not None:
            for key, host in hosts.items():
                host.visible = key == section
        else:
            self.settings_content_host.content = self.settings_sections[section]
        self._apply_settings_navigation_style()
        self._safe_update()


    def _build_global_settings_panel(self) -> ft.Control:
        settings_content = ft.Column(
            [
                ft.Text("运行路径", size=12, weight=ft.FontWeight.BOLD),
                ft.Row(
                    [self.adb_path_field, self.adb_path_button],
                    spacing=4,
                ),
                ft.Row(
                    [self.mumu_path_field, self.mumu_path_button],
                    spacing=4,
                ),
                ft.Row(
                    [self.mumu_instance, self.mumu_refresh_button],
                    spacing=4,
                ),
                self.mumu_status,
                self.touch_method,
                ft.Text("minitouch>>ADB", size=12, color=COLORS["muted"]),
                ft.Divider(height=10, color=COLORS["border"]),
                ft.Text("区服设置", size=12, weight=ft.FontWeight.BOLD),
                ft.Row(
                    [self.same_region_name, self.cross_region_name],
                    spacing=8,
                ),
                ft.Text(
                    "填写游戏中显示的完整区名，重启程序后用于登录识别。",
                    size=12,
                    color=COLORS["muted"],
                ),
                ft.Divider(height=10, color=COLORS["border"]),
                ft.Text("检测参数", size=12, weight=ft.FontWeight.BOLD),
                ft.Row(
                    [
                        self.screenshot_interval,
                        self.battle_detection_interval,
                        self.log_max_lines,
                    ],
                    spacing=8,
                ),
                ft.Divider(height=10, color=COLORS["border"]),
                ft.Text("超时恢复", size=12, weight=ft.FontWeight.BOLD),
                ft.Row(
                    [
                        self.recovery_retry_count,
                        self.error_screenshot_keep_count,
                    ],
                    spacing=8,
                ),
                ft.Row(
                    [
                        self.recovery_timeout_seconds,
                        self.recovery_unknown_grace_seconds,
                    ],
                    spacing=8,
                ),
                ft.Text(
                    "截图保留数量填 0 表示不保留；任务恢复重试次数填 0 表示失败后不恢复。",
                    size=11,
                    color=COLORS["muted"],
                ),
                ft.Divider(height=10, color=COLORS["border"]),
                ft.Text("推送设置", size=12, weight=ft.FontWeight.BOLD),
                self.serverchan_enabled,
                ft.Row(
                    [
                        self.serverchan_sendkey,
                        self.serverchan_clear_key_button,
                    ],
                    spacing=8,
                ),
                self.serverchan_status,
                ft.Text(
                    "当前时段悬赏与开放的奸商检测全部结束后推送；相同内容不重复推送，结果变化时补发更新。",
                    size=11,
                    color=COLORS["muted"],
                ),
                self.settings_message,
            ],
            spacing=8,
        )
        return self._panel(
            "全局设置",
            ft.Icons.SETTINGS_ROUNDED,
            settings_content,
        )


    def _build_update_settings_panel(self) -> ft.Control:
        content = ft.Column(
            [
                ft.Text(
                    "应用会在启动后自动检查 GitHub Releases，也可以在这里手动检查。",
                    size=12,
                    color=COLORS["muted"],
                ),
                ft.Divider(height=10, color=COLORS["border"]),
                ft.Row(
                    [
                        self.update_status,
                        self.update_check_button,
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                ),
                self.cleanup_deps_section,
            ],
            spacing=8,
        )
        return self._panel(
            "关于与更新",
            ft.Icons.SYSTEM_UPDATE_ALT_ROUNDED,
            content,
        )


    def load_update_result(self) -> None:
        result = updater.consume_update_result()
        if result is None:
            self._has_update_error_banner = False
            return
        message = (result.get("message") or "").strip()
        version_prefix = f"当前版本 {updater.APP_VERSION_LABEL}"
        if not message:
            self.update_status.value = version_prefix
        elif updater.APP_VERSION_LABEL in message:
            self.update_status.value = message
        else:
            self.update_status.value = f"{version_prefix} · {message}"
        is_success = result.get("status") == "success"
        self._has_update_error_banner = not is_success
        self.update_status.color = COLORS["done"] if is_success else COLORS["error"]


    async def _startup_update_check(self) -> None:
        await self._check_for_updates(silent=True)


    async def _startup_dependency_scan(self) -> None:
        """启动后在后台检测项目私有环境中的旧版冗余依赖，避免阻塞首帧。"""
        redundant = await asyncio.to_thread(updater.find_redundant_dependencies)
        self._apply_redundant_dependencies(redundant)
        self._safe_update()


    def _apply_redundant_dependencies(
        self,
        redundant: updater.RedundantDependencies,
    ) -> None:
        self._redundant_dependencies = redundant
        section = getattr(self, "cleanup_deps_section", None)
        status = getattr(self, "cleanup_deps_status", None)
        if section is None or status is None:
            return
        if not redundant.has_items:
            section.visible = False
            return
        parts = []
        if redundant.packages:
            parts.append(f"{len(redundant.packages)} 个旧版冗余依赖")
        if redundant.model_dirs:
            parts.append(f"{len(redundant.model_dirs)} 个旧模型目录")
        size_text = (
            f"（约 {updater.format_size_mb(redundant.estimated_bytes)}）"
            if redundant.estimated_bytes > 0
            else ""
        )
        status.value = f"检测到{'和'.join(parts)}{size_text}，清理后可释放空间。"
        section.visible = True


    def open_dependency_cleanup_dialog(self, _event: Any = None) -> None:
        redundant = getattr(self, "_redundant_dependencies", updater.RedundantDependencies())
        if not redundant.has_items:
            return
        parts = []
        if redundant.packages:
            parts.append(f"{len(redundant.packages)} 个不再使用的旧版依赖包")
        if redundant.model_dirs:
            parts.append(f"{len(redundant.model_dirs)} 个旧版 PaddleOCR 模型目录")
        size_text = (
            f"，预计释放约 {updater.format_size_mb(redundant.estimated_bytes)}"
            if redundant.estimated_bytes > 0
            else ""
        )
        self.cleanup_dialog_summary.value = f"将清理{'、'.join(parts)}{size_text}。"
        preview_items = list(redundant.packages[:8])
        if len(redundant.packages) > 8:
            preview_items.append(f"等共 {len(redundant.packages)} 项")
        if redundant.model_dirs:
            preview_items.extend(redundant.model_dirs)
        self.cleanup_dialog_detail.value = "包含：" + "、".join(preview_items)
        self.cleanup_dialog_message.value = ""
        self.cleanup_dialog_message.color = COLORS["muted"]
        self.cleanup_confirm_button.disabled = bool(self.running or self.tool_running)
        self._show_dialog_safe(self.cleanup_dialog)


    def close_dependency_cleanup_dialog(self, _event: Any = None) -> None:
        self.cleanup_dialog.open = False
        self._safe_update()


    async def confirm_dependency_cleanup(self, _event: Any = None) -> None:
        if self.running or self.tool_running:
            self.cleanup_dialog_message.value = "请先停止正在运行的任务或小工具"
            self.cleanup_dialog_message.color = COLORS["warning"]
            self._safe_update()
            return
        self.cleanup_confirm_button.disabled = True
        self.cleanup_dialog_message.value = "正在启动清理程序并准备重启…"
        self.cleanup_dialog_message.color = COLORS["text"]
        self._safe_update()
        try:
            updater.launch_dependency_cleanup()
        except Exception as exc:
            self.cleanup_confirm_button.disabled = False
            self.cleanup_dialog_message.value = f"无法启动清理：{exc}"
            self.cleanup_dialog_message.color = COLORS["error"]
            self._safe_update()
            return
        try:
            self.page.window.prevent_close = False
            await asyncio.wait_for(self.page.window.destroy(), timeout=2.0)
        except Exception:
            pass
        finally:
            os._exit(0)


    async def check_for_updates(self, _event: Any = None) -> None:
        await self._check_for_updates(silent=False)


    async def _check_for_updates(self, *, silent: bool) -> None:
        if silent and updater.is_git_checkout():
            return
        if self.update_check_button.disabled:
            return
        self.update_check_button.disabled = True
        if not silent:
            self._has_update_error_banner = False
            self.update_status.value = "正在检查更新…"
            self.update_status.color = COLORS["muted"]
            self._safe_update()
        try:
            release = await asyncio.to_thread(updater.check_for_update)
        except updater.UpdateError as exc:
            if not silent:
                self.update_status.value = str(exc)
                self.update_status.color = COLORS["error"]
        else:
            if release is None:
                self.available_update = None
                self.update_notice.visible = False
                if not silent:
                    self.update_status.value = (
                        f"当前已是最新版本 {updater.APP_VERSION_LABEL}"
                    )
                    self.update_status.color = COLORS["done"]
            else:
                self.available_update = release
                # 启动静默检查不覆盖上次更新/清理失败的红字报错，避免失败回滚后看不到原因。
                if not (silent and getattr(self, "_has_update_error_banner", False)):
                    self.update_status.value = f"发现新版本 {release.version}"
                    self.update_status.color = COLORS["active"]
                self.update_notice.content = f"检测到新版本 v{release.version} · 点击查看"
                self.update_notice.visible = True
                self._reset_update_dialog_state(release)
                if not silent:
                    self.show_available_update()
        finally:
            self.update_check_button.disabled = bool(self.running or self.tool_running)
            self._safe_update()


    def _reset_update_dialog_state(self, release: updater.ReleaseInfo) -> None:
        """将更新弹窗重置为待下载状态，兼容精简测试桩对象。"""
        self.update_dialog_title.value = "发现新版本"
        badge = getattr(self, "update_dialog_version_badge", None)
        if badge is not None:
            badge.value = f"v{release.version}"
        self.update_dialog_notes.value = (
            "更新完成后会自动重启，账号记录与配置会保留；详细说明可点击「打开发布页」查看。"
        )
        self.update_dialog_message.value = ""
        self.update_dialog_message.color = COLORS["muted"]
        self.update_progress.visible = False
        if hasattr(self.update_progress, "value"):
            self.update_progress.value = None
        panel = getattr(self, "update_progress_panel", None)
        if panel is not None:
            panel.visible = False
        for attr in ("update_progress_percent", "update_progress_bytes", "update_progress_speed"):
            control = getattr(self, attr, None)
            if control is not None:
                control.value = ""
        close_button = getattr(self, "update_close_button", None)
        if close_button is not None:
            close_button.visible = True
            close_button.disabled = False
        cancel_button = getattr(self, "update_cancel_button", None)
        if cancel_button is not None:
            cancel_button.visible = False
            cancel_button.disabled = False
        self.update_install_button.disabled = False


    def _apply_update_progress(self, progress: updater.DownloadProgress) -> None:
        """在 UI 事件循环中刷新下载阶段、进度条、大小与网速。"""
        stage_labels = {
            "downloading_ota": "正在下载增量更新包…",
            "downloading_full": "正在下载完整更新包…",
            "downloading_full_fallback": "增量包不可用，正在下载完整更新包…",
            "validating": "正在校验更新包…",
            "launching": "正在准备重启安装…",
        }
        panel = getattr(self, "update_progress_panel", None)
        if panel is not None:
            panel.visible = True
        self.update_progress.visible = True
        self.update_dialog_message.value = stage_labels.get(progress.stage, "正在准备更新…")
        self.update_dialog_message.color = COLORS["text"]

        percent_control = getattr(self, "update_progress_percent", None)
        bytes_control = getattr(self, "update_progress_bytes", None)
        speed_control = getattr(self, "update_progress_speed", None)
        cancel_button = getattr(self, "update_cancel_button", None)

        if progress.stage in {"validating", "launching"}:
            self.update_progress.value = 1.0 if progress.stage == "launching" else None
            if percent_control is not None:
                percent_control.value = "100%"
            if bytes_control is not None and progress.total:
                bytes_control.value = f"{_format_bytes(progress.total)} / {_format_bytes(progress.total)}"
            if speed_control is not None:
                speed_control.value = ""
            if cancel_button is not None:
                cancel_button.disabled = True
            return

        if progress.total and progress.total > 0:
            ratio = min(1.0, max(0.0, progress.downloaded / progress.total))
            self.update_progress.value = ratio
            if percent_control is not None:
                percent_control.value = f"{int(ratio * 100)}%"
            if bytes_control is not None:
                bytes_control.value = (
                    f"{_format_bytes(progress.downloaded)} / {_format_bytes(progress.total)}"
                )
        else:
            self.update_progress.value = None
            if percent_control is not None:
                percent_control.value = ""
            if bytes_control is not None:
                bytes_control.value = f"已下载 {_format_bytes(progress.downloaded)}"
        if speed_control is not None:
            speed_control.value = _format_speed(progress.speed_bps)


    def _restore_update_buttons(self) -> None:
        self._update_downloading = False
        self._update_cancel_event = None
        panel = getattr(self, "update_progress_panel", None)
        if panel is not None:
            panel.visible = False
        self.update_progress.visible = False
        if hasattr(self.update_progress, "value"):
            self.update_progress.value = None
        close_button = getattr(self, "update_close_button", None)
        if close_button is not None:
            close_button.visible = True
            close_button.disabled = False
        cancel_button = getattr(self, "update_cancel_button", None)
        if cancel_button is not None:
            cancel_button.visible = False
            cancel_button.disabled = False
        self.update_install_button.disabled = False


    def cancel_available_update(self, _event: Any = None) -> None:
        cancel_event = getattr(self, "_update_cancel_event", None)
        if cancel_event is not None:
            cancel_event.set()
        cancel_button = getattr(self, "update_cancel_button", None)
        if cancel_button is not None:
            cancel_button.disabled = True
        self.update_dialog_message.value = "正在取消下载…"
        self.update_dialog_message.color = COLORS["muted"]
        self._safe_update()


    def close_update_dialog(self, _event: Any = None) -> None:
        if getattr(self, "_update_downloading", False):
            return
        self.page.pop_dialog()


    def show_available_update(self, _event: Any = None) -> None:
        if self.available_update is not None:
            self._show_dialog_safe(self.update_dialog)


    async def open_release_page(self, _event: Any = None) -> None:
        if self.available_update is not None:
            await asyncio.to_thread(webbrowser.open, self.available_update.page_url)


    async def install_available_update(self, _event: Any = None) -> None:
        release = self.available_update
        if release is None or getattr(self, "_update_downloading", False):
            return
        if self.running or self.tool_running:
            self.update_dialog_message.value = "请先停止正在运行的任务或小工具"
            self.update_dialog_message.color = COLORS["warning"]
            self._safe_update()
            return
        if updater.is_git_checkout():
            self.update_dialog_message.value = (
                "当前为 Git 开发目录，已阻止自动更新以免覆盖本地源码；请使用 git pull 更新。"
            )
            self.update_dialog_message.color = COLORS["warning"]
            self._safe_update()
            return

        cancel_event = threading.Event()
        self._update_cancel_event = cancel_event
        self._update_downloading = True
        self.update_install_button.disabled = True
        close_button = getattr(self, "update_close_button", None)
        if close_button is not None:
            close_button.visible = False
        cancel_button = getattr(self, "update_cancel_button", None)
        if cancel_button is not None:
            cancel_button.visible = True
            cancel_button.disabled = False
        panel = getattr(self, "update_progress_panel", None)
        if panel is not None:
            panel.visible = True
        self.update_progress.visible = True
        if hasattr(self.update_progress, "value"):
            self.update_progress.value = None
        for attr in ("update_progress_percent", "update_progress_bytes", "update_progress_speed"):
            control = getattr(self, attr, None)
            if control is not None:
                control.value = ""
        self.update_dialog_message.value = "正在连接 GitHub…"
        self.update_dialog_message.color = COLORS["text"]
        self._safe_update()

        def on_progress(progress: updater.DownloadProgress) -> None:
            ui_queue = getattr(self, "ui_queue", None)
            if ui_queue is not None:
                ui_queue.put(("update_progress", progress))

        prepared: Optional[updater.PreparedUpdate] = None
        try:
            prepared = await asyncio.to_thread(
                updater.download_release,
                release,
                progress_callback=on_progress,
                cancel_event=cancel_event,
            )
            if self.running or self.tool_running:
                raise updater.UpdateError("任务已经启动，本次更新已取消")
            updater.launch_installer(prepared, release)
        except updater.UpdateCancelledError:
            self._restore_update_buttons()
            self.update_dialog_message.value = "已取消本次更新"
            self.update_dialog_message.color = COLORS["muted"]
            self._safe_update()
            return
        except Exception as exc:
            if prepared is not None:
                shutil.rmtree(prepared.temporary_dir, ignore_errors=True)
            self._restore_update_buttons()
            self.update_dialog_message.value = f"更新准备失败：{exc}"
            self.update_dialog_message.color = COLORS["error"]
            self._safe_update()
            return

        # 必须先解除 prevent_close 并直接 destroy，否则 close() 只会异步触发事件，os._exit 会让旧窗口僵死。
        try:
            self.page.window.prevent_close = False
            await asyncio.wait_for(self.page.window.destroy(), timeout=2.0)
        except Exception:
            pass
        finally:
            os._exit(0)


    def _build_task_settings_panel(self) -> ft.Control:
        task_checks = ft.ResponsiveRow(
            [
                ft.Container(
                    checkbox,
                    col={"sm": 6, "md": 6},
                )
                for checkbox in self.task_settings_checks.values()
            ],
            columns=12,
            spacing=4,
            run_spacing=2,
        )
        task_settings_content = ft.Column(
            [
                self.task_settings_role,
                ft.Text(
                    "每个账号的 IOS / Android 独立保存；关闭后不会进入执行队列。",
                    size=11,
                    color=COLORS["muted"],
                ),
                ft.Text("同区任务", size=13, weight=ft.FontWeight.BOLD),
                task_checks,
                self.heart_team_role_setting,
                ft.Text(
                    "已编队角色请在「同心队」中调整身份和开关。队长负责战斗，成员在全部角色任务结束后统一预存。",
                    size=11,
                    color=COLORS["muted"],
                ),
                ft.Divider(height=10, color=COLORS["border"]),
                ft.Row([self.cross_region_enabled, self.cross_region_weekly_enabled]),
                ft.Text(
                    "启用跨区账号后，可选择跨区日常任务，也可开启跨区周常。",
                    size=11,
                    color=COLORS["muted"],
                ),
                self.cross_region_tasks_control,
                ft.Row(
                    [
                        ft.Button(
                            content="全选",
                            icon=ft.Icons.SELECT_ALL_ROUNDED,
                            on_click=partial(self._set_all_task_settings, True),
                        ),
                        ft.Button(
                            content="清空",
                            icon=ft.Icons.DESELECT_ROUNDED,
                            on_click=partial(self._set_all_task_settings, False),
                        ),
                    ],
                    spacing=8,
                ),
                self.task_settings_message,
            ],
            spacing=8,
            disabled=self.running,
        )
        self.task_settings_form = task_settings_content
        return self._panel(
            "任务设置",
            ft.Icons.TUNE_ROUNDED,
            task_settings_content,
            actions=ft.IconButton(
                icon=ft.Icons.REFRESH_ROUNDED,
                icon_color=COLORS["muted"],
                tooltip="重新读取账号与任务设置",
                on_click=self.refresh_task_settings,
            ),
        )


    @staticmethod
    def _task_role_key(account: str, system: str) -> str:
        return json.dumps([account, system], ensure_ascii=False)


    @staticmethod
    def _parse_task_role_key(value: Any) -> Optional[tuple[str, str]]:
        try:
            parsed = json.loads(str(value))
        except (TypeError, ValueError, json.JSONDecodeError):
            return None
        if (
            not isinstance(parsed, list)
            or len(parsed) != 2
            or not all(isinstance(item, str) for item in parsed)
        ):
            return None
        return parsed[0], parsed[1]


    def _reload_task_settings_roles(self, update: bool = True) -> bool:
        current_value = self.task_settings_role.value
        try:
            state, migrated = controller.load_state(controller.STATUS_PATH)
            if migrated:
                controller.save_state(state, controller.STATUS_PATH)
        except Exception as exc:
            self.task_settings_state = None
            self.task_settings_role.options = []
            self.task_settings_role.value = None
            missing = isinstance(exc, FileNotFoundError)
            self.task_settings_message.value = "请先在一键长草中添加账号。" if missing else f"读取账号状态失败：{exc}"
            self.task_settings_message.color = COLORS["muted" if missing else "error"]
            for checkbox in self.task_settings_checks.values():
                checkbox.disabled = True
            self.cross_region_enabled.disabled = True
            self.cross_region_enabled.value = False
            self.cross_region_weekly_enabled.disabled = True
            self.cross_region_weekly_enabled.value = False
            self.cross_region_tasks_control.visible = False
            self.heart_team_role_setting.disabled = True
            self.heart_team_role_setting.value = "none"
            if update:
                self._safe_update()
            return False

        options: list[ft.DropdownOption] = []
        keys: list[str] = []
        for account, account_state in state["accounts"].items():
            for system in account_state["systems"]:
                key = self._task_role_key(account, system)
                keys.append(key)
                options.append(
                    ft.DropdownOption(
                        key=key,
                        text=f"{account} · {system}",
                    )
                )

        selected = current_value if current_value in keys else (keys[0] if keys else None)
        self.task_settings_state = state
        self.task_settings_role.options = options
        self.task_settings_role.value = selected
        self.task_settings_message.value = ""
        self._apply_task_settings_selection()
        if update:
            self._safe_update()
        return True


    def _apply_task_settings_selection(self) -> None:
        role = self._parse_task_role_key(self.task_settings_role.value)
        system_state = None
        if role is not None and self.task_settings_state is not None:
            account, system = role
            account_state = self.task_settings_state.get("accounts", {}).get(
                account,
                {},
            )
            system_state = account_state.get("systems", {}).get(system)
        for task_name, checkbox in self.task_settings_checks.items():
            checkbox.disabled = system_state is None
            checkbox.value = (
                controller.task_is_enabled(system_state, task_name)
                if isinstance(system_state, dict)
                else False
            )
        self.cross_region_enabled.disabled = system_state is None
        self.cross_region_enabled.value = bool(
            isinstance(system_state, dict)
            and controller.cross_region_is_enabled(system_state)
        )
        self.cross_region_weekly_enabled.disabled = not self.cross_region_enabled.value
        self.cross_region_weekly_enabled.value = bool(
            system_state is not None and system_state.get("cross_region_weekly_enabled") is True
        )
        self.cross_region_tasks_control.visible = bool(self.cross_region_enabled.value)
        for task, checkbox in self.cross_region_task_checks.items():
            checkbox.disabled = system_state is None or not self.cross_region_enabled.value
            checkbox.value = controller.cross_region_task_is_enabled(system_state, task) if system_state is not None else False
        cross_state = controller.cross_region_task_state(system_state, controller.HEART_TEAM_TASK) if system_state is not None else {}
        self.cross_region_heart_role.value = controller.heart_team_role(cross_state) or "none"
        self.cross_region_heart_role.disabled = system_state is None or not self.cross_region_enabled.value
        self.heart_team_role_setting.disabled = system_state is None
        selected_heart_role = (
            controller.heart_team_role(system_state)
            if isinstance(system_state, dict)
            else None
        )
        self.heart_team_role_setting.value = selected_heart_role or "none"
        self._sync_heart_task_checks()


    async def _on_task_settings_role_selected(self, _event: Any = None) -> None:
        self.task_settings_message.value = ""
        self._apply_task_settings_selection()
        self._safe_update()


    async def _autosave_task_settings(self, _event: Any = None) -> None:
        self.cross_region_weekly_enabled.disabled = not self.cross_region_enabled.value
        self.cross_region_tasks_control.visible = bool(self.cross_region_enabled.value)
        self.cross_region_heart_role.disabled = not self.cross_region_enabled.value
        for checkbox in self.cross_region_task_checks.values():
            checkbox.disabled = not self.cross_region_enabled.value
        self._sync_heart_task_checks()
        self.save_task_settings()


    def _sync_heart_task_checks(self) -> None:
        key = self._parse_task_role_key(self.task_settings_role.value)
        state = self.task_settings_state
        for region, checks, role in (
            (controller.SAME_REGION, self.task_settings_checks, self.heart_team_role_setting),
            (controller.CROSS_REGION, self.cross_region_task_checks, self.cross_region_heart_role),
        ):
            checkbox = checks[controller.HEART_TEAM_TASK]
            if state and key in HeartTeams(state, region).positions():
                role.disabled = True
            has_role = role.value in controller.HEART_TEAM_ROLES
            checkbox.disabled = role.disabled or not has_role
            if not has_role:
                checkbox.value = False


    async def _set_all_task_settings(self, enabled: bool, _event: Any = None) -> None:
        if self.task_settings_role.value is None:
            return
        for checkbox in (*self.task_settings_checks.values(), *self.cross_region_task_checks.values()):
            if not checkbox.disabled:
                checkbox.value = enabled
        self.save_task_settings()


    async def refresh_task_settings(self, _event: Any = None) -> None:
        if self.running:
            self.task_settings_message.value = "一键长草运行中，暂不能刷新"
            self.task_settings_message.color = COLORS["warning"]
            self._safe_update()
            return
        self._reload_task_settings_roles()


    def save_task_settings(self, _event: Any = None) -> bool:
        if self.running:
            self.task_settings_message.value = "一键长草运行中，暂不能修改"
            self.task_settings_message.color = COLORS["warning"]
            self._safe_update()
            return False
        role = self._parse_task_role_key(self.task_settings_role.value)
        if role is None:
            self.task_settings_message.value = "请先选择账号和系统角色"
            self.task_settings_message.color = COLORS["error"]
            self._safe_update()
            return False

        account, system = role
        try:
            state, _ = controller.load_state(controller.STATUS_PATH)
            system_state = state["accounts"][account]["systems"][system]
            system_state["cross_region_enabled"] = bool(
                self.cross_region_enabled.value
            )
            system_state["cross_region_weekly_enabled"] = bool(self.cross_region_weekly_enabled.value)
            system_state["cross_region_task_enabled"] = {
                task: bool(checkbox.value) for task, checkbox in self.cross_region_task_checks.items()
            }
            cross_state = controller.cross_region_task_state(system_state, controller.HEART_TEAM_TASK)
            cross_role = self.cross_region_heart_role.value
            if (system_state["cross_region_enabled"] and system_state["cross_region_task_enabled"].get(controller.HEART_TEAM_TASK)
                    and cross_role not in controller.HEART_TEAM_ROLES):
                raise ValueError("启用跨区同心队前请选择跨区同心队身份")
            controller.set_heart_team_role(cross_state, cross_role if cross_role in controller.HEART_TEAM_ROLES else None)
            selected_heart_role = str(self.heart_team_role_setting.value)
            controller.set_heart_team_role(
                system_state,
                selected_heart_role
                if selected_heart_role in controller.HEART_TEAM_ROLES
                else None,
            )
            system_state["task_enabled"] = {
                task_name: bool(checkbox.value)
                for task_name, checkbox in self.task_settings_checks.items()
            }
            controller.save_state(state, controller.STATUS_PATH)
        except (OSError, KeyError, ValueError, json.JSONDecodeError) as exc:
            self._apply_task_settings_selection()
            self.task_settings_message.value = f"保存失败：{exc}"
            self.task_settings_message.color = COLORS["error"]
            self._safe_update()
            return False

        self.task_settings_state = state
        self.task_settings_message.value = f"{account} · {system} 已保存"
        self.task_settings_message.color = COLORS["done"]
        self.refresh_cards(update=False)
        self._safe_update()
        return True


    def _refresh_serverchan_status(self) -> None:
        configured = bool(get_serverchan_sendkey())
        self.serverchan_status.value = (
            "SENDKEY 已保存"
            if configured
            else "尚未配置。请到 https://sct.ftqq.com 免费获取（每天 5 条额度）"
        )
        self.serverchan_status.color = (
            COLORS["done"] if configured else COLORS["warning"]
        )
        self.serverchan_sendkey.hint_text = (
            "环境变量已配置；留空不会修改"
            if configured
            else "输入 SendKey 后自动保存"
        )


    async def _on_serverchan_enabled_changed(self, _event: Any = None) -> None:
        enabled = bool(self.serverchan_enabled.value)
        if enabled and not get_serverchan_sendkey():
            pending_key = str(self.serverchan_sendkey.value or "").strip()
            if not pending_key or not self.save_serverchan_key():
                self.serverchan_enabled.value = bool(self.settings.get("serverchan_enabled"))
                if not pending_key:
                    self.serverchan_status.value = "请先配置 SendKey"
                    self.serverchan_status.color = COLORS["error"]
                self._safe_update()
                return
        self._refresh_serverchan_status()
        try:
            self._save_ui_changes({"serverchan_enabled": enabled})
        except OSError as exc:
            self.serverchan_enabled.value = bool(self.settings.get("serverchan_enabled"))
            self.serverchan_status.value = f"保存推送开关失败：{exc}"
            self.serverchan_status.color = COLORS["error"]
        self._safe_update()


    async def _autosave_serverchan_key(self, _event: Any = None) -> None:
        if str(self.serverchan_sendkey.value or "").strip():
            self.save_serverchan_key()
        else:
            self.serverchan_sendkey.error_text = None
            self._refresh_serverchan_status()
            self._safe_update()


    def save_serverchan_key(self, _event: Any = None) -> bool:
        send_key = str(self.serverchan_sendkey.value or "").strip()
        if not send_key:
            self.serverchan_status.value = "请输入 SendKey"
            self.serverchan_status.color = COLORS["error"]
            self._safe_update()
            return False
        try:
            set_project_sendkey(send_key)
        except (OSError, ValueError) as exc:
            self.serverchan_sendkey.error_text = "SendKey 格式有误" if isinstance(exc, ValueError) else "无法保存 SendKey"
            self._safe_update()
            return False
        self.serverchan_sendkey.value = ""
        self.serverchan_sendkey.error_text = None
        self._refresh_serverchan_status()
        self._safe_update()
        return True


    async def clear_serverchan_key(self, _event: Any = None) -> None:
        try:
            if self.settings.get("serverchan_enabled"):
                self._save_ui_changes({"serverchan_enabled": False})
                self.serverchan_enabled.value = False
            clear_project_sendkey()
        except OSError:
            self.serverchan_status.value = "清除 API 失败，请检查系统权限"
            self.serverchan_status.color = COLORS["error"]
            self._safe_update()
            return
        self.serverchan_sendkey.value = ""
        self.serverchan_sendkey.error_text = None
        self._refresh_serverchan_status()
        self._safe_update()


    async def pick_adb_path(self, _event: Any = None) -> None:
        current = Path(str(self.adb_path_field.value or DEFAULT_ADB_PATH))
        initial_directory = current.parent if current.parent.is_dir() else None
        selected = await self.adb_file_picker.pick_files(
            dialog_title="选择 adb.exe",
            initial_directory=(
                str(initial_directory)
                if initial_directory is not None
                else None
            ),
            file_type=ft.FilePickerFileType.CUSTOM,
            allowed_extensions=["exe"],
            allow_multiple=False,
        )
        if selected and selected[0].path:
            self.adb_path_field.value = selected[0].path
            self._save_global_field(self.adb_path_field)


    async def pick_mumu_path(self, _event: Any = None) -> None:
        current = str(self.mumu_path_field.value or DEFAULT_MUMU_PATH)
        initial_directory = current if Path(current).is_dir() else None
        selected = await self.mumu_directory_picker.get_directory_path(
            dialog_title="选择 MuMu 安装根目录",
            initial_directory=initial_directory,
        )
        if selected:
            self.mumu_path_field.value = selected
            self._save_global_field(self.mumu_path_field)


    def _mumu_dropdown_options(self) -> list[ft.DropdownOption]:
        return [
            ft.DropdownOption(
                key=item["index"],
                text=f'{item["name"]} · 实例 {item["index"]}',
            )
            for item in self.mumu_instances
        ]


    def _selected_mumu(self) -> Optional[dict[str, str]]:
        selected_index = str(self.mumu_instance.value or "")
        return next(
            (
                item
                for item in self.mumu_instances
                if item["index"] == selected_index
            ),
            None,
        )


    def _update_mumu_status(self) -> None:
        selected = self._selected_mumu()
        if hasattr(self, "screenshot_result"):
            self._sync_capture_controls()
        port = selected["adb_port"].rsplit(":", 1)[-1] if selected else "未选择"
        version = updater.APP_VERSION_LABEL
        if version != "开发版":
            version = f"v{version}"
        self.page.title = f"MoYomi {version} - MuMu ({port})"
        if selected is not None:
            self.mumu_status.value = (
                f'ADB {selected["adb_port"]} · 截图与输入使用实例 {selected["index"]}'
            )
            self.mumu_status.color = COLORS["done"]
        elif self.mumu_instances:
            self.mumu_status.value = f"检测到 {len(self.mumu_instances)} 个运行实例，请选择一个"
            self.mumu_status.color = COLORS["warning"]
        else:
            self.mumu_status.value = "未检测到正在运行的 MuMu 模拟器"
            self.mumu_status.color = COLORS["error"]


    async def _on_mumu_selected(self, _event: Any = None) -> None:
        self._update_mumu_status()
        self._save_global_field(self.mumu_instance)


    async def _on_mumu_refresh(self, _event: Any = None) -> None:
        self.refresh_mumu_instances()
        if self._selected_mumu() is not None:
            self._save_global_field(self.mumu_instance)


    def refresh_mumu_instances(self, _event: Any = None) -> None:
        if self.running or self.tool_running:
            return
        current_index = str(self.mumu_instance.value or self.settings.get("mumu_index") or "")
        mumu_path = str(self.mumu_path_field.value or DEFAULT_MUMU_PATH)
        manager_path = resolve_mumu_manager_path(mumu_path)
        detected_adb = resolve_mumu_adb_path(mumu_path)
        current_adb = Path(str(self.adb_path_field.value or "")).expanduser()
        if detected_adb is not None and not current_adb.is_file():
            self.adb_path_field.value = str(detected_adb)
        if not manager_path.is_file():
            self.mumu_instances = []
            self.mumu_instance.options = []
            self.mumu_instance.value = None
            self._update_mumu_status()
            self.settings_message.value = (
                "未找到 MuMuManager.exe，已检查 nx_main 和 shell 目录"
            )
            self.settings_message.color = COLORS["error"]
            self._safe_update()
            return
        self.mumu_instances = discover_running_mumu_instances(manager_path)
        available_indexes = {item["index"] for item in self.mumu_instances}
        if current_index in available_indexes:
            selected_index: Optional[str] = current_index
        elif len(self.mumu_instances) == 1:
            selected_index = self.mumu_instances[0]["index"]
        else:
            selected_index = None
        self.mumu_instance.options = self._mumu_dropdown_options()
        self.mumu_instance.value = selected_index
        if hasattr(self, "super_oni_primary"):
            self._refresh_super_oni_options()
        self._update_mumu_status()
        if self.mumu_instances:
            self.settings_message.value = "已重新扫描"
            self.settings_message.color = COLORS["muted"]
        else:
            self.settings_message.value = "已找到 MuMuManager，但没有运行中的实例"
            self.settings_message.color = COLORS["warning"]
        self._safe_update()


    def _save_ui_changes(self, changes: dict[str, Any]) -> None:
        with _UI_SETTINGS_LOCK:
            settings = self.settings | changes
            if settings != self.settings:
                save_ui_settings(settings)
                self.settings = settings


    def _read_region_settings(self, edited: Optional[str] = None) -> dict[str, str]:
        fields = {
            "same_region_name": self.same_region_name,
            "cross_region_name": self.cross_region_name,
        }
        values = {key: str(field.value or "").strip() for key, field in fields.items()}
        same, cross = values.values()
        if same and cross and same != cross:
            for field in fields.values():
                field.error_text = None
            return values
        if edited is not None:
            other = "cross_region_name" if edited == "same_region_name" else "same_region_name"
            if not values[edited]:
                raise ValueError("请输入区服名称")
            if values[edited] == (values[other] or self.settings.get(other)):
                raise ValueError("同区和跨区区名不能相同")
            return {edited: values[edited]}
        self.same_region_name.error_text = None if same else "请输入同区区名"
        self.cross_region_name.error_text = None if cross else "请输入跨区区名"
        if same and same == cross:
            self.cross_region_name.error_text = "跨区区名不能与同区相同"
        raise ValueError("请检查区服设置")


    def _read_global_number(self, key: str) -> int | float:
        field = getattr(self, key)
        convert, lower, upper = self.GLOBAL_NUMBERS[key]
        message = f"请输入 {lower}–{upper} 范围内的" + ("整数" if convert is int else "数字")
        try:
            value = convert(str(field.value or "").strip())
        except ValueError:
            raise ValueError(message) from None
        if not lower <= value <= upper:
            raise ValueError(message)
        return value


    def _read_global_field(self, field: Any) -> dict[str, Any]:
        key = field.data
        if key in ("same_region_name", "cross_region_name"):
            return self._read_region_settings(edited=key)
        if key == "adb_path":
            path = Path(str(field.value or "").strip()).expanduser()
            if not path.is_file():
                raise ValueError("请选择有效的 adb.exe")
            return {key: str(path)}
        if key == "mumu_path":
            path = Path(str(field.value or "").strip()).expanduser()
            if not path.is_dir():
                raise ValueError("请选择有效的 MuMu 安装目录")
            if not resolve_mumu_manager_path(path).is_file():
                raise ValueError("MuMu 目录中未找到 MuMuManager.exe")
            return {key: str(path)}
        if key == "mumu_index":
            selected = self._selected_mumu()
            if selected is None:
                raise ValueError("请先选择 MuMu 实例")
            return {"mumu_index": selected["index"], "adb_port": selected["adb_port"]}
        if key == "touch_method":
            return {key: "minitouch" if field.value == "minitouch" else "adb"}
        return {key: self._read_global_number(key)}


    async def _autosave_global_field(self, event: Any) -> None:
        self._save_global_field(event.control)


    def _save_global_field(self, field: Any) -> None:
        try:
            changes = self._read_global_field(field)
            key = field.data
            timing = {"recovery_timeout_seconds", "recovery_unknown_grace_seconds"}
            if key in timing:
                other, = timing - {key}
                try:
                    changes[other] = self._read_global_number(other)
                except ValueError:
                    pass
                effective = self.settings | changes
                if effective["recovery_unknown_grace_seconds"] > effective["recovery_timeout_seconds"]:
                    raise ValueError("未知界面容忍时间不能超过恢复最长时间")
                if other in changes:
                    getattr(self, other).error_text = None
            if key == "mumu_path" and changes[key] != self.settings.get(key):
                self.refresh_mumu_instances()
                if self._selected_mumu() is not None:
                    changes.update(self._read_global_field(self.mumu_instance))
                else:
                    changes.update(mumu_index="", adb_port="")
                if (adb_path := str(self.adb_path_field.value or "").strip()) and Path(adb_path).is_file():
                    changes["adb_path"] = adb_path
            self._save_ui_changes(changes)
        except ValueError as exc:
            field.error_text = str(exc)
            self.settings_message.value = f"{field.label}：{exc}"
            self.settings_message.color = COLORS["error"]
        except OSError as exc:
            field.error_text = "保存失败"
            self.settings_message.value = f"保存失败：{exc}"
            self.settings_message.color = COLORS["error"]
        else:
            field.error_text = None
            self.settings_message.value = f"{field.label}已保存"
            self.settings_message.color = COLORS["done"]
        self._safe_update()


    def _read_settings_from_fields(self) -> Optional[dict[str, Any]]:
        try:
            settings: dict[str, Any] = self._read_region_settings()
            for field in (self.adb_path_field, self.mumu_path_field, self.mumu_instance, self.touch_method,
                          *(getattr(self, key) for key in self.GLOBAL_NUMBERS)):
                try:
                    settings.update(self._read_global_field(field))
                except ValueError as exc:
                    field.error_text = str(exc)
                    raise ValueError(f"{field.label}：{exc}") from None
                field.error_text = None
            if settings["recovery_unknown_grace_seconds"] > settings["recovery_timeout_seconds"]:
                raise ValueError("未知界面容忍时间不能超过恢复最长时间")
            secret_attempts = int(str(self.secret_attempts_field.value).strip())
            market_refresh_count = int(str(self.market_refresh_count_field.value).strip())
            if secret_attempts < 0 or market_refresh_count < 0:
                raise ValueError("协战次数和商品刷新次数不能小于 0")
        except ValueError as exc:
            self.settings_message.value = str(exc)
            self.settings_message.color = COLORS["error"]
            self._safe_update()
            return None
        return settings | {
            "secret_battle_attempts": secret_attempts,
            "market_sniper_refresh_count": market_refresh_count,
            "hide_unavailable_tasks": bool(self.hide_unavailable_tasks.value),
            "serverchan_enabled": bool(self.serverchan_enabled.value),
        }


    def save_settings(self, _event: Any = None) -> bool:
        if self.serverchan_enabled.value:
            pending_key = str(self.serverchan_sendkey.value or "").strip()
            if pending_key and not self.save_serverchan_key():
                return False
            if not get_serverchan_sendkey():
                self.settings_message.value = (
                    "启用推送前请配置 SERVERCHAN_SENDKEY；可到 https://sct.ftqq.com 免费获取"
                )
                self.settings_message.color = COLORS["error"]
                self._safe_update()
                return False
        settings = self._read_settings_from_fields()
        if settings is None:
            return False
        try:
            if hasattr(self, "rokudo"):
                settings.update(self.rokudo.settings_values())
            if getattr(self, "active_tool", None) == "duel_drop" and hasattr(self, "duel_run_target"):
                settings["duel_target"] = self.duel_run_target
            if hasattr(self, "super_oni_primary"):
                settings["super_oni_instances"] = [str(field.value) for field in
                    (self.super_oni_primary, self.super_oni_secondary) if field.value]
                settings["super_oni_bonus"] = [bool(self.super_oni_primary_bonus.value), bool(self.super_oni_secondary_bonus.value)]
            self._save_ui_changes(settings)
        except OSError as exc:
            self.settings_message.value = f"保存失败：{exc}"
            self.settings_message.color = COLORS["error"]
            self._safe_update()
            return False
        self.settings_message.value = "已保存"
        self.settings_message.color = COLORS["done"]
        self._safe_update()
        return True


    def _set_global_settings_disabled(self, disabled: bool) -> None:
        for control in self.global_setting_controls:
            control.disabled = disabled
        cleanup_button = getattr(self, "cleanup_deps_button", None)
        if cleanup_button is not None:
            cleanup_button.disabled = disabled
        if hasattr(self, "task_settings_form"):
            self.task_settings_form.disabled = self.running
        if hasattr(self, "heart_editor"):
            self.heart_editor.panel.disabled = self.running
            if not self.running and self.active_settings_section == "heart":
                self.heart_editor.reload()
