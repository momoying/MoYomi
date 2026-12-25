"""日常、周常共用的启动、登录和一次性游戏重开。"""

from controller.constants import REGION_LABELS
from controller.runtime import _emit_event, print
from controller.task_services import _failure_kind, _invoke_account_action
from controller.types import ControllerServices, WorkItem
from module.diagnostics import capture_error_screenshot
from module.task_execution import run_task_call


def _stopped(stop_event):
    return stop_event is not None and stop_event.is_set()


def restart_to_login(services: ControllerServices, stop_event, *, only_if_exited=False) -> bool:
    if services.restart_to_login is None or _stopped(stop_event):
        return False
    print("[WARN] 正在复核实例和游戏前台，尝试重开阴阳师")
    result, report = run_task_call(
        services.restart_to_login, stop_event, only_if_exited=only_if_exited, stop_event=stop_event,
    )
    if report.cancelled:
        return False
    if report.exception is None and getattr(result, "success", result):
        return True
    print(f"[ERROR] 重开游戏未能回到登录页，{report.reason or getattr(result, 'reason', '启动失败')}")
    if report.frame is not None:
        capture_error_screenshot("game_restart", report.stage or "failed", frame=report.frame)
    return False


def prepare_login(services, item, stop_event, event_callback, capture):
    if services.startup_recovery is None:
        return True
    result, report = run_task_call(services.startup_recovery, stop_event=stop_event, finish_current=True)
    if report.cancelled or _stopped(stop_event):
        _emit_event(event_callback, "controller_stopped")
        return False
    if report.exception is None and getattr(result, "success", result):
        return True
    if not getattr(result, "screenshot", None):
        frame = getattr(result, "frame", None)
        if frame is None:
            frame = report.frame
        capture("startup_recovery", report.stage or "failed", **({"frame": frame} if frame is not None else {}))
    # 启动前可能正有手动战斗，只处理退桌面或游戏自身的系统报错。
    if _failure_kind(report) in (None, "crash") and restart_to_login(services, stop_event, only_if_exited=True):
        return True
    if _stopped(stop_event):
        _emit_event(event_callback, "controller_stopped")
        return False
    message = report.reason or getattr(result, "reason", "启动界面恢复失败")
    print(f"[ERROR] {message}")
    _emit_event(event_callback, "error", account=item.account_name, system=item.system,
                region=item.region, phase="startup_recovery", message=message)
    return False


def login_item(services: ControllerServices, item: WorkItem, previous_account, stop_event,
               event_callback, capture, *, alternate=None, allow_restart=True):
    """返回实际登录区服。重开后从账号选择重新开始，任务续跑时严格指定原区。"""
    account, system, region = item.account_name, item.system, item.region
    context = dict(account=account, system=system, region=None if alternate else region)
    while True:
        if previous_account == account:
            outcome = _invoke_account_action(services.exit_to_login, stop_event=stop_event)
        else:
            outcome = _invoke_account_action(services.select_account, account, previous_account is not None,
                                             stop_event=stop_event)
        if outcome.completed and not _stopped(stop_event):
            _emit_event(event_callback, "account_phase", **context, phase="sign_in")
            if alternate:
                outcome = _invoke_account_action(services.sign_in_preferred, system, region, alternate,
                                                 stop_event=stop_event)
                if outcome.completed and outcome.result in (region, alternate):
                    return outcome.result
            else:
                outcome = _invoke_account_action(services.sign_in, system, region, stop_event=stop_event)
                if outcome.completed:
                    return region
            phase, tag, stage = "sign_in", "account_sign", "login_failed"
            label = "同区或跨区" if alternate else REGION_LABELS[region]
            message = f"{account} / {system} / {label} 登录失败，{outcome.stage or '登录'}"
        else:
            phase, tag, stage = "select_account", "account_switch", "select_failed"
            message = f"无法选中账号 {account}，{outcome.stage or '账号切换'}"
        if outcome.failure_kind == "cancelled" or _stopped(stop_event):
            _emit_event(event_callback, "controller_stopped")
            return None
        capture(tag, outcome.stage or stage, **({"frame": outcome.frame} if outcome.frame is not None else {}))
        # 参数校验失败等尚未接触游戏画面的错误，重开也无法解决。
        can_retry = outcome.failure_kind == "crash" or (outcome.failure_kind is None and outcome.frame is not None)
        if allow_restart and can_retry and restart_to_login(services, stop_event):
            previous_account = None
            allow_restart = False
            continue
        if _stopped(stop_event):
            _emit_event(event_callback, "controller_stopped")
            return None
        message = f"{message}：{outcome.reason or '执行失败'}"
        print(f"[ERROR] {message}")
        _emit_event(event_callback, "error", **context, phase=phase, message=message)
        return None


def restart_and_relogin(services, item, stop_event, event_callback, *, only_if_exited=False):
    if not restart_to_login(services, stop_event, only_if_exited=only_if_exited):
        return False
    return login_item(services, item, None, stop_event, event_callback, capture_error_screenshot,
                      allow_restart=False) == item.region
