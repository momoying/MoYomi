"""UI 日志、事件队列和安全刷新。"""

from __future__ import annotations

import asyncio
import importlib.util
import queue
import re
import sys
import threading
import traceback
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Optional

import flet as ft

import main as controller
from module.appearance import DEFAULT_ACCENT, extract_monet_palette
from module.notifications import clear_project_sendkey, get_serverchan_sendkey, set_project_sendkey
from ui_app.constants import *
from ui_app.settings_store import *
from ui_app.components import *


LOG_TEXT_SIZE = 14

# 队列和收尾由页面事件展示，命令行的同义提示无需再显示一次。
_DAILY_EVENT_ECHOES = {
    "待执行队列：", "待执行周常队列：",
    "当前没有到期任务，无需登录任何账号", "当前没有到期周常任务，无需登录任何账号",
    "Daily 中控已安全停止", "周常中控已安全停止",
    "全部账号与系统的到期任务已处理完成", "全部账号与系统的到期周常任务已处理完成",
}
_DAILY_PREFIX = re.compile(
    r"^(?:(\d{2}:\d{2}:\d{2}) )?\[(INFO|WARN|ERROR|SUCCESS|VISION|ACTION|DEBUG)\] "
)


class UiRuntimeMixin:
    def _safe_update(self) -> None:
        try:
            self.page.update()
        except Exception as exc:
            self._report_ui_exception("刷新页面", exc)


    def _show_dialog_safe(self, dialog: Any) -> None:
        """幂等打开弹窗，避免快速连点或关闭回调未完成时触发 Flet 的 Dialog is already opened。"""
        dialogs = getattr(getattr(self.page, "_dialogs", None), "controls", None)
        if dialogs is not None and dialog in dialogs:
            if not getattr(dialog, "open", False):
                dialog.open = True
                self._safe_update()
            return
        try:
            self.page.show_dialog(dialog)
        except RuntimeError as exc:
            if "already opened" not in str(exc).lower():
                raise


    def _report_ui_exception(self, context: str, exc: BaseException) -> None:
        """将 UI 无法展示的异常回退到启动控制台，并抑制重复刷屏。"""
        signature = (context, type(exc).__name__, str(exc))
        reported = getattr(self, "_reported_ui_errors", None)
        if reported is None:
            reported = set()
            self._reported_ui_errors = reported
        if signature in reported:
            return
        if len(reported) >= 100:
            reported.clear()
        reported.add(signature)

        stream = sys.__stderr__ or sys.stderr
        if stream is None:
            return
        try:
            timestamp = datetime.now().strftime("%H:%M:%S")
            stream.write(
                f"{timestamp} [ERROR] [UI/{context}] "
                f"{type(exc).__name__}: {exc}\n"
            )
            traceback.print_exception(
                type(exc),
                exc,
                exc.__traceback__,
                file=stream,
            )
            stream.flush()
        except Exception:
            # 控制台可能已随窗口关闭；异常上报本身不能影响 UI 工作线程。
            return


    def _append_ui_event_error(self, event_type: str, exc: BaseException) -> None:
        """尽量在 UI 内显示事件异常；失败时仍保留控制台 traceback。"""
        self._report_ui_exception(f"处理事件 {event_type}", exc)
        try:
            self._append_log_now(
                "ERROR",
                f"UI 事件处理失败（{event_type}）："
                f"{type(exc).__name__}: {exc}",
            )
        except Exception as render_exc:
            self._report_ui_exception("显示 UI 异常", render_exc)


    def append_log(self, level: str, message: str) -> None:
        """任意线程只入队，不直接修改 Flet 控件。"""
        if not message.strip():
            return
        self.ui_queue.put(("log", (level, message)))


    def _append_log_now(self, level: str, message: str) -> None:
        """仅由页面事件循环调用。"""
        message = message.strip()
        timestamp = datetime.now().strftime("%H:%M:%S")
        prefix = _DAILY_PREFIX.match(message)
        if prefix:
            timestamp = prefix.group(1) or timestamp
            level = prefix.group(2)
            message = message[prefix.end():].removeprefix("[UI] ").removeprefix("[中控]").strip()
        elif "[ERROR]" in message:
            level = "ERROR"
        if not message or (level == "INFO" and message in _DAILY_EVENT_ECHOES):
            return
        if level == "INFO":
            if message.startswith("===== ") and message.endswith(" ====="):
                message = message[6:-6]
            elif "完成时间已写入: " in message:
                task, _, _ = message.partition("完成时间已写入: ")
                if task in controller.TASK_LABELS.values():
                    level, message = "SUCCESS", f"{task} · 已完成"
            elif message.startswith("["):
                # 已有任务名的行只保留一次名称，保留区服、数量和异常上下文。
                source, sep, body = message.partition("] ")
                task = source[1:].split("/", 1)[0]
                if sep and task in controller.TASK_LABELS.values():
                    if body.startswith(f"开始{task}任务"):
                        extra = re.sub(r"，截图间隔 [\d.]+ 秒$", "", body[len(task) + 4:])
                        message = f"[{task}] 开始{extra}"
                    elif body == f"{task}任务完成，已返回庭院":
                        message = f"[{task}] 已返回庭院"
        color = {
            "INFO": COLORS["text"],
            "ERROR": COLORS["error"],
            "WARN": COLORS["warning"],
            "SUCCESS": COLORS["done"],
            "VISION": COLORS["active"],
            "ACTION": COLORS["done"],
        }.get(level, COLORS["muted"])
        marker = {"WARN": "提醒 · ", "ERROR": "错误 · ", "DEBUG": "[DEBUG] "}.get(level, "")
        rendered = f"{timestamp} {marker}{message}"
        log_sequence = getattr(self, "daily_log_sequence", 0) + 1
        self.daily_log_sequence = log_sequence
        self.log_view.controls.append(
            ft.Text(
                rendered,
                key=f"daily-log-{log_sequence}",
                size=LOG_TEXT_SIZE,
                color=color,
                selectable=True,
            )
        )
        maximum = int(self.settings.get("log_max_lines", 300))
        if len(self.log_view.controls) > maximum:
            del self.log_view.controls[: len(self.log_view.controls) - maximum]


    def append_tool_log(self, level: str, message: str) -> None:
        if message.strip():
            self.ui_queue.put(("tool_log", (level, message)))


    def _append_tool_log_now(
        self, level: str, message: str, *, view: ft.ListView | None = None, source: str = "小工具",
    ) -> None:
        standardized = re.match(
            r"^\d{2}:\d{2}:\d{2} \[(INFO|WARN|ERROR|SUCCESS|VISION|ACTION|DEBUG)\] ",
            message,
        )
        if standardized:
            level = standardized.group(1)
        else:
            inline_level = re.match(
                r"^\[(INFO|WARN|ERROR|SUCCESS|VISION|ACTION|DEBUG)\]\s*(.*)$",
                message,
                flags=re.DOTALL,
            )
            if inline_level:
                level = inline_level.group(1)
                message = inline_level.group(2)
            elif "[ERROR]" in message:
                level = "ERROR"
        color = {
            "INFO": COLORS["text"],
            "ERROR": COLORS["error"],
            "WARN": COLORS["warning"],
            "SUCCESS": COLORS["done"],
            "VISION": COLORS["active"],
            "ACTION": COLORS["done"],
        }.get(level, COLORS["muted"])
        rendered = message
        # 统一对齐到秒，保证同一秒内的普通提示与带时间戳日志严格按入队序号排列。
        logged_at = datetime.now().replace(microsecond=0)
        if not standardized:
            timestamp = logged_at.strftime("%H:%M:%S")
            rendered = f"{timestamp} [{level}] [{source}] {message}"
        else:
            parsed_time = datetime.strptime(message[:8], "%H:%M:%S").time()
            logged_at = datetime.combine(logged_at.date(), parsed_time)
            now = datetime.now().replace(microsecond=0)
            if logged_at - now > timedelta(hours=12):
                logged_at -= timedelta(days=1)
            elif now - logged_at > timedelta(hours=12):
                logged_at += timedelta(days=1)

        self.tool_log_sequence += 1
        control = ft.Text(
            rendered,
            key=f"tool-log-{self.tool_log_sequence}",
            size=LOG_TEXT_SIZE,
            color=color,
            selectable=True,
        )
        control.data = (logged_at.timestamp(), self.tool_log_sequence)
        controls = (self.tool_log_view if view is None else view).controls
        controls.append(control)
        controls.sort(
            key=lambda item: item.data
            if isinstance(item.data, tuple)
            else (float("inf"), 0)
        )
        maximum = int(self.settings.get("log_max_lines", 300))
        if len(controls) > maximum:
            del controls[: len(controls) - maximum]


    async def _ui_update_pump(self) -> None:
        """在 Flet 页面事件循环中消费日志/状态，避免工作线程直接刷 UI。"""
        while True:
            try:
                changed = False
                # 限制单次处理量，避免大量 OCR 输出时卡住页面循环。
                for _ in range(100):
                    try:
                        event_type, payload = self.ui_queue.get_nowait()
                    except queue.Empty:
                        break

                    changed = True
                    try:
                        if event_type == "log":
                            level, message = payload
                            self._append_log_now(level, message)
                        elif event_type == "tool_log":
                            level, message = payload
                            self._append_tool_log_now(level, message)
                        elif event_type == "duel_progress":
                            self._apply_duel_progress(*payload)
                        elif event_type == "rokudo":
                            if payload[0] == "page" and not self.rokudo.stopping:
                                self.tool_start_button.content = "停止"
                            self.rokudo.event(*payload)
                        elif event_type == "controller_event":
                            self._apply_controller_event(payload)
                        elif event_type == "worker_finished":
                            self._apply_worker_finished(**payload)
                        elif event_type == "tool_finished":
                            self._apply_tool_finished(**payload)
                        elif event_type == "tool_capture_finished":
                            self._apply_tool_capture_finished(*payload)
                        elif event_type == "secret_attempts":
                            self._apply_secret_attempts(payload)
                        elif event_type == "super_oni_progress":
                            self._apply_super_oni_progress(payload)
                        elif event_type == "super_oni_result":
                            self._apply_super_oni_result(payload)
                        elif event_type == "super_oni_finished":
                            self._apply_super_oni_finished(**payload)
                        elif event_type == "update_progress":
                            self._apply_update_progress(payload)
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        # 单条坏事件不能终止整个日志泵；继续处理后续日志。
                        self._append_ui_event_error(str(event_type), exc)

                tick = hasattr(self, "rokudo") and self.rokudo.tick()
                if changed or (tick and getattr(self, "active_section", None) == "tools"):
                    try:
                        if changed:
                            self.page.update()
                        else:
                            self.page.update(self.rokudo.options)
                    except Exception as exc:
                        # 会话短暂断开或控件刷新失败时保留消费循环。
                        self._report_ui_exception("刷新日志面板", exc)
                await asyncio.sleep(0.05)
            except asyncio.CancelledError:
                return
            except Exception as exc:
                # 兜住循环自身的意外错误，避免日志通道永久静默。
                self._report_ui_exception("日志刷新循环", exc)
                await asyncio.sleep(0.1)


    async def _startup_ocr_warmup(self) -> None:
        """在后台线程静默预热 RapidOCR；ONNX Runtime 释放 GIL，初始化不会卡顿界面。"""
        from module.ocr import warmup_ocr

        await asyncio.sleep(2.5)
        await asyncio.to_thread(warmup_ocr)
