"""日常任务调度流程。"""

from __future__ import annotations

import json
from collections import deque
from dataclasses import replace
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, Callable, Optional

from controller.constants import *
from controller.types import ControllerServices, EventCallback, TaskResult, TaskWork, WorkItem
from controller.runtime import _emit_event, print
from controller.state_store import *
from controller.scheduler import *
from controller.task_services import (
    _invoke_task_runner,
    _run_task_recovery,
    _services_from_runtime_settings,
)
from controller.weekly_runner import run_weekly
from module.diagnostics import capture_error_screenshot
from module.merchant_plan import GOODS, rank_shelves
from module.notifications import maybe_send_detection_summary
from controller.game_recovery import login_item, prepare_login, restart_and_relogin


def run(
    status_path: Path = STATUS_PATH,
    services: Optional[ControllerServices] = None,
    now_provider: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    event_callback: Optional[EventCallback] = None,
    stop_event: Any = None,
    runtime_settings: Optional[dict[str, Any]] = None,
    task_mode: str = DAILY_MODE,
    weekly_status_path: Path = WEEKLY_STATUS_PATH,
    single_task_name: Optional[str] = None,
) -> bool:
    """按调度队列登录账号、系统和区服，并执行到期任务。"""
    if task_mode not in VALID_TASK_MODES:
        raise ValueError(f"不支持的任务模式: {task_mode}")
    if task_mode == WEEKLY_MODE:
        if single_task_name not in (None, CONSIGNMENT_HOUSE_TASK):
            raise ValueError(f"不支持的周常任务: {single_task_name}")
        return run_weekly(
            status_path=status_path,
            weekly_status_path=weekly_status_path,
            services=services,
            now_provider=now_provider,
            event_callback=event_callback,
            stop_event=stop_event,
            runtime_settings=runtime_settings,
            single_task_name=single_task_name,
        )
    if single_task_name is not None and single_task_name not in TASK_ORDER:
        raise ValueError(f"不支持的日常任务: {single_task_name}")
    try:
        state, migrated = load_state(status_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"[ERROR] 无法加载账号状态: {exc}")
        _emit_event(event_callback, "error", phase="load_state", message=str(exc))
        return False

    if migrated:
        save_state(state, status_path)
        print("账号状态 JSON 已迁移为 v7 全账号跨区状态结构")

    notification_blocked = False

    def try_detection_notification(at: datetime) -> None:
        nonlocal notification_blocked
        if notification_blocked or not (
            runtime_settings and runtime_settings.get("serverchan_enabled", False)
        ):
            return
        try:
            notification_state, _ = load_state(status_path)
        except (OSError, ValueError) as exc:
            print(f"[WARN] 无法读取推送所需的完整账号状态：{exc}")
            notification_blocked = True
            return
        result = maybe_send_detection_summary(
            notification_state,
            at,
            enabled=bool(
                runtime_settings
                and runtime_settings.get("serverchan_enabled", False)
            ),
        )
        if result.status == "sent":
            print(f"[SUCCESS] {result.message}")
        elif result.status in {"missing_key", "error", "unconfirmed"}:
            print(f"[WARN] {result.message}")
            notification_blocked = True

    queue_time = now_provider()
    work_queue = (
        build_single_task_work_queue(state, queue_time, single_task_name)
        if single_task_name is not None
        else build_work_queue(state, queue_time)
    )

    # 只追加下一座货架。每次完成后重新规划，允许刚被更低价替代的货架再次入队。
    revisited = set()

    def next_revisit():
        if single_task_name not in (None, MERCHANT_TASK) or (stop_event and stop_event.is_set()):
            return None
        now = now_provider()
        if now.date() != queue_time.date():
            return None
        plan = merchant_plan(state, now)
        if not plan.complete:
            return None
        # 回访实测可能和缓存不同。刚升为最低价的货架若再次被超越，可重新参与。
        revisited.intersection_update(plan.refreshable)
        for key in plan.refreshable:
            if key not in revisited:
                revisited.add(key)
                account, system, region = key
                print(f"奸商补刷 · {account} / {system} / {REGION_STATE_KEYS[region]}")
                return WorkItem(account, system, (TaskWork(MERCHANT_TASK, 1),), region)
        return None

    if not work_queue and (revisit := next_revisit()) is not None:
        work_queue = [revisit]
    _emit_event(
        event_callback,
        "queue_built",
        queue=work_queue,
        created_at=queue_time,
    )
    if not work_queue:
        print("当前没有到期任务，无需登录任何账号")
        try_detection_notification(now_provider())
        _emit_event(event_callback, "controller_completed", empty=True)
        return True

    print("待执行队列：")
    for index, item in enumerate(work_queue, start=1):
        task_summary = "、".join(
            TASK_LABELS[task.task_name]
            + (f"×{task.run_count}" if task.run_count > 1 else "")
            for task in item.tasks
        )
        print(
            f"  {index}. {item.account_name} / {item.system} / "
            f"{REGION_LABELS[item.region]}: {task_summary}"
        )

    try:
        services = services or _services_from_runtime_settings(runtime_settings)
    except (OSError, ImportError) as exc:
        print(f"[ERROR] 无法加载 Daily 任务模块: {exc}")
        _emit_event(event_callback, "error", phase="load_modules", message=str(exc))
        return False

    if not prepare_login(services, work_queue[0], stop_event, event_callback, capture_error_screenshot):
        return False

    previous_account: Optional[str] = None

    pending = deque(work_queue)
    while pending:
        work_item = pending.popleft()
        account_name = work_item.account_name
        system = work_item.system
        region = work_item.region
        if stop_event is not None and stop_event.is_set():
            print("Daily 中控已安全停止")
            _emit_event(event_callback, "controller_stopped")
            return False

        print(
            f"\n===== {account_name} / {system} / "
            f"{REGION_LABELS[region]} ====="
        )
        _emit_event(
            event_callback,
            "account_started",
            account=account_name,
            system=system,
            region=region,
            phase="select_account",
        )
        if login_item(services, work_item, previous_account, stop_event, event_callback,
                      capture_error_screenshot) is None:
            return False

        for task_work in work_item.tasks:
            outcome = _execute_task(
                task_work, work_item, state, status_path, services,
                now_provider, event_callback, stop_event,
            )
            if outcome is None:
                return False
            task_name = task_work.task_name
            _save_task_result(
                task_name, outcome, work_item, state, status_path,
                now_provider, event_callback,
            )
            if task_name in {BOUNTY_TASK, MERCHANT_TASK}:
                try_detection_notification(now_provider())
            if not _recover_completed_task(
                task_name, outcome, work_item, services, event_callback, stop_event,
            ):
                return False

        previous_account = account_name
        if not pending and (revisit := next_revisit()) is not None:
            pending.append(revisit)

    if single_task_name in (None, MERCHANT_TASK) and not (stop_event and stop_event.is_set()):
        plan = merchant_plan(state, now_provider())
        for kind, (price, (account, system, region)) in plan.best.items():
            print(f"奸商最低价 · {GOODS[kind]} {price} 勾玉 · {account} / {system} / {REGION_STATE_KEYS[region]}")
    print("\n全部账号与系统的到期任务已处理完成")
    try_detection_notification(now_provider())
    _emit_event(event_callback, "controller_completed", empty=False)
    return True


def _merchant_runner(runner, item, state, path, now_provider, stop_event):
    """以当次实测替换该角色的旧结果后比价，付费确认前持久化防重记录。"""
    key = item.account_name, item.system, item.region
    role = state["accounts"][item.account_name]["systems"][item.system]
    target = cross_region_task_state(role, MERCHANT_TASK) if item.region == CROSS_REGION else role
    day = now_provider().date()

    def can_pay():
        now = now_provider()
        return (
            now.date() == day and task_is_available(MERCHANT_TASK, now)
            and not (stop_event is not None and stop_event.is_set())
            and target[MERCHANT_TASK].get("refresh_attempt_date") != day.isoformat()
        )

    def should_refresh(scan):
        records = merchant_records(state, now_provider())
        if key not in records or not can_pay():
            return False
        records[key] = {
            "merchant_result": scan.value,
            "special_shards": scan.special_shards,
            "refresh_state": "available",
        }
        return key in rank_shelves(records).refreshable

    def before_confirm():
        if not can_pay():
            return False
        # 中途退出后必须重新看货架，不能沿用付款前的商品或再次付款。
        target[MERCHANT_TASK] = {
            "time": None, "merchant_result": None, "refresh_attempt_date": day.isoformat(),
        }
        save_state(state, path)
        return True

    return partial(runner, should_refresh=should_refresh, before_confirm=before_confirm)


def _execute_task(
    task_work: TaskWork,
    work_item: WorkItem,
    state: dict[str, Any],
    status_path: Path,
    services: ControllerServices,
    now_provider: Callable[[], datetime],
    event_callback: Optional[EventCallback],
    stop_event: Any,
) -> Optional[TaskResult]:
    """执行任务及失败重试，每场战斗成功后立即保存；失败或停止返回 None。"""
    account_name, system, region = work_item.account_name, work_item.system, work_item.region
    system_state = state["accounts"][account_name]["systems"][system]
    task_name = task_work.task_name
    if region == CROSS_REGION:
        system_state = cross_region_task_state(system_state, task_name)
    run_count = task_work.run_count
    label = TASK_LABELS[task_name]
    runner = services.task_runners[task_name]
    if task_name == MERCHANT_TASK:
        runner = _merchant_runner(runner, work_item, state, status_path, now_provider, stop_event)
    outcome = TaskResult(completed=False)
    progress_now = now_provider()
    coop_completed_before = 0
    coop_target = 0
    coop_reenter_next = False
    heart_completed_before = 0
    heart_progress_callback: Optional[Callable[[int, int], None]] = None
    if task_name == COOP_REWARD_TASK:
        coop_completed_before, saved_target = battle_progress(
            system_state,
            COOP_REWARD_TASK,
            progress_now,
        )
        coop_target = saved_target or (coop_completed_before + run_count)
        if coop_completed_before:
            print(
                f"协战奖励继承当前账号进度 "
                f"{coop_completed_before}/{coop_target} 场"
            )
    elif (
        task_name == HEART_TEAM_TASK
        and heart_team_role(system_state) == "leader"
    ):
        heart_completed_before, _ = battle_progress(
            system_state,
            HEART_TEAM_TASK,
            progress_now,
        )

        def save_heart_progress(completed: int, target: int) -> None:
            nonlocal heart_completed_before
            heart_completed_before = completed
            set_battle_progress(
                system_state,
                HEART_TEAM_TASK,
                now_provider(),
                completed,
                target,
            )
            save_state(state, status_path)
            print(f"同心队完成 {completed}/{target} 场")
            _emit_event(
                event_callback,
                "task_battle_progress",
                account=account_name,
                system=system,
                task=HEART_TEAM_TASK,
                completed=completed,
                target=target,
            )

        heart_progress_callback = save_heart_progress
    restart_attempted = False

    def restart_once(*, only_if_exited=False):
        nonlocal restart_attempted
        if restart_attempted:
            return False
        restart_attempted = True
        return restart_and_relogin(services, work_item, stop_event, event_callback, only_if_exited=only_if_exited)

    for run_index in range(1, run_count + 1):
        if stop_event is not None and stop_event.is_set():
            print("Daily 中控已安全停止")
            _emit_event(event_callback, "controller_stopped")
            return None
        suffix = f"（第 {run_index}/{run_count} 次）" if run_count > 1 else ""
        print(f"执行{label}{suffix}")
        _emit_event(
            event_callback,
            "task_started",
            account=account_name,
            system=system,
            region=region,
            task=task_name,
            run_index=run_index,
            run_count=run_count,
            **(
                {"battle_index": coop_completed_before + run_index, "battle_target": coop_target}
                if task_name == COOP_REWARD_TASK else {}
            ),
        )
        failure_message = ""
        coop_battle_recorded = False

        def save_coop_progress() -> None:
            nonlocal coop_battle_recorded
            if coop_battle_recorded:
                return
            completed = coop_completed_before + run_index
            set_battle_progress(system_state, COOP_REWARD_TASK, now_provider(), completed, coop_target)
            save_state(state, status_path)
            coop_battle_recorded = True
            print(f"协战奖励完成 {completed}/{coop_target} 场")
            _emit_event(
                event_callback, "task_battle_progress", account=account_name, system=system,
                task=COOP_REWARD_TASK, completed=completed, target=coop_target,
            )

        max_attempts = max(1, services.task_recovery_retries + 1)
        # 普通恢复耗尽时仍允许一次成功重登后的续跑。
        for attempt_index in range(1, max_attempts + 2):
            failure_stage = "failed"
            try:
                outcome = _invoke_task_runner(
                    task_name,
                    runner,
                    run_index,
                    run_count,
                    system_state,
                    region,
                    recovery_retry=(
                        attempt_index > 1 or coop_reenter_next
                    ),
                    completed_battles=heart_completed_before,
                    on_battle_completed=heart_progress_callback,
                    on_coop_battle_completed=save_coop_progress if task_name == COOP_REWARD_TASK else None,
                    stop_event=stop_event,
                )
                failure_stage = outcome.failure_kind or "failed"
                failure_message = f"{label}/{outcome.stage or '执行'}：{outcome.reason or '执行失败'}"
            except KeyboardInterrupt:
                raise
            except Exception as exc:
                outcome = TaskResult(completed=False, failure_kind="exception")
                failure_message = f"{label}发生异常: {exc}"
                failure_stage = "exception"

            # 只有任务或收尾失败才查询前台。确认退出后跳过庭院恢复，仍按原规则保存已结算进度。
            if ((not outcome.completed or outcome.recovery_reason is not None)
                    and outcome.failure_kind is None and services.game_exit_reason is not None
                    and not (stop_event is not None and stop_event.is_set())):
                exit_reason = services.game_exit_reason()
                if exit_reason:
                    print(f"[WARN] {exit_reason}，跳过庭院恢复")
                    outcome = replace(outcome, failure_kind="crash", reason=exit_reason)

            if (coop_battle_recorded and not outcome.completed
                    and (outcome.failure_kind != "device" or run_index == run_count)):
                outcome = replace(
                    outcome, completed=True, result=COOP_BATTLE_COMPLETED_RECOVERY_REQUIRED,
                    recovery_reason="本场协战已结算并保存，但收尾未完成",
                )
            if outcome.failure_kind in ("device", "crash") and heart_progress_callback is not None:
                completed, target = battle_progress(system_state, HEART_TEAM_TASK, now_provider())
                if target and completed >= target:
                    outcome = replace(outcome, completed=True, result=HEART_TEAM_BATTLES_COMPLETED_CLEANUP_FAILED,
                                      recovery_reason=outcome.reason)

            if not outcome.completed and (outcome.failure_kind == "cancelled" or (stop_event is not None and stop_event.is_set())):
                _emit_event(event_callback, "controller_stopped")
                return None

            if (not outcome.completed or outcome.recovery_reason is not None) and not (
                stop_event is not None and stop_event.is_set()
            ):
                capture_error_screenshot(
                    task_name,
                    outcome.stage or ("completion_cleanup_failed" if outcome.completed else failure_stage),
                    attempt=attempt_index,
                    **({"frame": outcome.frame} if outcome.frame is not None else {}),
                )

            if outcome.completed:
                if task_name == COOP_REWARD_TASK:
                    coop_reenter_next = False
                    # 兼容只返回完成结果的旧调用；新任务在收尾前已通过回调保存。
                    save_coop_progress()

                if stop_event is not None and stop_event.is_set():
                    if run_index < run_count:
                        _emit_event(event_callback, "controller_stopped")
                        return None
                    return outcome

                if (
                    task_name == COOP_REWARD_TASK
                    and outcome.recovery_reason is not None
                    and run_index < run_count
                ):
                    cleanup_recovery = (
                        services.task_completion_recoveries.get(
                            COOP_REWARD_TASK
                        )
                    )
                    if outcome.failure_kind == "crash":
                        recovered = restart_once(only_if_exited=True)
                        recovery_message = "已重开游戏并重新登录" if recovered else "游戏闪退后无法重新登录"
                    elif cleanup_recovery is None:
                        print(
                            "[ERROR] 本场协战已经完成但未配置专属退场恢复"
                        )
                        return None
                    else:
                        recovered, recovery_message = _run_task_recovery(
                            cleanup_recovery, stop_event, on_failure=restart_once,
                        )
                    if not recovered:
                        print(
                            "[ERROR] 本场协战已经完成并保存进度，但"
                            f"{recovery_message}"
                        )
                        return None
                    print(
                        f"[SUCCESS] {recovery_message}，"
                        "从庭院继续下一场协战"
                    )
                    coop_reenter_next = True
                    outcome = TaskResult(completed=True)

                if attempt_index > 1:
                    print(
                        f"[SUCCESS] {label}恢复后第 "
                        f"{attempt_index - 1} 次重试成功"
                    )
                    _emit_event(
                        event_callback,
                        "task_retried",
                        account=account_name,
                        system=system,
                        task=task_name,
                        success=True,
                    )
                break

            failure_recovery = services.task_failure_recoveries.get(
                task_name,
                services.task_timeout_recovery,
            )
            retry_available = attempt_index < max_attempts
            attempted_before = restart_attempted
            phase = "task"
            if outcome.failure_kind == "crash" or (
                failure_recovery is not None and outcome.failure_kind != "device"
            ):
                if retry_available or outcome.failure_kind == "crash":
                    phase = "task_recovery"
                    print(f"[WARN] {failure_message}，尝试恢复当前任务")
                    _emit_event(event_callback, "task_recovery_started", account=account_name,
                                system=system, task=task_name, message=failure_message)
                else:
                    print(f"[WARN] {label}已无剩余重试次数，停止前先恢复到庭院")
                if outcome.failure_kind == "crash":
                    recovered = restart_once(only_if_exited=True)
                    recovery_message = "已重开游戏并重新登录" if recovered else "游戏退出后无法恢复"
                else:
                    recovered, recovery_message = _run_task_recovery(
                        failure_recovery, stop_event,
                        on_failure=restart_once if outcome.failure_kind is None else None,
                    )
                if not recovered:
                    failure_message = f"{failure_message}；{recovery_message}"
                elif retry_available or (restart_attempted and not attempted_before):
                    print(f"[INFO] {recovery_message}，重新执行{label}")
                    _emit_event(event_callback, "task_recovered", account=account_name,
                                system=system, task=task_name, message=recovery_message)
                    continue
                else:
                    print(f"[INFO] {recovery_message}，{label}仍按失败处理")

            if stop_event is not None and stop_event.is_set():
                _emit_event(event_callback, "controller_stopped")
                return None
            print(f"[ERROR] {failure_message}，不写入完成时间")
            _emit_event(event_callback, "error", account=account_name, system=system, task=task_name,
                        phase=phase, message=failure_message, task_stage=outcome.stage)
            return None

    return replace(outcome, restart_attempted=restart_attempted)


def _save_task_result(
    task_name: str,
    outcome: TaskResult,
    work_item: WorkItem,
    state: dict[str, Any],
    status_path: Path,
    now_provider: Callable[[], datetime],
    event_callback: Optional[EventCallback],
) -> None:
    """持久化完成时间和检测结果后，再通知 UI。"""
    account_name, system, region = work_item.account_name, work_item.system, work_item.region
    system_state = state["accounts"][account_name]["systems"][system]
    label = TASK_LABELS[task_name]
    task_result = outcome.result
    timestamp = record_task_completion(
        task_name,
        system_state,
        now_provider(),
        region=region,
    )
    detail = None
    merchant_details = {}
    if task_name == BOUNTY_TASK and task_result is not None:
        set_task_record_result(
            system_state,
            BOUNTY_TASK,
            task_result,
            region=region,
        )
        detail = combined_bounty_detail(system_state)
    elif task_name == MERCHANT_TASK and task_result is not None:
        set_task_record_result(system_state, MERCHANT_TASK, task_result, region=region)
        target = cross_region_task_state(system_state, task_name) if region == CROSS_REGION else system_state
        if outcome.special_shards:
            target[MERCHANT_TASK]["special_shards"] = list(outcome.special_shards)
        else:
            target[MERCHANT_TASK].pop("special_shards", None)
        record = target[MERCHANT_TASK]
        record.pop("refresh_state", None)
        if outcome.refresh_state in ("used", "available", "uncertain"):
            record["refresh_state"] = outcome.refresh_state
            if (outcome.refresh_state == "available"
                    and record.get("refresh_attempt_date") == datetime.fromisoformat(timestamp).date().isoformat()):
                record["refresh_state"] = "uncertain"
                print("[WARN] 今日已尝试刷新但按钮仍亮，保留货架，请手动核对")
        merchant_details = {"special_shards": outcome.special_shards, "refresh_state": record.get("refresh_state")}
        detail = MERCHANT_RESULT_DETAILS[task_result]
    elif task_name == "liked" and region == CROSS_REGION:
        detail = "同区好友、跨区好友各 1 位已点赞"
    elif task_name == HEART_TEAM_TASK:
        target = cross_region_task_state(system_state, task_name) if region == CROSS_REGION else system_state
        target[HEART_TEAM_TASK]["reserve_warning"] = outcome.warning
    save_state(state, status_path)
    print(f"{label}完成时间已写入: {timestamp}")
    _emit_event(
        event_callback,
        "task_completed",
        account=account_name,
        system=system,
        region=region,
        task=task_name,
        timestamp=timestamp,
        detail=detail,
        result=(
            combined_bounty_highlight_result(system_state)
            if task_name == BOUNTY_TASK
            else task_result
        ),
        warning=outcome.warning,
        **merchant_details,
    )


def _recover_completed_task(
    task_name: str,
    outcome: TaskResult,
    work_item: WorkItem,
    services: ControllerServices,
    event_callback: Optional[EventCallback],
    stop_event: Any,
) -> bool:
    """完成状态已保存，只清理残留界面，绝不重跑已完成任务。"""
    if stop_event is not None and stop_event.is_set():
        _emit_event(event_callback, "controller_stopped")
        return False
    account_name, system = work_item.account_name, work_item.system
    label = TASK_LABELS[task_name]
    cleanup_failure = outcome.recovery_reason
    if cleanup_failure is not None and (outcome.stage or outcome.failure_kind == "device"):
        cleanup_failure = outcome.reason or cleanup_failure
        if outcome.stage:
            cleanup_failure = f"{outcome.stage}：{cleanup_failure}"
    if cleanup_failure is not None:
        def restart_after_cleanup():
            return not outcome.restart_attempted and restart_and_relogin(
                services, work_item, stop_event, event_callback,
                only_if_exited=outcome.failure_kind == "crash",
            )

        if task_name == HEART_TEAM_TASK or outcome.failure_kind in ("device", "crash"):
            if outcome.failure_kind in (None, "crash") and restart_after_cleanup():
                return True
            message = f"{cleanup_failure}；已保存战斗进度和完成时间，停止后续任务"
            print(f"[ERROR] {message}")
            _emit_event(
                event_callback,
                "error",
                account=account_name,
                system=system,
                task=task_name,
                phase="task_completion_cleanup",
                message=message,
            )
            return False
        print(
            f"[ERROR] {cleanup_failure}；完成时间已经写入，"
            "不会重复挑战，开始执行任务专属恢复"
        )
        _emit_event(
            event_callback,
            "task_recovery_started",
            account=account_name,
            system=system,
            task=task_name,
            message=cleanup_failure,
        )
        completion_recovery = services.task_completion_recoveries.get(
            task_name
        )
        if completion_recovery is None:
            message = f"未配置{label}完成后的专属恢复，停止后续任务"
            print(f"[ERROR] {message}")
            _emit_event(
                event_callback,
                "error",
                account=account_name,
                system=system,
                task=task_name,
                phase="task_completion_recovery",
                message=message,
            )
            return False

        recovered, recovery_message = _run_task_recovery(
            completion_recovery, stop_event, on_failure=restart_after_cleanup,
        )
        if not recovered:
            message = (
                f"{cleanup_failure}；{recovery_message}。"
                "完成时间已保留，但为避免残留界面影响其他任务，"
                "中控停止继续执行"
            )
            print(f"[ERROR] {message}")
            _emit_event(
                event_callback,
                "error",
                account=account_name,
                system=system,
                task=task_name,
                phase="task_completion_recovery",
                message=message,
            )
            return False

        print(
            f"[SUCCESS] {recovery_message}，"
            f"{label}残留已经清理，继续执行后续任务"
        )
        _emit_event(
            event_callback,
            "task_recovered",
            account=account_name,
            system=system,
            task=task_name,
            message=recovery_message,
        )

    return True
