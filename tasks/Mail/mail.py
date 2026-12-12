"""领取邮件：每天 06:00 刷新后检查一次，有红点时领取全部附件。"""

from __future__ import annotations

import random
import sys
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Tuple


SCRIPT_DIR = Path(__file__).resolve().parent
DAILY_DIR = SCRIPT_DIR.parent
PROJECT_ROOT = DAILY_DIR.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from module import automation as utils
from module.base.device import TaskDevice
from module.logging import TaskLogger


from tasks.Mail.assets import MailAssets

ASSETS = MailAssets
TEMPLATES = ASSETS.TEMPLATES
REGIONS = ASSETS.REGIONS
MATCH_THRESHOLDS = ASSETS.MATCH_THRESHOLDS
REWARD_BLANK_AREAS = ASSETS.REWARD_BLANK_AREAS

LOGGER = TaskLogger("领取邮件")
DEVICE = TaskDevice(utils, LOGGER)
print = LOGGER.legacy_print


SCREENSHOT_INTERVAL = 0.5
utils.config["screenshot_speed"] = SCREENSHOT_INTERVAL




MAIN_WAIT_SECONDS = 10.0
MAIL_PAGE_WAIT_SECONDS = 10.0
CONFIRM_WAIT_SECONDS = 10.0
ACTION_CONFIRM_SECONDS = 12.0
RETURN_WAIT_SECONDS = 30.0
CONFIRM_RETRY_SECONDS = 2.0
REWARD_READY_SECONDS = 2.0
REWARD_RETRY_SECONDS = 3.0
EXIT_RETRY_SECONDS = 1.0
RECOVERY_UNKNOWN_GRACE_SECONDS = 2.0

# 奖励板位于屏幕中央；每次随机选择一侧，只点击一边。

Rect = Tuple[int, int, int, int]


def _match(frame, name: str) -> Tuple[Optional[float], Optional[Rect]]:
    top_left, bottom_right = REGIONS[name]
    score, rect = DEVICE.match(
        top_left,
        bottom_right,
        TEMPLATES[name],
        frame=frame,
    )
    threshold = MATCH_THRESHOLDS[name]
    if score is None or rect is None or score < threshold:
        return score, None
    LOGGER.match(
        name,
        name,
        score,
        threshold,
        rect,
        search_region=(top_left[0], top_left[1], bottom_right[0], bottom_right[1]),
    )
    return score, rect


def _take_frame():
    frame = DEVICE.screenshot()
    if frame is None:
        LOGGER.warning("截图", "截图失败，等待下一帧")
        time.sleep(SCREENSHOT_INTERVAL)
    return frame


def _click_rect(rect: Rect, label: str) -> None:
    left, top, right, bottom = rect
    margin_x = max(1, (right - left) // 4)
    margin_y = max(1, (bottom - top) // 4)
    x = random.randint(left + margin_x, right - margin_x)
    y = random.randint(top + margin_y, bottom - margin_y)
    LOGGER.click(label, label, rect, (x, y))
    DEVICE.click(x, y)


def _wait_for_any(
    names: Iterable[str],
    timeout: float,
) -> Tuple[Optional[object], Optional[str], Optional[Rect], Optional[float]]:
    names = tuple(names)
    deadline = time.monotonic() + timeout
    best_scores: dict[str, Optional[float]] = {name: None for name in names}
    last_frame = None

    while time.monotonic() < deadline:
        frame = _take_frame()
        if frame is None:
            continue
        last_frame = frame
        for name in names:
            score, rect = _match(frame, name)
            if score is not None and (
                best_scores[name] is None or score > best_scores[name]
            ):
                best_scores[name] = score
            if rect is not None:
                return frame, name, rect, score

    details = "，".join(
        f"{name} {'无' if score is None else f'{score:.3f}'}"
        for name, score in best_scores.items()
    )
    LOGGER.error("识别超时", f"{timeout:.0f} 秒内未识别到目标模板：{details}")
    return last_frame, None, None, None


def _click_until_disappears(
    name: str,
    label: str,
    rect: Rect,
    timeout: float = ACTION_CONFIRM_SECONDS,
    *,
    still_visible_delay: float = 1.0,
) -> bool:
    top_left, bottom_right = REGIONS[name]
    return DEVICE.click_until_disappears(
        top_left,
        bottom_right,
        TEMPLATES[name],
        rect,
        threshold=MATCH_THRESHOLDS[name],
        timeout=timeout,
        label=label,
        click_callback=lambda current_rect: _click_rect(current_rect, label),
        still_visible_delay=still_visible_delay,
        log_callback=lambda message: LOGGER.message(label, message),
    )


def _wait_for_mail_state() -> Tuple[Optional[str], Optional[Rect]]:
    deadline = time.monotonic() + MAIN_WAIT_SECONDS
    last_frame = None
    best_unread: Optional[float] = None
    best_normal: Optional[float] = None

    while time.monotonic() < deadline:
        frame = _take_frame()
        if frame is None:
            continue
        last_frame = frame
        _, main_rect = _match(frame, "main")
        if main_rect is None:
            continue

        # 必须先判红点；普通模板与红点模板高度相似。
        unread_score, unread_rect = _match(frame, "mail_unread")
        if unread_score is not None and (
            best_unread is None or unread_score > best_unread
        ):
            best_unread = unread_score
        if unread_rect is not None:
            return "unread", unread_rect

        normal_score, normal_rect = _match(frame, "mail_normal")
        if normal_score is not None and (
            best_normal is None or normal_score > best_normal
        ):
            best_normal = normal_score
        if normal_rect is not None:
            return "normal", normal_rect

    LOGGER.error(
        "庭院首页",
        "未确认邮箱状态，"
        f"红点最高分={'无' if best_unread is None else f'{best_unread:.3f}'}，"
        f"普通最高分={'无' if best_normal is None else f'{best_normal:.3f}'}",
    )
    return None, None


def _claim_mail() -> bool:
    """处理邮箱当前操作，直到返回庭院。"""
    _, action, action_rect, score = _wait_for_any(
        ("claim_all", "mark_all_read"),
        MAIL_PAGE_WAIT_SECONDS,
    )
    if action is None or action_rect is None:
        return False
    if action == "mark_all_read":
        LOGGER.info(
            "一键已读",
            f"邮箱没有可领取附件，识别到一键已读，匹配分数 {score:.3f}",
        )
        # 点击后按钮可能仍保留在页面上，不能以“模板消失”作为成功条件。
        _click_rect(action_rect, "一键已读")
        LOGGER.info("一键已读", "已点击一键已读，准备识别退出键")
        return _close_mailbox()

    claim_rect = action_rect
    LOGGER.info("一键领取", f"识别到可用的一键领取，匹配分数 {score:.3f}，只点击一次")
    # 点击后按钮会变灰，灰色按钮不再参与后续状态判断。
    _click_rect(claim_rect, "一键领取")

    LOGGER.set_stage("确认领取")
    confirm_deadline = time.monotonic() + CONFIRM_WAIT_SECONDS
    _, _, confirm_rect, score = _wait_for_any(("confirm",), CONFIRM_WAIT_SECONDS)
    remaining = confirm_deadline - time.monotonic()
    if confirm_rect is None or remaining <= 0:
        return False
    LOGGER.info("领取确认", f"识别到确定按钮，匹配分数 {score:.3f}")
    if not _click_until_disappears(
        "confirm",
        "领取确认",
        confirm_rect,
        min(ACTION_CONFIRM_SECONDS, remaining),
        still_visible_delay=CONFIRM_RETRY_SECONDS,
    ):
        return False

    return _close_mailbox(expect_reward=True)


def _mail_exit_state(frame) -> Tuple[str, Optional[Rect]]:
    # 背景邮箱的关闭键在遮罩下也可能满分，先在同一帧找前景操作。
    for name in ("star_cancel", "illustration_cancel", "close_pink", "reward"):
        _, rect = _match(frame, name)
        if rect is not None:
            return name, rect
    if _match(frame, "mailbox_title")[1] is not None:
        return "close", _match(frame, "close")[1]
    if _match(frame, "main")[1] is not None:
        return "main", None
    return "unknown", None


def _close_mailbox(
    *,
    expect_reward: bool = False,
    stop_event=None,
    fallback: Optional[Callable[[Any], Any]] = None,
) -> Any:
    LOGGER.set_stage("领取奖励并退出邮箱" if expect_reward else "退出邮箱")
    deadline = time.monotonic() + RETURN_WAIT_SECONDS
    previous = None
    ready_at = deadline
    claim_result = None
    labels = {
        "star_cancel": "邮件奖励启用/取消",
        "illustration_cancel": "邮件奖励启用/取消",
        "close_pink": "关闭邮件奖励弹窗",
        "close": "退出邮箱",
    }

    while time.monotonic() < deadline:
        if stop_event is not None and stop_event.is_set():
            return False
        frame = _take_frame()
        if frame is None:
            previous = None
            continue
        state, rect = _mail_exit_state(frame)
        now = time.monotonic()
        if now >= deadline:
            break
        if stop_event is not None and stop_event.is_set():
            return False

        if state == "main" and previous == "main":
            if not expect_reward or claim_result is not None:
                return True

        if state != previous:
            delay = {
                "reward": REWARD_READY_SECONDS,
                "close": SCREENSHOT_INTERVAL,
                "unknown": RECOVERY_UNKNOWN_GRACE_SECONDS,
            }.get(state, 0.0)
            ready_at = now + delay
            previous = state
        if now < ready_at:
            continue
        if state == "unknown" and fallback is not None:
            return fallback(stop_event)
        if rect is None:
            continue

        if state == "close":
            if expect_reward and claim_result != "reward":
                # 只有启用提示时，还要确认一键领取已失效。
                if claim_result is None or _match(frame, "claim_all")[1] is not None:
                    continue
        elif state == "reward":
            side, area = random.choice(tuple(REWARD_BLANK_AREAS.items()))
            _click_rect(area, f"获得奖励{side}空白区域")
            claim_result = "reward"
            ready_at = time.monotonic() + REWARD_RETRY_SECONDS
            continue
        elif state == "close_pink":
            claim_result = "reward"
        elif claim_result is None:
            claim_result = "prompt"

        _click_rect(rect, labels[state])
        ready_at = time.monotonic() + EXIT_RETRY_SECONDS

    LOGGER.error("退出邮箱", f"{RETURN_WAIT_SECONDS:.0f} 秒内未确认邮箱已退出并返回庭院")
    return False


def recover_to_courtyard(
    stop_event=None,
    *,
    fallback: Optional[Callable[[Any], Any]] = None,
) -> Any:
    """邮件页面沿正常优先级退出，持续无法识别时交给通用恢复。"""
    return _close_mailbox(stop_event=stop_event, fallback=fallback)


def run() -> bool:
    """检查邮箱红点 → 按需进入并领取 → 关闭邮箱返回庭院。"""
    LOGGER.set_stage("检查邮箱")
    utils.connect_to_mumu()
    LOGGER.info("启动", "开始领取邮件任务")

    # 1. 无红点属于正常完成；识别不到邮箱不能当成无邮件。
    entry_deadline = time.monotonic() + MAIN_WAIT_SECONDS
    mail_state, mail_rect = _wait_for_mail_state()
    if mail_state is None or mail_rect is None:
        return False
    if mail_state == "normal":
        LOGGER.info("邮件检查", "邮箱没有红点，本刷新周期无邮件需要领取")
        return True

    LOGGER.info("邮件检查", "检测到邮箱红点，进入邮箱领取附件")
    LOGGER.set_stage("进入邮箱")
    # 2. 打开未读邮箱，领取并退出，最后以庭院画面确认完成。
    remaining = entry_deadline - time.monotonic()
    if remaining <= 0 or not _click_until_disappears(
        "mail_unread", "进入邮箱", mail_rect, min(ACTION_CONFIRM_SECONDS, remaining),
    ):
        return False
    LOGGER.set_stage("领取附件")
    if not _claim_mail():
        return False
    LOGGER.info("完成", "邮件领取完成，已返回庭院首页")
    return True


if __name__ == "__main__":
    try:
        success = run()
    except KeyboardInterrupt:
        LOGGER.warning("中止", "领取邮件任务已由用户中止")
        success = False
    raise SystemExit(0 if success else 1)
