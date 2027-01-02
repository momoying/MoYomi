"""应用外壳与主导航。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import flet as ft

from ui_app.components import *
from ui_app.constants import *
from ui_app.window_layout import (
    CANVAS_HEIGHT, CANVAS_WIDTH, WINDOW_HEIGHT, WINDOW_WIDTH,
    fit_canvas, fit_window, windows_work_area,
)


class LayoutMixin:
    def _configure_window(self) -> None:
        self._window_work_area = None
        self._canvas_fit = (1.0, 0.0, 0.0)
        self.page.window.aspect_ratio = WINDOW_WIDTH / WINDOW_HEIGHT
        self.page.window.prevent_close = True
        self.page.window.on_event = self._on_window_event
        self.page.on_media_change = self._on_display_metrics_change
        self._fit_window_to_screen(initial=True)

    def _fit_window_to_screen(self, *, initial: bool = False) -> None:
        work_area = windows_work_area(self.page.title)
        if not initial and work_area == self._window_work_area:
            return
        self._window_work_area = work_area
        width, height = fit_window(work_area)
        window = self.page.window
        window.min_width, window.min_height = min(960, width), min(600, height)
        if initial:
            window.width, window.height = width, height
        elif not window.maximized and not window.full_screen and not window.minimized:
            scale = min(1.0, width / window.width, height / window.height)
            window.width, window.height = window.width * scale, window.height * scale
        if not initial:
            self._safe_update()

    async def _on_window_event(self, event: ft.WindowEvent) -> None:
        if event.type == ft.WindowEventType.CLOSE:
            self.stop_event.set()
            self._signal_tool_stop()
            screenshot_stop = getattr(self, "screenshot_stop_event", None)
            if screenshot_stop is not None:
                screenshot_stop.set()
            await self.page.window.destroy()
        elif event.type in {ft.WindowEventType.MOVED, ft.WindowEventType.FOCUS, ft.WindowEventType.RESTORE}:
            self._fit_window_to_screen()

    def _on_display_metrics_change(self, _event: Any) -> None:
        self._fit_window_to_screen()

    def _on_viewport_size_change(self, event: ft.LayoutSizeChangeEvent) -> None:
        fitted = fit_canvas(event.width, event.height)
        if fitted is None:
            return
        self._canvas_fit = fitted
        scale, left, top = fitted
        surface = self._layout_surface
        surface.scale = ft.Scale(scale=scale, alignment=ft.Alignment.TOP_LEFT, transform_hit_tests=True)
        surface.left, surface.top = left, top
        self._fit_window_to_screen()
        self._safe_update()

    def _panel(
        self,
        title: str,
        icon: str,
        content: ft.Control,
        expand: Any = None,
        subtitle: Optional[ft.Control] = None,
        actions: Optional[ft.Control] = None,
        heading_extra: Optional[ft.Control] = None,
        compact_heading: bool = False,
    ) -> ft.Container:
        title_controls: list[ft.Control] = [
            ft.Text(
                title,
                size=15,
                weight=ft.FontWeight.BOLD,
                color=COLORS["text"],
            )
        ]
        if subtitle is not None:
            title_controls.append(subtitle)
        heading_leading: list[ft.Control] = [
            ft.Icon(icon, size=18, color=COLORS["active"]),
            ft.Column(title_controls, spacing=1),
        ]
        if heading_extra is not None:
            heading_leading.append(heading_extra)
        heading = ft.Row(
            [
                ft.Row(
                    heading_leading,
                    spacing=10,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                actions or ft.Container(),
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        )
        return ft.Container(
            bgcolor=f"#DD{COLORS['panel'].lstrip('#')}",
            border=ft.Border.all(1, COLORS["border"]),
            border_radius=16,
            padding=(
                ft.Padding(left=16, top=7, right=16, bottom=16)
                if compact_heading
                else 16
            ),
            expand=expand,
            content=ft.Column(
                [
                    heading,
                    ft.Divider(
                        height=2 if compact_heading else 10,
                        color=COLORS["border"],
                    ),
                    content,
                ],
                expand=True,
                spacing=3 if compact_heading else 8,
            ),
        )


    def _build_layout(self) -> ft.Control:
        wallpaper_path = str(self.settings.get("wallpaper_path", ""))
        wallpaper_file = Path(wallpaper_path)
        self.wallpaper_image = ft.Image(
            src=wallpaper_file.read_bytes() if wallpaper_file.is_file() else b"",
            fit=self._wallpaper_box_fit(),
            opacity=float(self.settings.get("wallpaper_opacity", 0.46)),
            visible=bool(wallpaper_path and wallpaper_file.is_file()),
            expand=True,
        )
        self.wallpaper_blur_layer = ft.Container(
            blur=float(self.settings.get("wallpaper_blur", 4.0)),
            visible=self.wallpaper_image.visible,
            expand=True,
            ignore_interactions=True,
        )
        header = ft.Container(
            padding=ft.Padding.symmetric(horizontal=24, vertical=14),
            bgcolor=with_alpha(darken(COLORS["panel"], 0.22), "E6"),
            border=ft.Border(bottom=ft.BorderSide(1, COLORS["border"])),
            content=ft.Row(
                [
                    ft.Row(
                        [
                            ft.Container(
                                width=42,
                                height=42,
                                border_radius=12,
                                bgcolor=COLORS["active_bg"],
                                alignment=ft.Alignment.CENTER,
                                content=ft.Icon(ft.Icons.DASHBOARD_ROUNDED, color=COLORS["active"]),
                            ),
                            ft.Column(
                                [
                                    ft.Text(
                                        "我要摆烂",
                                        size=20,
                                        weight=ft.FontWeight.BOLD,
                                        color=COLORS["text"],
                                    ),
                                    ft.Text(
                                        "MoYomi",
                                        size=11,
                                        color=COLORS["muted"],
                                    ),
                                ],
                                spacing=1,
                            ),
                        ],
                        spacing=12,
                    ),
                    ft.Row(
                        [self.update_notice, self.running_badge],
                        spacing=10,
                    ),
                ],
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            ),
        )

        self.section_pages = {
            "daily": self._build_daily_page(),
            "tools": self._build_tools_page(),
            "settings": self._build_settings_page(),
        }
        # 常驻挂载各主页面并通过 visible 切页，绕开 Flet 0.86.1 替换 Container.content 时的双重补丁 Bug。
        self.section_hosts = {
            key: ft.Container(
                content=page_control,
                expand=True,
                visible=(key == self.active_section),
            )
            for key, page_control in self.section_pages.items()
        }
        self.content_host = ft.Container(
            content=ft.Stack(
                list(self.section_hosts.values()),
                fit=ft.StackFit.EXPAND,
                expand=True,
            ),
            padding=18,
            expand=True,
        )
        navigation = self._build_navigation()
        self._apply_navigation_style()

        foreground = ft.Column(
            [header, navigation, self.content_host],
            spacing=0,
            expand=True,
        )
        content = ft.Stack(
            [self.wallpaper_image, self.wallpaper_blur_layer, foreground],
            fit=ft.StackFit.EXPAND,
            expand=True,
        )
        # 主题重建可能不改变视口尺寸，沿用上一次尺寸事件计算出的比例。
        scale, left, top = self._canvas_fit
        self._layout_surface = ft.Container(
            content=content,
            width=CANVAS_WIDTH,
            height=CANVAS_HEIGHT,
            left=left,
            top=top,
            scale=ft.Scale(scale=scale, alignment=ft.Alignment.TOP_LEFT, transform_hit_tests=True),
        )
        return ft.Stack(
            [self._layout_surface],
            expand=True,
            clip_behavior=ft.ClipBehavior.HARD_EDGE,
            on_size_change=self._on_viewport_size_change,
            size_change_interval=50,
        )


    def _build_navigation(self) -> ft.Container:
        labels = (
            ("daily", "一键长草", ft.Icons.TASK_ALT_ROUNDED),
            ("tools", "小工具", ft.Icons.HANDYMAN_ROUNDED),
            ("settings", "设置", ft.Icons.SETTINGS_ROUNDED),
        )
        controls = []
        for key, label, icon in labels:
            item = ft.Container(
                data=key,
                height=48,
                expand=True,
                alignment=ft.Alignment.CENTER,
                content=ft.Row(
                    [
                        ft.Icon(icon, size=19, color=COLORS["text"]),
                        ft.Text(
                            label,
                            size=15,
                            weight=ft.FontWeight.W_600,
                            color=COLORS["text"],
                        ),
                    ],
                    spacing=8,
                    alignment=ft.MainAxisAlignment.CENTER,
                ),
                border=ft.Border(
                    bottom=ft.BorderSide(3, "transparent"),
                ),
                on_click=self._on_navigation_click,
                on_hover=self._on_navigation_hover,
            )
            self.nav_items[key] = item
            controls.append(item)
        return ft.Container(
            bgcolor=with_alpha(COLORS["panel"], "E6"),
            border=ft.Border(bottom=ft.BorderSide(1, COLORS["border"])),
            content=ft.Row(controls, spacing=0),
        )


    def _apply_navigation_style(self) -> None:
        for key, item in self.nav_items.items():
            selected = key == self.active_section
            for control in item.content.controls:
                control.color = COLORS["active"] if selected else COLORS["text"]
            item.bgcolor = with_alpha(COLORS["active"], "1A") if selected else None
            item.border = ft.Border(
                bottom=ft.BorderSide(
                    3,
                    COLORS["active"] if selected else "transparent",
                )
            )


    def _on_navigation_hover(self, event: Any) -> None:
        """悬停时给未选中的页签加一层淡淡的主题色底，提示可点击。"""
        item = event.control
        if item.data == self.active_section:
            return
        item.bgcolor = with_alpha(COLORS["active"], "12") if str(event.data).lower() == "true" else None
        self._safe_update()


    def _on_navigation_click(self, event: Any) -> None:
        section = str(event.control.data)
        self._show_section(section)


    def _show_section(self, section: str, update: bool = True) -> None:
        if section not in self.section_pages:
            return
        self.active_section = section
        if section == "settings" and self.active_settings_section == "heart":
            self.heart_editor.reload()
        hosts = getattr(self, "section_hosts", None)
        if hosts is not None:
            for key, host in hosts.items():
                host.visible = key == section
        else:
            self.content_host.content = self.section_pages[section]
        if section == "daily":
            self._refresh_environment_bar()
        self._apply_navigation_style()
        if update:
            self._safe_update()
