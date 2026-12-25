"""周常任务调度流程。"""

from __future__ import annotations

import json
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from controller.constants import *
from controller.runtime import _emit_event, print
from controller.scheduler import build_weekly_work_queue
from controller.state_store import *
from controller.task_services import (
    _services_from_runtime_settings,
)
from controller.types import ControllerServices, EventCallback
from module.diagnostics import capture_error_screenshot
from controller.game_recovery import login_item, prepare_login


def run_weekly(
    status_path: Path = STATUS_PATH,
    weekly_status_path: Path = WEEKLY_STATUS_PATH,
    services: Optional[ControllerServices] = None,
    now_provider: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    event_callback: Optional[EventCallback] = None,
    stop_event: Any = None,
    runtime_settings: Optional[dict[str, Any]] = None,
    single_task_name: Optional[str] = None,
) -> bool:
    """执行到期寄售屋周常，并在购买或确认已购买后返回庭院。"""
    if single_task_name not in (None, CONSIGNMENT_HOUSE_TASK):
        raise ValueError(f"不支持的周常任务: {single_task_name}")
    try:
        daily_state, daily_migrated = load_state(status_path)
        if daily_migrated:
            save_state(daily_state, status_path)
        weekly_state, weekly_migrated = load_weekly_state(
            weekly_status_path,
            daily_state,
        )
        if weekly_migrated or not Path(weekly_status_path).is_file():
            save_weekly_state(weekly_state, weekly_status_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"[ERROR] 无法加载周常状态: {exc}")
        _emit_event(event_callback, "error", phase="load_state", message=str(exc))
        return False

    queue_time = now_provider()
    work_queue = build_weekly_work_queue(daily_state, weekly_state, queue_time)
    _emit_event(
        event_callback,
        "queue_built",
        queue=work_queue,
        created_at=queue_time,
        task_mode=WEEKLY_MODE,
    )
    if not work_queue:
        print("当前没有到期周常任务，无需登录任何账号")
        _emit_event(event_callback, "controller_completed", empty=True)
        return True

    print("待执行周常队列：")
    for index, item in enumerate(work_queue, start=1):
        print(f"  {index}. {item.account_name} / {item.system} / {REGION_LABELS[item.region]}: 寄售屋")

    try:
        services = services or _services_from_runtime_settings(runtime_settings)
    except (OSError, ImportError) as exc:
        print(f"[ERROR] 无法加载 Weekly 任务模块: {exc}")
        _emit_event(event_callback, "error", phase="load_modules", message=str(exc))
        return False

    if not prepare_login(services, work_queue[0], stop_event, event_callback, capture_error_screenshot):
        return False

    previous_account: Optional[str] = None
    pending = deque(work_queue)
    while pending:
        if stop_event is not None and stop_event.is_set():
            print("周常中控已安全停止")
            _emit_event(event_callback, "controller_stopped")
            return False

        item = pending.popleft()
        account_name = item.account_name
        system = item.system
        region = item.region
        next_item = pending[0] if pending else None
        prefer_current = (
            services.sign_in_preferred is not None
            and next_item is not None
            and (next_item.account_name, next_item.system) == (account_name, system)
            and next_item.region != region
        )
        _emit_event(
            event_callback,
            "account_started",
            account=account_name,
            system=system,
            region=None if prefer_current else region,
            phase="select_account",
        )
        actual_region = login_item(
            services, item, previous_account, stop_event, event_callback, capture_error_screenshot,
            alternate=next_item.region if prefer_current else None,
        )
        if actual_region is None:
            return False
        if actual_region != region:
            item, pending[0] = next_item, item
            region = item.region

        # 日常与周常复用同一套失败留图、恢复及重试策略。
        from controller.daily_runner import _execute_task

        outcome = _execute_task(
            item.tasks[0], item, daily_state, status_path, services,
            now_provider, event_callback, stop_event,
        )
        if outcome is None:
            return False

        completed_at = now_provider().astimezone().isoformat(timespec="seconds")
        result = outcome.result
        record = weekly_task_record(weekly_state, account_name, system, region)
        record["completed_at"] = completed_at
        record["result"] = result
        save_weekly_state(weekly_state, weekly_status_path)
        detail = (
            "本周购买完成"
            if result == CONSIGNMENT_PURCHASED
            else "本周已购买"
        )
        _emit_event(
            event_callback,
            "task_completed",
            account=account_name,
            system=system,
            region=region,
            task=CONSIGNMENT_HOUSE_TASK,
            timestamp=completed_at,
            detail=detail,
            result=result,
        )
        if stop_event is not None and stop_event.is_set():
            _emit_event(event_callback, "controller_stopped")
            return False
        previous_account = account_name

    print("\n全部账号与系统的到期周常任务已处理完成")
    _emit_event(event_callback, "controller_completed", empty=False)
    return True
