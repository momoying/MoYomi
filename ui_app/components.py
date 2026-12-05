"""UI 可复用视图组件。"""

from __future__ import annotations

import io
from datetime import datetime
from typing import Any, Callable, Optional

import flet as ft

import main as controller
from ui_app.constants import *


MERCHANT_REGION_SUFFIX = {controller.SAME_REGION: "同", controller.CROSS_REGION: "跨"}


class LineWriter(io.TextIOBase):
    """Convert controller/task print output into UI log lines."""

    def __init__(self, callback: Callable[[str], None]) -> None:
        self.callback = callback
        self.buffer = ""

    def writable(self) -> bool:
        return True

    def write(self, value: str) -> int:
        self.buffer += str(value).replace("\r\n", "\n").replace("\r", "\n")
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            if line.strip():
                self.callback(line.rstrip())
        return len(value)

    def flush(self) -> None:
        if self.buffer.strip():
            self.callback(self.buffer.rstrip())
        self.buffer = ""


class AccountCardView:
    def __init__(
        self,
        account: str,
        system: str,
        system_state: dict[str, Any],
        now: datetime,
        task_mode: str = controller.DAILY_MODE,
        single_task_name: Optional[str] = None,
        on_detection_open: Optional[Callable[[str, str, str], None]] = None,
        cross_region_weekly_record: Optional[dict[str, Any]] = None,
    ) -> None:
        self.account = account
        self.system = system
        self.task_mode = task_mode
        self.status = "pending"
        self.status_text = ft.Text(size=11, color=COLORS["muted"])
        self.task_views: dict[str, TaskStatusView] = {}
        self.merchant_regions: tuple[str, ...] = ()
        self.merchant_results: dict[str, str | None] = {}
        self.weekly_results: dict[str, str | None] = {}

        task_order = (
            (single_task_name,)
            if single_task_name is not None
            else (
                WEEKLY_UI_TASK_ORDER
                if task_mode == controller.WEEKLY_MODE
                else UI_TASK_ORDER
            )
        )
        for task_name in task_order:
            if task_mode == controller.WEEKLY_MODE:
                record = system_state[controller.CONSIGNMENT_HOUSE_TASK]
                records = {controller.SAME_REGION: record}
                if cross_region_weekly_record is not None:
                    records[controller.CROSS_REGION] = cross_region_weekly_record
                self.weekly_results = {
                    region: None if controller.weekly_consignment_is_due(record, now) else record.get("result")
                    for region, record in records.items()
                }
                enabled = True
                due_count = sum(result is None for result in self.weekly_results.values())
                available = True
            else:
                enabled = controller.combined_task_is_enabled(system_state, task_name)
                due_count = (
                    controller.combined_task_runs_due(task_name, system_state, now)
                    if enabled
                    else 0
                )
                available = controller.task_is_available(task_name, now)
            completed_detail = None
            completed_warning = None
            if task_name == controller.BOUNTY_TASK:
                completed_detail = controller.combined_bounty_detail(system_state)
            elif task_name == controller.MERCHANT_TASK and available:
                regions = []
                if controller.task_is_enabled(system_state, task_name):
                    regions.append(controller.SAME_REGION)
                if (controller.cross_region_is_enabled(system_state)
                        and controller.cross_region_task_is_enabled(system_state, task_name)):
                    regions.append(controller.CROSS_REGION)
                self.merchant_regions = tuple(regions)
                self.merchant_results = {
                    region: controller.task_record_result(system_state, task_name, region)
                    for region in regions
                    if not controller.task_is_due(task_name, system_state, now, region=region)
                }
            elif task_name == controller.HEART_TEAM_TASK:
                role = controller.heart_team_role(system_state)
                role_label = controller.HEART_TEAM_ROLE_DETAILS.get(
                    role,
                    "身份未配置",
                )
                completed_detail = (
                    f"{role_label} · "
                    + (
                        "本轮补存已完成"
                        if role == "member"
                        else "今日战斗已完成"
                    )
                )
                if role == "member":
                    completed_warning = system_state[task_name].get("reserve_warning")
                    if completed_warning:
                        completed_detail = completed_warning
            task_view = TaskStatusView(
                task_name,
                due_count,
                completed_detail=completed_detail,
                available=available,
                enabled=enabled,
                on_secondary_tap=(
                    (lambda name=task_name: on_detection_open(self.account, self.system, name))
                    if task_mode == controller.DAILY_MODE
                    and on_detection_open
                    and task_name in {controller.BOUNTY_TASK, controller.MERCHANT_TASK}
                    and enabled
                    and available
                    else None
                ),
            )
            if task_name == controller.COOP_REWARD_TASK and task_view.status == "pending":
                completed, target = controller.battle_progress(system_state, task_name, now)
                task_view.set_status(
                    "pending",
                    f"待打 {target - completed} 场" if target else "待挑战",
                )
            if task_view.status == "done" and completed_warning:
                task_view.set_status("warning", completed_warning)
            if task_name == controller.BOUNTY_TASK:
                bounty_style = BOUNTY_HIGHLIGHT_STYLES.get(
                    controller.combined_bounty_highlight_result(system_state)
                )
                task_view.set_highlight(
                    due_count == 0 and bounty_style is not None,
                    bounty_style or "default",
                )
            self.task_views[task_name] = task_view
            if task_name == controller.MERCHANT_TASK and self.merchant_results:
                self._refresh_merchant_result()
            if task_name == controller.CONSIGNMENT_HOUSE_TASK:
                self._refresh_weekly_result()

        system_icon = (
            ft.Icons.PHONE_IPHONE_ROUNDED
            if system == "IOS"
            else ft.Icons.ANDROID_ROUNDED
        )
        system_color = "#A78BFA" if system == "IOS" else "#65D68A"
        system_badge = ft.Container(
            bgcolor=f"{system_color}22",
            border=ft.Border.all(1, f"{system_color}66"),
            border_radius=999,
            padding=ft.Padding.symmetric(horizontal=9, vertical=4),
            content=ft.Row(
                [
                    ft.Icon(system_icon, color=system_color, size=14),
                    ft.Text(
                        system,
                        color=system_color,
                        size=11,
                        weight=ft.FontWeight.BOLD,
                    ),
                ],
                spacing=5,
                tight=True,
            ),
        )
        self.task_grid = ft.ResponsiveRow(
            [self.task_views[name].control for name in task_order],
            columns=12,
            spacing=8,
            run_spacing=8,
        )
        for control in self.task_grid.controls:
            control.col = (
                12
                if task_mode == controller.WEEKLY_MODE or single_task_name is not None
                else 6
            )
        self.task_divider = ft.Divider(height=4, color="transparent")

        self.control = ft.Container(
            col={"xs": 12, "sm": 6, "md": 4},
            bgcolor=COLORS["panel_alt"],
            border_radius=16,
            padding=14,
            border=ft.Border.all(1, COLORS["border"]),
            content=ft.Column(
                [
                    ft.Row(
                        [
                            ft.Column(
                                [
                                    ft.Text(
                                        account,
                                        size=14,
                                        weight=ft.FontWeight.BOLD,
                                        color=COLORS["text"],
                                        overflow=ft.TextOverflow.ELLIPSIS,
                                    ),
                                    self.status_text,
                                ],
                                spacing=2,
                                expand=True,
                            ),
                            system_badge,
                        ],
                        spacing=10,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    self.task_divider,
                    self.task_grid,
                ],
                spacing=8,
            ),
        )
        self.refresh_overall()

    def important_result_labels(self) -> list[str]:
        """返回当前可见、值得用户关注的悬赏与奸商结果。"""
        if self.task_mode != controller.DAILY_MODE:
            return []
        labels = []
        bounty = self.task_views.get(controller.BOUNTY_TASK)
        if bounty is not None and bounty.control.visible and bounty.status == "done" and bounty.highlighted:
            labels.append(str(bounty.detail.value))
        merchant = self.task_views.get(controller.MERCHANT_TASK)
        if merchant is not None and merchant.control.visible:
            labels.extend(self._merchant_result_labels(important_only=True))
        return labels

    def _merchant_result_labels(self, *, important_only: bool = False) -> list[str]:
        results = {}
        for region in self.merchant_regions:
            if region in self.merchant_results:
                result = self.merchant_results[region]
                if result != "no_blue_ticket" and (not important_only or result in MERCHANT_HIGHLIGHT_STYLES):
                    results.setdefault(result, []).append(MERCHANT_REGION_SUFFIX[region])
        labels = []
        for result, suffixes in results.items():
            detail = (
                "因50蓝票跳过" if result == controller.MERCHANT_SKIPPED_RESULT
                else controller.MERCHANT_RESULT_DETAILS.get(result, "当前周期已检查")
            )
            suffix = suffixes[0] if len(suffixes) == 1 else "双"
            labels.append(f"{detail}（{suffix}）")
        return labels

    def _refresh_merchant_result(self) -> None:
        task_view = self.task_views[controller.MERCHANT_TASK]
        pending = [region for region in self.merchant_regions if region not in self.merchant_results]
        labels = [label.removeprefix("发现") for label in self._merchant_result_labels(important_only=True)]
        if not labels:
            labels = self._merchant_result_labels()
            labels.extend(f"待检测（{MERCHANT_REGION_SUFFIX[region]}）" for region in pending)
        task_view.set_status("pending" if pending else "done", "\n".join(labels) or "无蓝票")
        # 同一卡片有两个价格时，按较低价格高亮。
        style = next((style for result, style in MERCHANT_HIGHLIGHT_STYLES.items()
                      if result in self.merchant_results.values()), None)
        task_view.set_highlight(style is not None, style or "default")

    def set_merchant_result(self, region: str, result: str | None) -> None:
        if region in self.merchant_regions:
            self.merchant_results[region] = result
            self._refresh_merchant_result()

    def _refresh_weekly_result(self) -> None:
        details = []
        for region, result in self.weekly_results.items():
            if result is None:
                detail = "待执行"
            elif result == controller.CONSIGNMENT_PURCHASED:
                detail = "本周购买完成"
            else:
                detail = "本周已购买"
            if len(self.weekly_results) > 1:
                detail = f"{controller.REGION_STATE_KEYS[region]} · {detail}"
            details.append(detail)
        self.task_views[controller.CONSIGNMENT_HOUSE_TASK].set_status(
            "pending" if None in self.weekly_results.values() else "done",
            "\n".join(details),
        )

    def set_weekly_result(self, region: str, result: str) -> None:
        self.weekly_results[region] = result
        self._refresh_weekly_result()

    def set_phase(self, status: str, text: str) -> None:
        self.status = status
        self.status_text.value = text
        self.status_text.color = COLORS.get(status, COLORS["muted"])
        border_color = COLORS.get(status, COLORS["border"])
        border_width = 2 if status in {"active", "error"} else 1
        self.control.border = ft.Border.all(border_width, border_color)

    def refresh_overall(self) -> None:
        task_statuses = {view.status for view in self.task_views.values()}
        if "error" in task_statuses:
            self.set_phase("error", "执行失败")
        elif "active" in task_statuses:
            self.set_phase("active", "正在执行")
        elif "warning" in task_statuses:
            self.set_phase("warning", "已完成，部分结果需关注")
        elif task_statuses and task_statuses <= {"done"}:
            self.set_phase("done", "当前任务全部完成")
        elif task_statuses <= {"unavailable", "disabled"}:
            self.set_phase("unavailable", "当前无可执行任务")
        elif task_statuses <= {"done", "unavailable", "disabled"}:
            self.set_phase("unavailable", "当前无待执行任务")
        else:
            self.set_phase("pending", "等待进入队列")


class TaskStatusView:
    def __init__(
        self,
        task_name: str,
        due_count: int,
        completed_detail: Optional[str] = None,
        available: bool = True,
        enabled: bool = True,
        on_secondary_tap: Optional[Callable[[], None]] = None,
    ) -> None:
        self.task_name = task_name
        self.status = (
            "disabled"
            if not enabled
            else ("unavailable" if not available else ("pending" if due_count else "done"))
        )
        self.highlighted = False
        self.highlight_style = "default"
        self.icon = ft.Icon(TASK_ICONS[task_name], size=16)
        self.title = ft.Text(
            controller.TASK_LABELS[task_name],
            size=12,
            weight=ft.FontWeight.W_600,
            color=COLORS["text"],
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        detail = "待执行" + (f" ×{due_count}" if due_count > 1 else "")
        if task_name == controller.COOP_REWARD_TASK:
            detail = "待挑战"
        if not enabled:
            detail = "已禁用"
        elif not available:
            detail = "今日未开放"
        self.detail = ft.Text(
            detail
            if (due_count or not available or not enabled)
            else (
                completed_detail
                or ("已完成" if task_name == controller.COOP_REWARD_TASK else "当前周期已完成")
            ),
            size=10,
            color=COLORS["muted"],
            max_lines=2 if task_name in {controller.MERCHANT_TASK, controller.CONSIGNMENT_HOUSE_TASK} else 1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        self.tile = ft.Container(
            padding=ft.Padding.symmetric(horizontal=9, vertical=8),
            border_radius=10,
            content=ft.Row(
                [
                    self.icon,
                    ft.Column([self.title, self.detail], spacing=1, expand=True),
                ],
                spacing=7,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )
        self.control = (
            ft.GestureDetector(
                content=self.tile,
                on_secondary_tap=lambda _event: on_secondary_tap(),
                on_long_press=lambda _event: on_secondary_tap(),
            )
            if on_secondary_tap
            else self.tile
        )
        self.set_status(self.status, self.detail.value)

    def set_status(self, status: str, detail: str) -> None:
        self.status = status
        styles = {
            "done": (ft.Icons.CHECK_CIRCLE_ROUNDED, COLORS["done"], COLORS["done_bg"]),
            "active": (ft.Icons.SYNC_ROUNDED, COLORS["active"], COLORS["active_bg"]),
            "error": (ft.Icons.ERROR_ROUNDED, COLORS["error"], COLORS["error_bg"]),
            "warning": (ft.Icons.PAUSE_CIRCLE_ROUNDED, COLORS["warning"], COLORS["warning_bg"]),
            "unavailable": (
                TASK_ICONS[self.task_name],
                "#566174",
                "#171E2A",
            ),
            "disabled": (
                ft.Icons.BLOCK_ROUNDED,
                "#566174",
                "#171E2A",
            ),
            "pending": (
                TASK_ICONS[self.task_name],
                COLORS["pending"],
                COLORS["pending_bg"],
            ),
        }
        icon, color, background = styles[status]
        self.icon.icon = icon
        self.icon.color = color
        self.title.color = (
            color
            if status in {"unavailable", "disabled"}
            else COLORS["text"]
        )
        self.detail.value = detail
        self.detail.color = color if status in {"active", "error", "warning"} else COLORS["muted"]
        show_highlight = self.highlighted and (
            status == "done" or (self.task_name == controller.MERCHANT_TASK and status == "pending")
        )
        highlight = TASK_HIGHLIGHT_STYLES[self.highlight_style]
        if show_highlight:
            self.icon.color = highlight["border"]
            self.detail.color = highlight["border"]
        self.tile.bgcolor = None if show_highlight else background
        self.tile.gradient = (
            ft.LinearGradient(
                begin=ft.Alignment.TOP_LEFT,
                end=ft.Alignment.BOTTOM_RIGHT,
                colors=list(highlight["colors"]),
            )
            if show_highlight
            else None
        )
        self.tile.border = ft.Border.all(
            highlight["width"] if show_highlight else 1,
            highlight["border"] if show_highlight else color,
        )

    def set_highlight(self, enabled: bool, style: str = "default") -> None:
        self.highlighted = enabled
        self.highlight_style = style if enabled else "default"
        self.set_status(self.status, self.detail.value)
