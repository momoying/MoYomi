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
REWARD_WAIT_SECONDS = 10.0
ACTION_CONFIRM_SECONDS = 12.0
RETURN_WAIT_SECONDS = 10.0
CONFIRM_RETRY_SECONDS = 2.0
REWARD_READY_SECONDS = 2.0
REWARD_RETRY_SECONDS = 3.0
ILLUSTRATION_RECOVERY_SECONDS = 10.0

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
    *,
    cancel_reward_prompt: bool = False,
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
        if cancel_reward_prompt and _cancel_mail_reward_prompt(frame, deadline):
            continue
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


def _cancel_mail_reward_prompt(frame, deadline: float) -> bool:
    score, cancel_rect = _match(frame, "illustration_cancel")
    if cancel_rect is None or time.monotonic() >= deadline:
        return False
    LOGGER.info("奖励启用提示", f"识别到取消按钮，匹配分数 {score:.3f}")
    _click_rect(cancel_rect, "邮件奖励启用/取消")
    time.sleep(min(SCREENSHOT_INTERVAL, max(0.0, deadline - time.monotonic())))
    return True


def _finish_claim_reward() -> bool:
    """同帧优先处理启用提示，再关闭奖励并确认返回邮箱。"""
    deadline = time.monotonic() + REWARD_WAIT_SECONDS
    reward_seen = False
    prompt_cancelled = False
    next_reward_click = None

    while time.monotonic() < deadline:
        frame = _take_frame()
        if frame is None:
            continue
        if _cancel_mail_reward_prompt(frame, deadline):
            prompt_cancelled = True
            continue

        score, reward_rect = _match(frame, "reward")
        if reward_rect is not None:
            now = time.monotonic()
            if not reward_seen:
                LOGGER.info("领取奖励", f"识别到获得奖励，匹配分数 {score:.3f}")
                reward_seen = True
                next_reward_click = now + REWARD_READY_SECONDS
            if next_reward_click <= now < deadline:
                side, area = random.choice(tuple(REWARD_BLANK_AREAS.items()))
                _click_rect(area, f"获得奖励{side}空白区域")
                next_reward_click = time.monotonic() + REWARD_RETRY_SECONDS
            continue

        if (reward_seen or prompt_cancelled) and _match(frame, "close")[1] is not None:
            # 只有启用提示出现时，也要确认一键领取已失效再认定附件领完。
            if reward_seen or _match(frame, "claim_all")[1] is None:
                return True

    LOGGER.error("领取奖励", f"{REWARD_WAIT_SECONDS:.0f} 秒内未确认邮箱奖励处理完成")
    return False


def _claim_mail() -> bool:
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
        # 后续统一识别右上角关闭按钮并退出邮箱。
        _click_rect(action_rect, "一键已读")
        LOGGER.info("一键已读", "已点击一键已读，准备识别退出键")
        return True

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

    LOGGER.info("领取奖励", "领取处理中，等待获得奖励界面")
    LOGGER.set_stage("领取奖励")
    return _finish_claim_reward()


def _close_mailbox() -> bool:
    LOGGER.set_stage("退出邮箱")
    deadline = time.monotonic() + MAIL_PAGE_WAIT_SECONDS
    _, _, close_rect, score = _wait_for_any(("close",), MAIL_PAGE_WAIT_SECONDS, cancel_reward_prompt=True)
    remaining = deadline - time.monotonic()
    if close_rect is None or remaining <= 0:
        return False
    LOGGER.info("退出邮箱", f"识别到邮箱关闭按钮，匹配分数 {score:.3f}")
    if not _click_until_disappears(
        "close", "退出邮箱", close_rect, min(ACTION_CONFIRM_SECONDS, remaining),
    ):
        return False
    _, name, _, _ = _wait_for_any(("main",), RETURN_WAIT_SECONDS, cancel_reward_prompt=True)
    return name == "main"


def recover_to_courtyard(
    stop_event=None,
    *,
    fallback: Optional[Callable[[Any], Any]] = None,
) -> Any:
    """先取消邮件插画启用弹窗，再交给通用恢复逐层返回庭院。"""
    LOGGER.set_stage("邮件专属恢复")
    deadline = time.monotonic() + ILLUSTRATION_RECOVERY_SECONDS
    cancel_clicks = 0
    while time.monotonic() < deadline:
        if stop_event is not None and stop_event.is_set():
            return False
        frame = _take_frame()
        if frame is None:
            continue
        if not _cancel_mail_reward_prompt(frame, deadline):
            break
        cancel_clicks += 1

    if cancel_clicks:
        LOGGER.info("专属恢复", f"邮件奖励启用提示已处理，共点击取消 {cancel_clicks} 次")
    if fallback is None:
        frame = _take_frame()
        return frame is not None and _match(frame, "main")[1] is not None
    return fallback(stop_event)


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
    # 2. 打开未读邮箱并处理领取弹窗。
    remaining = entry_deadline - time.monotonic()
    if remaining <= 0 or not _click_until_disappears(
        "mail_unread", "进入邮箱", mail_rect, min(ACTION_CONFIRM_SECONDS, remaining),
    ):
        return False
    LOGGER.set_stage("领取附件")
    if not _claim_mail():
        return False
    # 3. 关闭邮箱并确认庭院，避免下一任务从邮件页开始。
    if not _close_mailbox():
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
