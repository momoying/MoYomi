"""日常任务页面与中控事件处理。"""

from __future__ import annotations

import asyncio
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import flet as ft

import main as controller

from ui_app import merchant_view
from ui_app.components import *
from ui_app.constants import *
from ui_app.settings_store import *


def parse_one_shot_run_at(
    hour_text: str,
    minute_text: str,
    now: datetime,
) -> datetime:
    """将小时和分钟转为今天或明天的最近运行时间。"""
    if now.tzinfo is None:
        now = now.astimezone()
    current_minute = now.replace(second=0, microsecond=0)
    try:
        scheduled_at = current_minute.replace(
            hour=int(hour_text),
            minute=int(minute_text),
        )
    except ValueError as exc:
        raise ValueError("小时可填 0–23，分钟可填 0–59") from exc
    if scheduled_at < current_minute:
        scheduled_at += timedelta(days=1)
    return scheduled_at


def _task_availability(now: datetime) -> tuple[bool, bool]:
    return (
        controller.task_is_available(controller.MERCHANT_TASK, now),
        controller.task_is_available(controller.GUILD_KIRIN_TASK, now),
    )


def _update_running_summary(page: Any, detail: str = "") -> None:
    """把当前账号、任务和队列进度写进页眉徽标，运行时不必翻日志也能知道进展。"""
    base = getattr(page, "_run_badge_base", "")
    badge_text = getattr(page, "running_badge_text", None)
    if not getattr(page, "running", False) or not base or badge_text is None:
        return
    parts = [base]
    total = getattr(page, "_run_queue_total", 0)
    if total:
        parts.append(f"{min(getattr(page, '_run_queue_index', 0), total)}/{total}")
    if detail:
        parts.append(detail)
    badge_text.value = " · ".join(parts)

def _refresh_single_task_chips(page: Any) -> None:
    """按下拉框选项重建单任务芯片；下拉框只保存状态，界面上用芯片选择。"""
    chips = getattr(page, "single_task_chips", None)
    selector = getattr(page, "single_task_selector", None)
    if chips is None or selector is None:
        return
    options = list(getattr(selector, "options", None) or [])
    if not options:
        chips.controls = [ft.Text("当前无可选任务", size=12, color=COLORS["muted"])]
        return
    selected = getattr(selector, "value", None)
    disabled = bool(getattr(page, "running", False) or getattr(selector, "disabled", False))

    def choose(event: Any) -> None:
        if disabled:
            return
        selector.value = event.control.data
        page._on_single_task_selected(SimpleNamespace(control=selector))
        _refresh_single_task_chips(page)
        page._safe_update()

    chips.controls = [
        ft.Container(
            data=option.key,
            on_click=choose,
            border_radius=999,
            padding=ft.Padding.symmetric(horizontal=12, vertical=7),
            bgcolor=COLORS["active_bg"] if option.key == selected else COLORS["panel_alt"],
            border=ft.Border.all(1, COLORS["active"] if option.key == selected else COLORS["border"]),
            opacity=0.5 if disabled else 1.0,
            content=ft.Row(
                [
                    ft.Icon(
                        TASK_ICONS.get(option.key, ft.Icons.CHECK_CIRCLE_OUTLINE_ROUNDED),
                        size=15,
                        color=COLORS["active"] if option.key == selected else COLORS["muted"],
                    ),
                    ft.Text(
                        option.text,
                        size=13,
                        color=COLORS["active"] if option.key == selected else COLORS["text"],
                    ),
                ],
                spacing=6,
                tight=True,
            ),
        )
        for option in options
    ]

class DailyPageMixin:
    def _build_daily_page(self) -> ft.Control:
        self.single_task_chips = ft.Row(spacing=8, run_spacing=8, wrap=True)
        self.single_task_selector_panel = ft.Column(
            [
                ft.Text("选择要单独运行的任务", size=12, color=COLORS["muted"]),
                self.single_task_chips,
            ],
            spacing=8,
            tight=True,
            visible=self.single_task_mode,
        )
        _refresh_single_task_chips(self)

        def option_row(title: str, hint: str, switch: ft.Switch) -> ft.Container:
            return ft.Container(
                bgcolor=COLORS["panel_alt"],
                border_radius=12,
                padding=ft.Padding.symmetric(horizontal=14, vertical=10),
                content=ft.Row(
                    [
                        ft.Column(
                            [
                                ft.Text(title, size=14, color=COLORS["text"]),
                                ft.Text(hint, size=11, color=COLORS["muted"]),
                            ],
                            spacing=2,
                            tight=True,
                            expand=True,
                        ),
                        switch,
                    ],
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            )

        self.task_options_button = ft.IconButton(
            icon=ft.Icons.TUNE_ROUNDED,
            icon_color=COLORS["muted"],
            width=40,
            height=40,
            tooltip="更多任务选项",
            on_click=self.open_task_options_dialog,
        )
        self.task_options_dialog = ft.AlertDialog(
            modal=True,
            bgcolor=COLORS["panel"],
            shape=ft.RoundedRectangleBorder(radius=20),
            title=ft.Row(
                [
                    ft.Container(
                        content=ft.Icon(ft.Icons.TUNE_ROUNDED, size=21, color=COLORS["active"]),
                        alignment=ft.Alignment.CENTER,
                        bgcolor=COLORS["active_bg"],
                        border_radius=10,
                        width=38,
                        height=38,
                    ),
                    ft.Text("任务选项", size=19, weight=ft.FontWeight.W_600),
                ],
                spacing=11,
            ),
            content=ft.Column(
                [
                    option_row("隐藏不可用任务", "不显示未开放或已关闭的任务", self.hide_unavailable_tasks),
                    option_row("单任务模式", "只运行一个指定任务，不跑完整队列", self.single_task_mode_switch),
                    self.single_task_selector_panel,
                ],
                spacing=10,
                tight=True,
                width=380,
            ),
            actions=[ft.FilledButton(content="完成", on_click=self.close_task_options_dialog)],
        )
        self._refresh_task_options_button()
        task_filter = ft.Column(
            [
                ft.Text(
                    "任务类型",
                    size=12,
                    color=COLORS["muted"],
                    text_align=ft.TextAlign.CENTER,
                ),
                self.task_mode_selector,
            ],
            spacing=1,
            tight=True,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        )
        self.important_results_chips = ft.Row(
            spacing=8,
            expand=True,
            scroll=ft.ScrollMode.AUTO,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        self.important_results_bar = ft.Container(
            bgcolor=with_alpha(COLORS["panel_alt"], "AA"),
            border=ft.Border.all(1, COLORS["border"]),
            border_radius=12,
            padding=ft.Padding.symmetric(horizontal=12, vertical=8),
            content=ft.Row(
                [
                    ft.Row(
                        [
                            ft.Icon(
                                ft.Icons.AUTO_AWESOME_ROUNDED,
                                size=16,
                                color=COLORS["warning"],
                            ),
                            self.important_summary_text,
                            self.important_results_chips,
                        ],
                        spacing=7,
                        expand=True,
                    ),
                    ft.Container(width=1, height=18, bgcolor=COLORS["border"]),
                    self.important_filter_button,
                ],
                spacing=10,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )
        self.environment_message = ft.Text(size=12, color=COLORS["warning"], expand=True)
        self.environment_bar = ft.Container(
            visible=False,
            bgcolor=COLORS["warning_bg"],
            border=ft.Border.all(1, COLORS["warning"]),
            border_radius=12,
            padding=ft.Padding.symmetric(horizontal=12, vertical=6),
            content=ft.Row(
                [
                    ft.Icon(ft.Icons.WARNING_AMBER_ROUNDED, size=18, color=COLORS["warning"]),
                    self.environment_message,
                    ft.TextButton(
                        content="去设置",
                        style=ft.ButtonStyle(color=COLORS["warning"]),
                        on_click=self._open_global_settings,
                    ),
                ],
                spacing=8,
            ),
        )
        self._refresh_environment_bar()
        accounts_content = ft.Column(
            [self.environment_bar, self.important_results_bar, self.cards_grid],
            spacing=10,
            expand=True,
        )
        accounts_panel = self._panel(
            "账号 / 角色状态",
            ft.Icons.GROUP_ROUNDED,
            accounts_content,
            expand=True,
            subtitle=self.summary_text,
            heading_extra=task_filter,
            compact_heading=True,
            actions=ft.Row(
                [
                    self.refresh_button,
                    self.schedule_button,
                    self.task_options_button,
                    self.start_button,
                ],
                spacing=8,
                tight=True,
            ),
        )
        log_panel = self._panel(
            "日常 / 周常任务日志",
            ft.Icons.TERMINAL_ROUNDED,
            self.log_view,
            expand=True,
        )
        body = ft.Row(
            [
                accounts_panel,
                ft.Container(log_panel, width=410),
            ],
            spacing=14,
            expand=True,
            vertical_alignment=ft.CrossAxisAlignment.STRETCH,
        )
        return body


    def _first_accounts_form(self):
        """无账号文件时允许直接录入，仍可切换到小工具。"""
        def account_field(label):
            return ft.TextField(label=label, multiline=True, min_lines=2, max_lines=5,
                                border_radius=10, text_size=14, focused_border_color=COLORS["active"])

        ios, android = account_field("iOS 账号"), account_field("Android 账号")
        hint = ft.Text("两个系统都有角色时，在两栏填入同一个账号名。", color=COLORS["muted"], size=12)

        def save(_):
            try:
                controller.create_initial_accounts(ios.value or "", android.value or "", controller.STATUS_PATH)
            except FileExistsError:
                self.append_log("WARN", "已存在账号记录，保留现有数据。")
            except (OSError, ValueError) as exc:
                hint.value, hint.color = str(exc), COLORS["error"]
                self._safe_update()
                return
            self._reload_task_settings_roles(update=False)
            self.refresh_cards()
            self.append_log("INFO", "账号已加载，请在设置中核对模拟器路径、实例和区服。")

        return ft.Container(
            col=12, padding=20, bgcolor=COLORS["panel_alt"], border_radius=14,
            content=ft.Column([
                ft.Text("添加游戏账号", size=18, weight=ft.FontWeight.W_600, color=COLORS["text"]),
                ft.Text("按游戏切换账号列表中的名称填写，每行一个，不要填写密码。", size=13, color=COLORS["text"]),
                ios, android, hint,
                ft.Button(content="保存账号", icon=ft.Icons.CHECK_ROUNDED, on_click=save,
                          bgcolor=COLORS["active"], color=COLORS["page"]),
            ], spacing=14, tight=True),
        )

    def refresh_cards(self, update: bool = True) -> bool:
        if not controller.STATUS_PATH.exists():
            self.cards.clear()
            if not hasattr(self, "_account_setup"):
                self._account_setup = self._first_accounts_form()
            self.cards_grid.controls = [self._account_setup]
            self._last_task_availability = _task_availability(datetime.now().astimezone())
            self._refresh_task_summary()
            if update:
                self._safe_update()
            return False
        try:
            daily_state, migrated = controller.load_state(controller.STATUS_PATH)
            if migrated:
                controller.save_state(daily_state, controller.STATUS_PATH)
            if self.task_mode == controller.WEEKLY_MODE:
                state, weekly_migrated = controller.load_weekly_state(
                    controller.WEEKLY_STATUS_PATH,
                    daily_state,
                )
                if weekly_migrated or not controller.WEEKLY_STATUS_PATH.is_file():
                    controller.save_weekly_state(
                        state,
                        controller.WEEKLY_STATUS_PATH,
                    )
                active_accounts = daily_state["accounts"]
            else:
                state = daily_state
                active_accounts = daily_state["accounts"]
        except Exception as exc:
            self.append_log("ERROR", f"无法读取账号状态：{exc}")
            return False

        now = datetime.now().astimezone()
        self._refresh_single_task_options(daily_state, now)
        self.cards.clear()
        self.cards_grid.controls.clear()
        if self.single_task_mode and self.single_task_name is None:
            active_accounts = {}
        merchant_plan = controller.merchant_plan(daily_state, now) if self.task_mode == controller.DAILY_MODE else None
        for account, account_state in active_accounts.items():
            for system, daily_system in account_state["systems"].items():
                system_state = state["accounts"][account]["systems"][system]
                cross_weekly_record = None
                if self.task_mode == controller.WEEKLY_MODE and controller.cross_region_weekly_is_enabled(daily_system):
                    cross_weekly_record = controller.weekly_task_record(state, account, system, controller.CROSS_REGION)
                card = AccountCardView(
                    account,
                    system,
                    system_state,
                    now,
                    task_mode=self.task_mode,
                    single_task_name=(
                        self.single_task_name if self.single_task_mode else None
                    ),
                    on_detection_open=self._show_detection_dialog,
                    cross_region_weekly_record=cross_weekly_record,
                    merchant_plan=merchant_plan,
                )
                self.cards[(account, system)] = card
                self.cards_grid.controls.append(card.control)
        if self.single_task_mode and self.single_task_name is None:
            self.cards_grid.controls.append(
                ft.Container(
                    padding=20,
                    content=ft.Text(
                        (
                            "请先选择一个任务"
                            if self.single_task_selector.options
                            else "当前无可选任务"
                        ),
                        size=13,
                        color=COLORS["muted"],
                    ),
                )
            )
        self._apply_task_visibility()
        self._refresh_task_summary()
        self._last_task_availability = _task_availability(now)
        if update:
            self._safe_update()
        return True

    def _show_detection_dialog(
        self,
        account: str,
        system: str,
        task_name: str,
    ) -> None:
        if self.running or self.task_mode != controller.DAILY_MODE:
            return
        try:
            state, _ = controller.load_state(controller.STATUS_PATH)
            system_state = state["accounts"][account]["systems"][system]
        except (OSError, KeyError, ValueError) as exc:
            self.append_log("ERROR", f"无法读取检测状态：{exc}")
            return

        now = datetime.now().astimezone()

        def choose(region: str, result: str | None) -> None:
            if self._set_manual_detection_result(account, system, task_name, region, result):
                self.page.pop_dialog()

        def edit_shards(region, current):
            def save(ticket, offers):
                if self._set_manual_detection_result(
                    account, system, task_name, region, ticket, special_shards=offers,
                ):
                    self.page.pop_dialog()

            def cancel():
                dialog.content = body
                self._safe_update()

            offers = controller.merchant_special_shards(system_state, region) if current else ()
            dialog.content = merchant_view.offer_editor(region, current, offers, save, cancel)
            self._safe_update()

        def option(
            label: str,
            region: str,
            result: str,
            current: str | None,
            accent: str,
            selected_bg: str,
            width: int,
        ) -> ft.Button:
            selected = result == current
            controls: list[ft.Control] = [
                ft.Text(label, size=12, weight=ft.FontWeight.W_600, expand=True)
            ]
            if selected:
                controls.append(ft.Icon(ft.Icons.CHECK_ROUNDED, size=17, color=accent))
            return ft.Button(
                content=ft.Row(controls, spacing=4),
                width=width,
                height=44,
                color=accent if selected else COLORS["text"],
                bgcolor=selected_bg if selected else COLORS["panel"],
                elevation=0,
                style=ft.ButtonStyle(
                    side=ft.BorderSide(1, accent if selected else COLORS["border"]),
                    shape=ft.RoundedRectangleBorder(radius=11),
                    padding=ft.Padding.symmetric(horizontal=12, vertical=6),
                ),
                on_click=lambda _event: choose(region, result),
            )

        if task_name not in {controller.BOUNTY_TASK, controller.MERCHANT_TASK}:
            return
        if not controller.task_is_available(task_name, now):
            return
        regions = []
        if controller.task_is_enabled(system_state, task_name):
            regions.append(controller.SAME_REGION)
        if (controller.cross_region_is_enabled(system_state)
                and controller.cross_region_task_is_enabled(system_state, task_name)):
            regions.append(controller.CROSS_REGION)
        if not regions:
            return

        panels = []
        for region in regions:
            accent = "#93C5FD" if region == controller.SAME_REGION else "#C4B5FD"
            selected_bg = "#203852" if region == controller.SAME_REGION else "#302849"
            current = (
                controller.task_record_result(system_state, task_name, region)
                if not controller.task_is_due(task_name, system_state, now, region=region)
                else None
            )
            if task_name == controller.MERCHANT_TASK:
                prices = ft.Row(
                    [
                        option(
                            f"{price.rsplit('_', 1)[-1]} 蓝票", region, price, current,
                            COLORS["warning"] if price == controller.MERCHANT_STOP_RESULT else accent,
                            COLORS["warning_bg"] if price == controller.MERCHANT_STOP_RESULT else selected_bg,
                            100,
                        )
                        for price in controller.MERCHANT_RESULT_DETAILS
                        if price.startswith("blue_ticket_")
                    ],
                    wrap=True,
                    spacing=8,
                    run_spacing=8,
                )
                options = [
                    prices,
                    *(
                        option(controller.MERCHANT_RESULT_DETAILS[result], region, result, current,
                               accent, selected_bg, 212)
                        for result in ("no_blue_ticket", "unknown_price")
                    ),
                    ft.TextButton(
                        content="编辑特惠黑碎", on_click=lambda _, r=region, value=current: edit_shards(r, value),
                    ),
                ]
            else:
                options = [
                    option(label, region, result, current, accent, selected_bg, 212)
                    for result, label in controller.BOUNTY_RESULT_DETAILS.items()
                ]
            panels.append(
                ft.Container(
                    width=240,
                    padding=14,
                    bgcolor=COLORS["panel_alt"],
                    border=ft.Border.all(1, COLORS["border"]),
                    border_radius=14,
                    content=ft.Column(
                        [
                            ft.Text(
                                controller.REGION_LABELS[region],
                                size=14,
                                color=accent,
                                weight=ft.FontWeight.BOLD,
                            ),
                            *options,
                            ft.TextButton(
                                content="恢复待检测",
                                icon=ft.Icons.REPLAY_ROUNDED,
                                on_click=lambda _event, region=region: choose(region, None),
                            ),
                        ],
                        spacing=8,
                        tight=True,
                    ),
                )
            )
        body = ft.Row(panels, spacing=12, tight=True, vertical_alignment=ft.CrossAxisAlignment.START)

        dialog = ft.AlertDialog(
            modal=False,
            bgcolor=COLORS["panel"],
            shape=ft.RoundedRectangleBorder(radius=18),
            title=ft.Row(
                [
                    ft.Container(
                        width=38,
                        height=38,
                        border_radius=11,
                        bgcolor=COLORS["active_bg"],
                        alignment=ft.Alignment.CENTER,
                        content=ft.Icon(
                            TASK_ICONS[task_name], color=COLORS["active"], size=21
                        ),
                    ),
                    ft.Column(
                        [
                            ft.Text(
                                f"设置{controller.TASK_LABELS[task_name]}结果",
                                size=16,
                                weight=ft.FontWeight.BOLD,
                            ),
                            ft.Text(
                                f"{account} · {system}",
                                size=11,
                                color=COLORS["muted"],
                            ),
                        ],
                        spacing=2,
                        tight=True,
                    ),
                ],
                spacing=11,
                tight=True,
            ),
            content=body,
        )
        self.page.show_dialog(dialog)

    def _set_manual_detection_result(
        self,
        account: str,
        system: str,
        task_name: str,
        region: str,
        result: str | None,
        *,
        special_shards: list[dict] | None = None,
    ) -> bool:
        if self.running or self.task_mode != controller.DAILY_MODE:
            self.append_log("WARN", "运行期间不能修改检测状态")
            return False
        now = datetime.now().astimezone()
        try:
            state, _ = controller.load_state(controller.STATUS_PATH)
            system_state = state["accounts"][account]["systems"][system]
            enabled = (
                controller.cross_region_is_enabled(system_state) and controller.cross_region_task_is_enabled(system_state, task_name)
                if region == controller.CROSS_REGION
                else controller.task_is_enabled(system_state, task_name)
            )
            if not enabled:
                raise ValueError("该检测任务已禁用")
            if task_name == controller.MERCHANT_TASK and not controller.task_is_available(
                task_name, now
            ):
                raise ValueError("奸商检测今日未开放")
            controller.set_manual_detection_result(
                state, account, system, task_name, result, now, region=region, special_shards=special_shards,
            )
            controller.save_state(state, controller.STATUS_PATH)
        except (OSError, KeyError, ValueError) as exc:
            self.append_log("ERROR", f"保存检测状态失败：{exc}")
            return False

        self.refresh_cards()
        label = (
            controller.BOUNTY_RESULT_DETAILS.get(result)
            if task_name == controller.BOUNTY_TASK
            else controller.MERCHANT_RESULT_DETAILS.get(result)
        ) or "恢复待检测"
        if special_shards is not None:
            label += "，" + ("，".join(merchant_view.offer_detail(offer) for offer in special_shards) or "无特惠黑碎")
        region_label = controller.REGION_LABELS[region]
        self.append_log(
            "INFO",
            f"{account} · {system} · {region_label} · {controller.TASK_LABELS[task_name]}：{label}",
        )
        return True


    def _environment_issues(self) -> list[str]:
        """列出会让任务无法启动的环境缺项；只检查必填且可本地判断的内容。"""
        issues: list[str] = []
        adb_field = getattr(self, "adb_path_field", None)
        if adb_field is not None and not Path(str(adb_field.value or "").strip()).is_file():
            issues.append("ADB 路径无效")
        mumu_instance = getattr(self, "mumu_instance", None)
        if mumu_instance is not None and not mumu_instance.value:
            issues.append("未选择 MuMu 模拟器实例")
        return issues


    def _refresh_environment_bar(self) -> None:
        bar = getattr(self, "environment_bar", None)
        if bar is None:
            return
        issues = self._environment_issues()
        bar.visible = bool(issues)
        self.environment_message.value = "运行环境未就绪：" + "；".join(issues)


    def _open_global_settings(self, _event: Any = None) -> None:
        """从环境提示条直接跳到全局设置页。"""
        self._show_section("settings", update=False)
        self._on_settings_navigation_click(SimpleNamespace(control=SimpleNamespace(data="global")))


    def _refresh_task_summary(self) -> None:
        refresh_environment = getattr(self, "_refresh_environment_bar", None)
        if refresh_environment is not None:
            refresh_environment()
        unfinished_statuses = {"pending", "active", "error"}
        due_systems = sum(
            any(
                view.status in unfinished_statuses
                for view in card.task_views.values()
            )
            for card in self.cards.values()
        )
        if self.single_task_mode and self.single_task_name is None:
            self.summary_text.value = (
                "请选择任务"
                if self.single_task_selector.options
                else "当前无可选任务"
            )
        else:
            self.summary_text.value = (
                f"{len(self.cards)} 个角色 · {due_systems} 个待执行"
            )
        if hasattr(self, "important_results_bar"):
            self.important_results_bar.visible = (
                self.task_mode == controller.DAILY_MODE
                and not self.single_task_mode
            )
        important_results = Counter(
            label
            for card in self.cards.values()
            for label in card.important_result_labels(include_merchant=False)
        )
        heading, offers = merchant_view.best_summary(self.cards)
        if important_results or offers:
            rendered = " · ".join(
                f"{label} ×{count}" if count > 1 else label
                for label, count in important_results.items()
            )
            if offers:
                prices = " · ".join(row[0] for row in offers)
                rendered = " · ".join(filter(None, (rendered, f"{heading}  {prices}")))
            self.important_summary_text.value = f"重要结果：{rendered}"
            self.important_summary_text.color = COLORS["warning"]
            self.important_summary_text.visible = not hasattr(
                self, "important_results_chips"
            )
            if hasattr(self, "important_results_chips"):
                warning_labels = {
                    label for label in important_results
                    if label.startswith("现世勾")
                }
                self.important_results_chips.controls = [
                    ft.Container(
                        padding=ft.Padding.symmetric(horizontal=11, vertical=6),
                        bgcolor=(
                            COLORS["warning_bg"]
                            if label in warning_labels
                            else COLORS["active_bg"]
                        ),
                        border=ft.Border.all(
                            1,
                            COLORS["warning"]
                            if label in warning_labels
                            else COLORS["active"],
                        ),
                        border_radius=8,
                        content=ft.Text(
                            f"{label} ×{count}" if count > 1 else label,
                            size=12,
                            weight=ft.FontWeight.W_600,
                            color=(
                                COLORS["warning"]
                                if label in warning_labels
                                else COLORS["text"]
                            ),
                        ),
                    )
                    for label, count in important_results.items()
                ]
                if offers:
                    self.important_results_chips.controls.append(
                        ft.Text(heading, size=12, color=COLORS["muted"], weight=ft.FontWeight.W_600)
                    )
                for label, tip, owner, kind, price in offers:
                    if kind:
                        color, bg = "#DBC2FF", "#352946"
                    elif price == 50:
                        color, bg = COLORS["warning"], COLORS["warning_bg"]
                    else:
                        color, bg = "#A5DCFF", "#19354F"
                    self.important_results_chips.controls.append(ft.Container(
                        padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                        border_radius=8, bgcolor=bg, border=ft.Border.all(1, "#55" + color[-6:]),
                        content=ft.Text(label, size=12, color=color, weight=ft.FontWeight.W_600),
                        tooltip=tip,
                        on_click=lambda event, card=owner: merchant_view.show_details(event.page, card),
                    ))
        else:
            merchant_open = controller.task_is_available(
                controller.MERCHANT_TASK,
                datetime.now().astimezone(),
            )
            scope = "悬赏和奸商" if merchant_open else "悬赏"
            self.important_summary_text.value = f"暂无{scope}结果"
            self.important_summary_text.color = COLORS["muted"]
            self.important_summary_text.visible = True
            if hasattr(self, "important_results_chips"):
                self.important_results_chips.controls.clear()
        hit_cards = sum(
            bool(card.important_result_labels())
            for card in self.cards.values()
        )
        if hit_cards == 0 and self.show_important_only:
            self.show_important_only = False
            if hasattr(self, "_apply_task_visibility"):
                self._apply_task_visibility()
        DailyPageMixin._sync_important_filter_control(self, hit_cards)


    def _sync_important_filter_control(self, hit_cards: int) -> None:
        """同步「全部 | 出货 (N)」分段切换的外观、计数与禁用状态。"""
        active = bool(self.show_important_only) and hit_cards > 0
        all_tab = getattr(self, "_important_filter_all_tab", None)
        hits_tab = getattr(self, "_important_filter_hits_tab", None)
        all_text = getattr(self, "_important_filter_all_text", None)
        hits_text = getattr(self, "_important_filter_hits_text", None)
        container = getattr(self, "important_filter_button", None)
        if all_tab is not None and hits_tab is not None and all_text is not None and hits_text is not None:
            if container is not None:
                container.bgcolor = with_alpha(COLORS["panel"], "CC")
                container.border = ft.Border.all(
                    1,
                    with_alpha(COLORS["active"], "66") if hit_cards > 0 else COLORS["border"],
                )
            all_tab.bgcolor = "transparent" if active else COLORS["active"]
            all_text.color = COLORS["text"] if active else COLORS["on_active"]
            all_text.weight = ft.FontWeight.W_500 if active else ft.FontWeight.W_600

            hits_text.value = f"出货 ({hit_cards})"
            hits_tab.disabled = hit_cards == 0
            if hit_cards == 0:
                hits_tab.bgcolor = "transparent"
                hits_text.color = COLORS["muted"]
                hits_text.weight = ft.FontWeight.W_500
                hits_tab.tooltip = "当前暂无出货角色"
            elif active:
                hits_tab.bgcolor = COLORS["active"]
                hits_text.color = COLORS["on_active"]
                hits_text.weight = ft.FontWeight.W_600
                hits_tab.tooltip = "当前仅显示出货角色，点击「全部」恢复完整列表"
            else:
                hits_tab.bgcolor = "transparent"
                hits_text.color = COLORS["text"]
                hits_text.weight = ft.FontWeight.W_500
                hits_tab.tooltip = "只显示发现勾协、蓝票或特惠黑碎的角色"
            return

        # 兼容精简测试桩（直接挂单个 Button/SimpleNamespace 的旧测试）。
        if container is not None:
            container.content = f"出货 ({hit_cards})" if active else "全部"
            container.bgcolor = COLORS["active"] if active else "transparent"


    def _set_important_filter(self, only_hits: bool) -> None:
        if self.task_mode != controller.DAILY_MODE:
            return
        hit_cards = sum(
            bool(card.important_result_labels())
            for card in self.cards.values()
        )
        target = bool(only_hits) and hit_cards > 0
        if target == self.show_important_only:
            return
        self.show_important_only = target
        self._apply_task_visibility()
        self._refresh_task_summary()
        self._safe_update()


    def toggle_important_filter(self, _event: Any = None) -> None:
        self._set_important_filter(not self.show_important_only)


    def refresh_status(self, _event: Any = None) -> None:
        if self.running:
            return
        if self.refresh_cards():
            self.append_log("INFO", "状态已刷新")


    def _apply_task_visibility(self) -> None:
        hide_unavailable = bool(self.hide_unavailable_tasks.value)
        for card in self.cards.values():
            for task_view in card.task_views.values():
                task_view.control.visible = not (
                    hide_unavailable
                    and task_view.status in {"unavailable", "disabled"}
                )
            has_visible_tasks = any(
                task_view.control.visible for task_view in card.task_views.values()
            )
            card.task_grid.visible = has_visible_tasks
            card.task_divider.visible = has_visible_tasks
            card.control.visible = self.single_task_mode or (
                not self.show_important_only or bool(card.important_result_labels())
            )


    def _on_hide_unavailable_changed(self, _event: Any = None) -> None:
        self._apply_task_visibility()
        try:
            self._save_ui_changes({"hide_unavailable_tasks": bool(self.hide_unavailable_tasks.value)})
        except OSError as exc:
            self.append_log("ERROR", f"保存任务显示设置失败：{exc}")
        self._safe_update()


    def _on_task_mode_changed(self, _event: Any = None) -> None:
        if self.running:
            return
        selected = list(self.task_mode_selector.selected)
        self.task_mode = selected[0] if selected else controller.DAILY_MODE
        self.single_task_name = None
        self.single_task_selector.value = None
        self.start_button.disabled = self.single_task_mode
        if self.task_mode == controller.WEEKLY_MODE:
            self.show_important_only = False
        self.refresh_cards(update=False)
        self._safe_update()


    def _refresh_single_task_options(
        self,
        daily_state: dict[str, Any],
        now: datetime,
    ) -> None:
        systems = [
            system_state
            for account_state in daily_state["accounts"].values()
            for system_state in account_state["systems"].values()
        ]
        if self.task_mode == controller.WEEKLY_MODE:
            task_names = WEEKLY_UI_TASK_ORDER if systems else ()
        else:
            task_names = [
                task_name
                for task_name in UI_TASK_ORDER
                if controller.task_is_available(task_name, now)
                and any(
                    controller.combined_task_is_enabled(system_state, task_name)
                    for system_state in systems
                )
            ]
        if self.single_task_name not in task_names:
            self.single_task_name = None
            if self.single_task_mode and not self.running:
                self.start_button.disabled = True
        self.single_task_selector.options = [
            ft.DropdownOption(
                key=task_name,
                text=controller.TASK_LABELS[task_name],
            )
            for task_name in task_names
        ]
        self.single_task_selector.value = self.single_task_name
        self.single_task_selector.disabled = self.running or not task_names
        self.single_task_selector.hint_text = (
            "请选择任务" if task_names else "当前无可选任务"
        )
        _refresh_single_task_chips(self)


    def _set_single_task_mode(
        self,
        enabled: bool,
        *,
        update: bool = True,
        log: bool = True,
        refresh_cards: bool = True,
    ) -> None:
        if self.running:
            return
        self.single_task_mode = enabled
        self.single_task_name = None
        self.single_task_mode_switch.value = enabled
        self.single_task_selector_panel.visible = enabled
        self._refresh_task_options_button()
        self.single_task_selector.value = None
        _refresh_single_task_chips(self)
        self.start_button.disabled = enabled
        if refresh_cards:
            self.refresh_cards(update=False)
        if log:
            self.append_log(
                "INFO",
                "已切换到单任务模式" if enabled else "已退出单任务模式",
            )
        if update:
            self._safe_update()


    def _on_single_task_mode_changed(self, event: Any = None) -> None:
        enabled = bool(
            getattr(getattr(event, "control", None), "value", False)
        )
        self._set_single_task_mode(enabled)


    def _on_single_task_selected(self, event: Any = None) -> None:
        if self.running:
            return
        self.single_task_name = getattr(
            getattr(event, "control", None),
            "value",
            self.single_task_selector.value,
        )
        self.start_button.disabled = self.single_task_mode and not self.single_task_name
        self.refresh_cards(update=False)
        self._safe_update()


    def open_task_options_dialog(self, _event: Any = None) -> None:
        self._show_dialog_safe(self.task_options_dialog)


    def close_task_options_dialog(self, _event: Any = None) -> None:
        self.page.pop_dialog()


    def _refresh_task_options_button(self) -> None:
        """单任务模式开启时点亮按钮，避免选项收进弹窗后用户忘记自己处于该模式。"""
        active = bool(getattr(self, "single_task_mode", False))
        if not hasattr(self, "task_options_button"):
            return
        self.task_options_button.icon_color = COLORS["warning"] if active else COLORS["muted"]
        self.task_options_button.tooltip = "更多任务选项（单任务模式已开启）" if active else "更多任务选项"

    def open_schedule_dialog(self, _event: Any = None) -> None:
        now = datetime.now().astimezone()
        if self._scheduled_run_at is not None:
            draft = self._scheduled_run_at
            self.schedule_mode_selector.selected = [self._scheduled_run_mode]
        else:
            draft = now + timedelta(minutes=1)
            self.schedule_mode_selector.selected = [self.task_mode]
        self.schedule_hour_field.value = draft.strftime("%H")
        self.schedule_minute_field.value = draft.strftime("%M")
        self.cancel_schedule_button.visible = self._scheduled_run_at is not None
        self._refresh_schedule_preview(now)
        self._show_dialog_safe(self.schedule_dialog)


    def close_schedule_dialog(self, _event: Any = None) -> None:
        self.page.pop_dialog()


    def _schedule_draft_at(self, now: datetime) -> datetime:
        return parse_one_shot_run_at(
            self.schedule_hour_field.value or "",
            self.schedule_minute_field.value or "",
            now,
        )


    def _refresh_schedule_preview(self, now: datetime) -> None:
        if not self.schedule_hour_field.value or not self.schedule_minute_field.value:
            self.schedule_message.value = "填好小时和分钟后显示运行时间"
            self.schedule_message.color = COLORS["muted"]
            return
        try:
            draft = self._schedule_draft_at(now)
        except ValueError as exc:
            self.schedule_message.value = str(exc)
            self.schedule_message.color = COLORS["error"]
            return
        day = "今天" if draft.date() == now.date() else "明天"
        saved = (
            draft == self._scheduled_run_at
            and self._scheduled_run_mode in self.schedule_mode_selector.selected
        )
        prefix = "已预约" if saved else "预计"
        self.schedule_message.value = f"{prefix} {day} {draft:%H:%M} 运行"
        self.schedule_message.color = COLORS["text"]


    def _on_schedule_draft_changed(self, _event: Any = None) -> None:
        self._refresh_schedule_preview(datetime.now().astimezone())
        self._safe_update()


    def _fill_schedule_at_six(self, _event: Any = None) -> None:
        self.schedule_hour_field.value = "18"
        self.schedule_minute_field.value = "00"
        self._on_schedule_draft_changed()


    def save_schedule(self, _event: Any = None) -> None:
        try:
            scheduled_at = self._schedule_draft_at(datetime.now().astimezone())
        except ValueError as exc:
            self.schedule_message.value = str(exc)
            self.schedule_message.color = COLORS["error"]
            self._safe_update()
            return
        selected_modes = list(self.schedule_mode_selector.selected)
        self._scheduled_run_mode = (
            selected_modes[0] if selected_modes else controller.DAILY_MODE
        )
        self._scheduled_run_at = scheduled_at
        self._refresh_schedule_summary()
        self.close_schedule_dialog()
        self.append_log("INFO", self._schedule_summary_text())
        self._safe_update()


    def _schedule_summary_text(self) -> str:
        scheduled_at = self._scheduled_run_at
        if scheduled_at is None:
            return "还没有预约"
        mode = (
            "周常"
            if self._scheduled_run_mode == controller.WEEKLY_MODE
            else "日常"
        )
        return f"已预约 {scheduled_at.month} 月 {scheduled_at.day} 日 {scheduled_at:%H:%M} 运行{mode}任务"


    def _refresh_schedule_summary(self) -> None:
        if self._scheduled_run_at is not None:
            self.schedule_button.bgcolor = COLORS["active_bg"]
            self.schedule_button.icon_color = COLORS["active"]
            self.schedule_button.tooltip = self._schedule_summary_text()
        else:
            self.schedule_button.bgcolor = None
            self.schedule_button.icon_color = COLORS["muted"]
            self.schedule_button.tooltip = "预约日常或周常"


    def cancel_schedule(self, _event: Any = None) -> None:
        had_schedule = self._scheduled_run_at is not None
        self._scheduled_run_at = None
        self._refresh_schedule_summary()
        self.close_schedule_dialog()
        if had_schedule:
            self.append_log("INFO", "已取消预约")
        self._safe_update()


    async def _schedule_pump(self) -> None:
        """刷新任务开放状态，并在预约时间到达时尝试启动任务。"""
        await asyncio.sleep(1)
        while True:
            try:
                now = datetime.now().astimezone()
                availability = _task_availability(now)
                if (
                    getattr(self, "task_mode", None) == controller.DAILY_MODE
                    and not self.running
                    and getattr(self, "_last_task_availability", None) is not None
                    and availability != self._last_task_availability
                ):
                    self._last_task_availability = availability
                    self.refresh_cards()
                scheduled_at = self._scheduled_run_at
                if scheduled_at is None or now < scheduled_at:
                    await asyncio.sleep(5)
                    continue

                schedule_mode = self._scheduled_run_mode
                # 预约到点后清除，避免任务忙碌时重复触发。
                self._scheduled_run_at = None
                self._refresh_schedule_summary()

                if self.running or self.tool_running:
                    self.append_log("WARN", "到点时有其他任务在运行，本次预约已取消")
                    self._safe_update()
                    await asyncio.sleep(5)
                    continue

                self._set_single_task_mode(
                    False,
                    update=False,
                    log=False,
                    refresh_cards=False,
                )
                self.task_mode = schedule_mode
                self.task_mode_selector.selected = [schedule_mode]
                self.refresh_cards(update=False)
                mode_label = "周常" if schedule_mode == controller.WEEKLY_MODE else "日常"
                self.append_log("INFO", f"预约时间到了，正在启动{mode_label}任务")
                self.start_run(single_task=False)
            except asyncio.CancelledError:
                return
            except Exception as exc:
                self._report_ui_exception("预约运行", exc)
                self.append_log("ERROR", f"处理预约时出错（{exc}）")
            await asyncio.sleep(5)


    def start_run(
        self,
        _event: Any = None,
        *,
        single_task: Optional[bool] = None,
    ) -> None:
        if self.running:
            return
        if single_task is False and self.single_task_mode:
            self._set_single_task_mode(False, update=False, log=False)
        if self.single_task_mode and self.single_task_name is None:
            self.append_log("WARN", "请先选择一个任务")
            return
        if self.tool_running:
            self.append_log("ERROR", "小工具正在运行，不能同时启动一键长草")
            return
        self.refresh_mumu_instances()
        if not self.save_settings():
            self._show_section("settings")
            return
        if not self.refresh_cards():
            return
        selected_task = (
            self.single_task_name
            if single_task is not False and self.single_task_mode
            else None
        )
        if self.single_task_mode and selected_task is None:
            self.append_log("WARN", "请先选择一个任务")
            return
        self.stop_event.clear()
        self.running = True
        self.current_key = None
        self.start_button.content = "停止"
        self.start_button.icon = ft.Icons.STOP_ROUNDED
        self.start_button.bgcolor = COLORS["error_bg"]
        self.start_button.color = COLORS["error"]
        self.refresh_button.disabled = True
        self.task_mode_selector.disabled = True
        self.single_task_selector.disabled = True
        _refresh_single_task_chips(self)
        self.single_task_mode_switch.disabled = True
        self.schedule_button.disabled = True
        self._set_global_settings_disabled(True)
        self.tool_start_button.disabled = True
        self.running_badge.visible = True
        self._run_single_task_name = selected_task
        mode_label = "周常" if self.task_mode == controller.WEEKLY_MODE else "日常"
        run_label = (
            controller.TASK_LABELS[selected_task]
            if selected_task
            else mode_label
        )
        self.running_badge_text.value = (
            f"单任务运行中 · {run_label}" if selected_task else f"{run_label}任务运行中"
        )
        self.settings_message.value = ""
        self._run_badge_base = self.running_badge_text.value
        self._run_queue_total = 0
        self._run_queue_index = 0
        self.append_log("INFO", f"开始 · {run_label}")
        self._safe_update()
        self.page.run_thread(self._controller_worker)


    def request_stop(self, _event: Any = None) -> None:
        if not self.running:
            return
        self.stop_event.set()
        self.start_button.disabled = True
        self.start_button.content = "停止中"
        if self.current_key in self.cards:
            self.cards[self.current_key].set_phase("warning", "等待当前登录或任务完成")
        self.append_log("WARN", "停止中，等待当前操作结束")
        self._safe_update()


    def toggle_daily_run(self, event: Any = None) -> None:
        if self.running:
            self.request_stop(event)
        else:
            self.start_run(event)


    def _controller_worker(self) -> None:
        from module import automation

        writer = LineWriter(lambda line: self.append_log("INFO", line))
        success = False
        try:
            with redirect_stdout(writer), redirect_stderr(writer), automation.touch_session(self.settings.get("touch_method")):
                success = controller.run(
                    event_callback=self.handle_controller_event,
                    stop_event=self.stop_event,
                    runtime_settings=self.settings,
                    task_mode=self.task_mode,
                    single_task_name=self._run_single_task_name,
                )
        except Exception as exc:
            self.append_log("ERROR", f"中控未捕获异常：{exc}")
            self._report_ui_exception("中控后台线程", exc)
        finally:
            writer.flush()
            self.ui_queue.put(
                (
                    "worker_finished",
                    {
                        "success": success,
                        "stopped": self.stop_event.is_set(),
                    },
                )
            )


    def _apply_worker_finished(
        self,
        success: bool,
        stopped: bool,
    ) -> None:
        """在 UI 事件循环中收尾，避免工作线程跨线程修改控件。"""
        self.running = False
        self.start_button.disabled = False
        self.start_button.content = "开始"
        self.start_button.icon = ft.Icons.PLAY_ARROW_ROUNDED
        self.start_button.bgcolor = COLORS["active"]
        self.start_button.color = COLORS["on_active"]
        self.refresh_button.disabled = False
        if hasattr(self, "task_mode_selector"):
            self.task_mode_selector.disabled = False
        if hasattr(self, "single_task_selector"):
            self.single_task_selector.disabled = False
            _refresh_single_task_chips(self)
        if hasattr(self, "single_task_mode_switch"):
            self.single_task_mode_switch.disabled = False
        self.start_button.disabled = getattr(self, "single_task_mode", False) and not getattr(
            self, "single_task_name", None
        )
        if hasattr(self, "schedule_button"):
            self.schedule_button.disabled = False
        self._set_global_settings_disabled(False)
        self.tool_start_button.disabled = False
        self.running_badge.visible = False
        # 无论成功、停止还是失败，都从持久化状态重建卡片。失败事件会
        # 临时修改任务图标和卡片边框；若不重建，这些运行态控件会一直
        # 残留，后续刷新布局时看起来像错位或卡住。
        self.current_key = None
        self.refresh_cards(update=False)
        if stopped:
            self._append_log_now("WARN", "已停止")
        elif success:
            self._append_log_now("SUCCESS", "本轮结束")
        else:
            self._append_log_now("ERROR", "本轮执行失败")


    def _on_running_badge_click(self, _event: Any = None) -> None:
        """点击运行徽标，回到正在运行的页面查看日志。"""
        self._show_section("daily" if self.running else "tools")


    def handle_controller_event(self, event: dict[str, Any]) -> None:
        """中控回调在工作线程执行，只负责将状态事件入队。"""
        self.ui_queue.put(("controller_event", event))


    def _apply_controller_event(self, event: dict[str, Any]) -> None:
        event_type = event.get("type")
        account = event.get("account")
        system = event.get("system")
        key = (account, system) if account and system else None
        card = self.cards.get(key) if key else None

        if event_type == "queue_built":
            queue = event.get("queue", [])
            self._run_queue_total = len(queue)
            _update_running_summary(self)
            self._append_log_now("INFO", f"待执行 · {len(queue)} 组" if queue else "暂无待办")
        elif event_type == "account_started" and card is not None:
            self.current_key = key
            self._run_queue_index = getattr(self, "_run_queue_index", 0) + 1
            _update_running_summary(self, str(account))
            card.set_phase("active", "正在切换账号")
        elif event_type == "account_phase" and card is not None:
            card.set_phase("active", "正在登录游戏")
        elif event_type == "task_started" and card is not None:
            task_name = event["task"]
            run_index = event.get("run_index", 1)
            run_count = event.get("run_count", 1)
            detail = "正在执行"
            if task_name == controller.COOP_REWARD_TASK:
                battle_index = event.get("battle_index", run_index)
                battle_target = event.get("battle_target", run_count)
                detail = f"第 {battle_index}/{battle_target} 场"
            elif task_name == controller.CONSIGNMENT_HOUSE_TASK and len(card.weekly_results) > 1:
                region = event.get("region", controller.SAME_REGION)
                detail = f"{controller.REGION_STATE_KEYS[region]} · {detail}"
            elif run_count > 1:
                detail += f" · {run_index}/{run_count}"
            card.task_views[task_name].set_status("active", detail)
            if task_name in {controller.BOUNTY_TASK, controller.MERCHANT_TASK}:
                card.task_views[task_name].set_highlight(False)
            card.set_phase("active", f"正在执行：{controller.TASK_LABELS[task_name]}")
            _update_running_summary(self, f"{account} · {controller.TASK_LABELS[task_name]}")
        elif event_type == "task_battle_progress" and card is not None:
            task_name = event.get("task")
            if task_name in card.task_views:
                completed = int(event.get("completed", 0))
                target = int(event.get("target", 0))
                card.task_views[task_name].set_status(
                    "active",
                    (
                        f"{completed}/{target} 场"
                        if task_name == controller.COOP_REWARD_TASK
                        else f"进度 · {completed}/{target} 场"
                    ),
                )
        elif event_type == "task_completed" and card is not None:
            task_name = event["task"]
            if task_name == controller.MERCHANT_TASK:
                card.set_merchant_result(
                    event.get("region", controller.SAME_REGION), event.get("result"), event.get("special_shards", ()),
                    event.get("refresh_state"),
                )
            elif task_name == controller.CONSIGNMENT_HOUSE_TASK:
                card.set_weekly_result(event.get("region", controller.SAME_REGION), event["result"])
            else:
                warning = event.get("warning")
                result_detail = event.get("detail") if task_name == controller.BOUNTY_TASK else None
                card.task_views[task_name].set_status(
                    "warning" if warning else "done",
                    warning or result_detail or "已完成",
                )
            if task_name == controller.BOUNTY_TASK:
                bounty_style = BOUNTY_HIGHLIGHT_STYLES.get(event.get("result"))
                card.task_views[task_name].set_highlight(
                    bounty_style is not None,
                    bounty_style or "default",
                )
            card.refresh_overall()
        elif event_type == "error":
            message = str(event.get("message", "未知错误"))
            if card is not None:
                task_name = event.get("task")
                if task_name in card.task_views:
                    card.task_views[task_name].set_status("error", message)
                    location = controller.TASK_LABELS[task_name]
                else:
                    location = {
                        "startup_recovery": "启动界面恢复",
                        "select_account": "切换账号",
                        "sign_in": "登录",
                        "load_modules": "加载任务模块",
                    }.get(event.get("phase"), "中控")
                card.set_phase("error", f"卡在：{location}")
            self._append_log_now("ERROR", message)
        elif event_type == "controller_stopped" and card is not None:
            card.set_phase("warning", "已安全停止")
        self._apply_task_visibility()
        self._refresh_task_summary()
