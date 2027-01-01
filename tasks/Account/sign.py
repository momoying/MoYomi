"""登录当前已选账号，并进入指定系统。

本模块不负责账号切换，也不读取账号状态 JSON。首次启动或切换账号后都可以直接调用：

    run("IOS")
    run("Android")
"""

from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path
from typing import Optional, Tuple

import cv2


SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from module import automation as utils
from module.base.device import TaskDevice
from module.task_execution import report_failure
from module.logging import TaskLogger
from module.ocr import create_ocr
from module.region_settings import load_region_names


from tasks.Account.assets import SignAssets

ASSETS = SignAssets
TEMPLATES = ASSETS.TEMPLATES
REGIONS = ASSETS.REGIONS
ENTER_GAME_TEXT_REGION = ASSETS.ENTER_GAME_TEXT_REGION
ENTER_GAME_CLICK_REGION = ASSETS.ENTER_GAME_CLICK_REGION
SERVER_TEXT_REGION = ASSETS.SERVER_TEXT_REGION
REGION_SWITCH_CLICK_REGION = ASSETS.REGION_SWITCH_CLICK_REGION
REGION_CARD_CLICK_REGIONS = ASSETS.REGION_CARD_CLICK_REGIONS
REGION_CARD_NAME_OCR_REGIONS = ASSETS.REGION_CARD_NAME_OCR_REGIONS
MATCH_THRESHOLD = ASSETS.MATCH_THRESHOLD
VALID_REGIONS = ASSETS.VALID_REGIONS

LOGGER = TaskLogger("登录")
DEVICE = TaskDevice(utils, LOGGER)
print = LOGGER.legacy_print


SCREENSHOT_INTERVAL = 0.5
utils.config["screenshot_speed"] = SCREENSHOT_INTERVAL

# 以下坐标均按 1280x720 截图设置。
# “进入游戏”四个字内部的小范围，识别成功后在这里随机点击。
# 选择区域页的卡片顺序并不稳定；仅 OCR 卡片顶部区名，再点击对应整张卡片。

OCR_MIN_CONFIDENCE = 0.60
OCR_SCALE = 3
LOGIN_STEP_WAIT_SECONDS = 30.0
LOGIN_ACTION_DELAY_SECONDS = 1.0
LOGIN_RETRY_COOLDOWN_SECONDS = 3.0
PHONE_BIND_WAIT_SECONDS = 15.0
ENTER_GAME_RETRY_SECONDS = 3.0
ENTER_GAME_DISAPPEAR_CONFIRM_FRAMES = 2
LOGIN_POPUP_CLOSE_TEMPLATES = ("close_pink", "close_red", "sign_in_close")
VALID_SYSTEMS = ("IOS", "Android")
REGION_NAMES = load_region_names()

Rect = Tuple[int, int, int, int]

_ocr_engine = None


def normalize_system(system: str) -> Optional[str]:
    aliases = {
        "ios": "IOS",
        "iphone": "IOS",
        "苹果": "IOS",
        "android": "Android",
        "安卓": "Android",
    }
    return aliases.get(str(system).strip().lower())


def normalize_region(region: str) -> Optional[str]:
    aliases = {
        "same": "same",
        "home": "same",
        "normal": "same",
        "同区": "same",
        "cross": "cross",
        "跨区": "cross",
    }
    aliases.update(
        ("".join(name.split()).lower(), key)
        for key, name in REGION_NAMES.items()
        if name.strip()
    )
    return aliases.get("".join(str(region).split()).lower())


def _get_ocr_engine():
    """按需加载本地 PaddleOCR 模型。"""
    global _ocr_engine
    if _ocr_engine is not None:
        return _ocr_engine

    _ocr_engine = create_ocr()
    return _ocr_engine


def _match(frame, name: str) -> Tuple[Optional[float], Optional[Rect]]:
    top_left, bottom_right = REGIONS[name]
    threshold = ASSETS.MATCH_THRESHOLDS[name]
    score, rect = DEVICE.match(
        top_left,
        bottom_right,
        TEMPLATES[name],
        frame=frame,
    )
    if score is None or rect is None or score < threshold:
        return score, None
    if name == "login":
        # 弹窗后面的登录按钮即使变暗，也可能被相关性匹配判为满分。
        # 三个登录阶段共用此处保护，系统弹窗存在时不能点击背景登录按钮。
        for system_name in ("ios", "android"):
            _, system_rect = _match(frame, system_name)
            if system_rect is not None:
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


def _score_text(score: Optional[float]) -> str:
    return "无" if score is None else f"{score:.3f}"


def _click_region(rect: Rect, label: str) -> None:
    DEVICE.click_rect(rect, label=label)


def _click_and_confirm(name: str, label: str, rect: Rect, timeout: float) -> bool:
    top_left, bottom_right = REGIONS[name]
    return DEVICE.click_until_disappears(
        top_left,
        bottom_right,
        TEMPLATES[name],
        rect,
        threshold=MATCH_THRESHOLD,
        timeout=timeout,
        label=label,
        click_callback=lambda current_rect: _click_region(current_rect, label),
        log_callback=lambda message: LOGGER.message(label, message),
    )


def _take_frame():
    frame = DEVICE.screenshot()
    if frame is None:
        print("[WARN] 截图失败，等待下一帧")
        time.sleep(SCREENSHOT_INTERVAL)
    return frame


def _report_timeout(stage: str, frame=None) -> None:
    report_failure(frame=frame)


def _wait_and_click(name: str, label: str, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    last_frame = None
    best_score: Optional[float] = None

    while time.monotonic() < deadline:
        frame = _take_frame()
        if frame is None:
            continue
        last_frame = frame

        score, rect = _match(frame, name)
        if score is not None and (best_score is None or score > best_score):
            best_score = score
        if rect is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            print(f"识别到{label}，匹配分数 {score:.3f}")
            if _click_and_confirm(name, label, rect, remaining):
                return True
            _report_timeout(f"confirm_{name}")
            return False

    print(
        f"[ERROR] {timeout:.0f} 秒内未识别到{label}，"
        f"最高匹配分数 {_score_text(best_score)}，要求 {MATCH_THRESHOLD:.2f}"
    )
    _report_timeout(f"wait_{name}", last_frame)
    return False


def _wait_and_select_system(system_name: str, timeout: float) -> bool:
    """先识别系统弹窗，再处理登录按钮；必须实际点击目标系统才成功。"""
    deadline = time.monotonic() + timeout
    last_frame = None
    best_login_score: Optional[float] = None
    best_system_score: Optional[float] = None
    best_other_system_score: Optional[float] = None
    login_clicks = 0
    last_login_click_at: Optional[float] = None
    system_label = "IOS" if system_name == "ios" else "Android"
    other_system = "android" if system_name == "ios" else "ios"

    while (now := time.monotonic()) < deadline:
        frame = _take_frame()
        if frame is None:
            continue
        last_frame = frame

        # 不再因背景登录按钮高分命中而跳过本帧的系统识别。
        system_score, system_rect = _match(frame, system_name)
        if system_score is not None and (
            best_system_score is None or system_score > best_system_score
        ):
            best_system_score = system_score
        if system_rect is not None:
            print(f"识别到{system_label}系统，匹配分数 {system_score:.3f}")
            _click_region(system_rect, f"{system_label} 系统")
            time.sleep(LOGIN_ACTION_DELAY_SECONDS)
            return True

        other_score, other_rect = _match(frame, other_system)
        if other_score is not None and (
            best_other_system_score is None or other_score > best_other_system_score
        ):
            best_other_system_score = other_score
        if other_rect is not None:
            continue

        login_score, login_rect = _match(frame, "login")
        if login_score is not None and (
            best_login_score is None or login_score > best_login_score
        ):
            best_login_score = login_score
        if login_rect is not None:
            if (
                last_login_click_at is None
                or now - last_login_click_at >= LOGIN_RETRY_COOLDOWN_SECONDS
            ):
                print(
                    f"识别到登录按钮，匹配分数 {login_score:.3f}；"
                    f"当前帧 {system_label} 分数 {_score_text(system_score)}，"
                    f"{other_system} 分数 {_score_text(other_score)}"
                )
                if login_clicks:
                    print("[WARN] 系统选择尚未出现，按当前帧识别结果再次点击登录")
                _click_region(login_rect, "登录")
                last_login_click_at = now
                login_clicks += 1
            time.sleep(SCREENSHOT_INTERVAL)

    print(
        f"[ERROR] {timeout:.0f} 秒内未进入{system_label}系统选择，"
        f"登录按钮最高分 {_score_text(best_login_score)}，"
        f"系统按钮最高分 {_score_text(best_system_score)}，"
        f"另一系统按钮最高分 {_score_text(best_other_system_score)}，"
        f"登录点击次数 {login_clicks}"
    )
    _report_timeout(f"wait_{system_name}", last_frame)
    return False


def _ocr_texts_in_region(frame, region: Rect) -> list[tuple[str, float]]:
    x1, y1, x2, y2 = region
    crop = frame[y1:y2, x1:x2]
    if crop.size == 0:
        return []

    enlarged = cv2.resize(
        crop,
        None,
        fx=OCR_SCALE,
        fy=OCR_SCALE,
        interpolation=cv2.INTER_CUBIC,
    )
    result = _get_ocr_engine().ocr(enlarged, cls=False)
    if not result or not result[0]:
        return []

    texts = []
    for line in result[0]:
        try:
            _, (text, confidence) = line
            texts.append((str(text), float(confidence)))
        except (TypeError, ValueError, IndexError):
            continue
    return texts


def _recognize_enter_game(frame) -> tuple[Optional[float], list[str]]:
    recognized = _ocr_texts_in_region(frame, ENTER_GAME_TEXT_REGION)
    texts = [text for text, _ in recognized]
    valid = [(text, conf) for text, conf in recognized if conf >= OCR_MIN_CONFIDENCE]
    combined_text = "".join(text for text, _ in valid).replace(" ", "")
    if "进入游戏" not in combined_text:
        return None, texts
    return max(conf for _, conf in valid), texts


def has_landing_user_center(frame) -> bool:
    """活动背景可变，用底部入口和右侧标签共同确认登录落地页。"""
    if _match(frame, "region_selection")[1] is not None:
        return False
    if _recognize_enter_game(frame)[0] is None:
        return False
    return any(
        "".join(text.split()) == "用户中心" and confidence >= OCR_MIN_CONFIDENCE
        for text, confidence in _ocr_texts_in_region(frame, ASSETS.LANDING_USER_CENTER_TEXT_REGION)
    )


def _match_region_name(recognized: list[tuple[str, float]]) -> Optional[tuple[str, float]]:
    scores: dict[str, float] = {}
    for text, confidence in recognized:
        if confidence >= OCR_MIN_CONFIDENCE:
            name = "".join(text.split())
            if name:
                scores[name] = max(confidence, scores.get(name, 0.0))
    matches = [
        (region, scores[name])
        for region, configured in REGION_NAMES.items()
        if (name := "".join(configured.split())) in scores
    ]
    return matches[0] if len(matches) == 1 else None


def _recognize_current_region(frame) -> tuple[Optional[str], list[str]]:
    recognized = _ocr_texts_in_region(frame, SERVER_TEXT_REGION)
    texts = [text for text, _ in recognized]
    match = _match_region_name(recognized)
    if match is None:
        return None, texts
    region, confidence = match
    LOGGER.match(
        "当前区服",
        f"OCR:{REGION_NAMES[region]}",
        confidence,
        OCR_MIN_CONFIDENCE,
        SERVER_TEXT_REGION,
        search_region=SERVER_TEXT_REGION,
    )
    return region, texts


def _recognize_region_cards(
    frame,
) -> tuple[dict[str, str], dict[str, list[str]]]:
    """分别 OCR 四张卡片的区名窄条，返回卡位到区服的映射。"""
    card_regions: dict[str, str] = {}
    card_texts: dict[str, list[str]] = {}

    for position, ocr_region in REGION_CARD_NAME_OCR_REGIONS.items():
        recognized = _ocr_texts_in_region(frame, ocr_region)
        card_texts[position] = [text for text, _ in recognized]
        match = _match_region_name(recognized)
        if match is None:
            continue
        region, confidence = match
        card_regions[position] = region
        LOGGER.match(
            "选择区域",
            f"OCR:{position}:{REGION_NAMES[region]}",
            confidence,
            OCR_MIN_CONFIDENCE,
            REGION_CARD_CLICK_REGIONS[position],
            search_region=ocr_region,
        )

    return card_regions, card_texts


def _handle_login_prompt(frame, system_name: str) -> bool:
    """处理当前系统和登录弹窗，另一系统的弹窗则等待。"""
    _, system_rect = _match(frame, system_name)
    if system_rect is not None:
        system_label = "IOS" if system_name == "ios" else "Android"
        _click_region(system_rect, f"{system_label} 系统")
        time.sleep(LOGIN_ACTION_DELAY_SECONDS)
        return True

    other_system = "android" if system_name == "ios" else "ios"
    if _match(frame, other_system)[1] is not None:
        return True

    _, login_rect = _match(frame, "login")
    if login_rect is not None:
        _click_region(login_rect, "登录")
        time.sleep(LOGIN_ACTION_DELAY_SECONDS)
        return True
    return False


def _ensure_region(
    system_name: str,
    target_region: str,
    timeout: float = LOGIN_STEP_WAIT_SECONDS,
) -> bool:
    return _select_region(system_name, target_region, timeout) is not None


def _select_region(
    system_name: str,
    target_region: str,
    timeout: float,
    alternate_region: Optional[str] = None,
) -> Optional[str]:
    """当前区服也有待办时优先保留，否则从角色卡中选择目标区服。"""
    deadline = time.monotonic() + timeout
    last_frame = None
    last_texts: list[str] = []
    last_switch_click = float("-inf")
    last_card_click = float("-inf")
    last_card_ocr_attempt = float("-inf")
    last_card_texts: dict[str, list[str]] = {}
    best_selection_score: Optional[float] = None
    first_login_page_at: Optional[float] = None
    target_name = REGION_NAMES[target_region]

    while time.monotonic() < deadline:
        frame = _take_frame()
        if frame is None:
            continue
        last_frame = frame

        selection_score, selection_rect = _match(frame, "region_selection")
        if selection_score is not None and (
            best_selection_score is None or selection_score > best_selection_score
        ):
            best_selection_score = selection_score
        if selection_rect is not None:
            now = time.monotonic()
            if now - last_card_ocr_attempt >= ENTER_GAME_RETRY_SECONDS:
                last_card_ocr_attempt = now
                card_regions, last_card_texts = _recognize_region_cards(frame)
                target_positions = [
                    position
                    for position, region in card_regions.items()
                    if region == target_region
                ]
                if len(target_positions) == 1:
                    position = target_positions[0]
                    print(
                        f"识别到选择区域，匹配分数 {selection_score:.3f}，"
                        f"{position} 卡片 OCR 为{target_name}，执行点击"
                    )
                    _click_region(
                        REGION_CARD_CLICK_REGIONS[position],
                        f"切换到{target_name}",
                    )
                    last_card_click = time.monotonic()
                    time.sleep(LOGIN_ACTION_DELAY_SECONDS)
                elif len(target_positions) > 1:
                    print(
                        f"[WARN] 多张卡片匹配{target_name}，等待复查。OCR 结果: {last_card_texts}"
                    )
                else:
                    print(
                        f"[WARN] 四格中尚未确认{target_name}，等待复查。OCR 结果: {last_card_texts}"
                    )
            continue

        if _handle_login_prompt(frame, system_name):
            last_switch_click = last_card_click = last_card_ocr_attempt = float("-inf")
            continue

        current_region, last_texts = _recognize_current_region(frame)
        # 角色选择刚关闭时，登录页上的区名可能尚未刷新。
        if (current_region != target_region
                and time.monotonic() - max(last_card_click, last_switch_click) < ENTER_GAME_RETRY_SECONDS):
            continue
        if _recognize_enter_game(frame)[0] is None:
            continue
        if current_region is not None and current_region in (target_region, alternate_region):
            print(f"当前区服已确认是{REGION_NAMES[current_region]}")
            return current_region
        if alternate_region is not None and last_switch_click == float("-inf"):
            now = time.monotonic()
            if first_login_page_at is None:
                first_login_page_at = now
            if now - first_login_page_at < ENTER_GAME_RETRY_SECONDS:
                continue

        current_name = REGION_NAMES.get(current_region) or "、".join(last_texts) or "未读到区名"
        print(f"当前区服识别结果为{current_name}，目标为{target_name}，点击切换")
        _click_region(REGION_SWITCH_CLICK_REGION, "切换区服")
        last_switch_click = time.monotonic()
        time.sleep(LOGIN_ACTION_DELAY_SECONDS)

    print(
        f"[ERROR] {timeout:.0f} 秒内未切换到{target_name}，"
        f"最后区服 OCR 结果: {last_texts}，"
        f"卡片 OCR 结果: {last_card_texts}，"
        f"选择区域最高分 {_score_text(best_selection_score)}"
    )
    _report_timeout(f"wait_region_{target_region}", last_frame)
    return None


def _wait_and_enter_game(
    system_name: str,
    timeout: float = LOGIN_STEP_WAIT_SECONDS,
    *,
    target_region: str,
) -> bool:
    """点击前复核目标区服，并确认进入游戏按钮消失。"""
    deadline = time.monotonic() + timeout
    last_frame = None
    last_texts: list[str] = []
    enter_game_absent_frames = 0
    last_enter_game_click = None

    while time.monotonic() < deadline:
        frame = _take_frame()
        if frame is None:
            continue
        last_frame = frame

        selection_open = _match(frame, "region_selection")[1] is not None
        if not selection_open and _handle_login_prompt(frame, system_name):
            last_enter_game_click = None
            enter_game_absent_frames = 0
            continue

        if not selection_open:
            enter_confidence, last_texts = _recognize_enter_game(frame)
            if enter_confidence is None:
                if last_enter_game_click is not None:
                    enter_game_absent_frames += 1
                    if enter_game_absent_frames >= ENTER_GAME_DISAPPEAR_CONFIRM_FRAMES:
                        print("进入游戏文字已连续两帧消失，点击已生效")
                        return True
                continue

            enter_game_absent_frames = 0
            if (last_enter_game_click is not None
                    and time.monotonic() - last_enter_game_click < ENTER_GAME_RETRY_SECONDS):
                continue
            if _recognize_current_region(frame)[0] == target_region:
                LOGGER.match(
                    "进入游戏",
                    f"OCR结果:{last_texts}",
                    enter_confidence,
                    OCR_MIN_CONFIDENCE,
                    ENTER_GAME_CLICK_REGION,
                    search_region=ENTER_GAME_TEXT_REGION,
                )
                print("识别到进入游戏，在文字内部随机点击")
                _click_region(ENTER_GAME_CLICK_REGION, "进入游戏")
                last_enter_game_click = time.monotonic()
                time.sleep(LOGIN_ACTION_DELAY_SECONDS)
                continue

        LOGGER.set_stage("确认区服")
        if not _ensure_region(system_name, target_region, deadline - time.monotonic()):
            return False
        LOGGER.set_stage("进入游戏")
        last_enter_game_click = None
        enter_game_absent_frames = 0

    print(f"[ERROR] {timeout:.0f} 秒内未识别到进入游戏，最后 OCR 结果: {last_texts}")
    _report_timeout("wait_enter_game", last_frame)
    return False


def _wait_for_courtyard(timeout: float = LOGIN_STEP_WAIT_SECONDS) -> bool:
    """用同一帧优先关闭登录弹窗，再确认庭院可用。"""
    deadline = time.monotonic() + timeout
    last_frame = None
    courtyard_seen = False
    phone_deadline = None
    cancel_clicked = False
    while time.monotonic() < deadline:
        frame = _take_frame()
        if frame is None:
            courtyard_seen = False
            continue
        last_frame = frame

        _, cancel_rect = _match(frame, "phone_bind_cancel")
        _, bind_rect = _match(frame, "phone_bind")
        if phone_deadline is not None:
            if time.monotonic() >= phone_deadline:
                break
            if cancel_rect is not None:
                _click_region(cancel_rect, "取消手机绑定")
                cancel_clicked = True
                time.sleep(LOGIN_ACTION_DELAY_SECONDS)
                continue
            if not cancel_clicked or bind_rect is not None:
                continue
            phone_deadline = None
            cancel_clicked = False
            LOGGER.set_stage("等待庭院")
        elif cancel_rect is not None or bind_rect is not None:
            phone_deadline = time.monotonic() + PHONE_BIND_WAIT_SECONDS
            deadline = max(deadline, phone_deadline + 2 * SCREENSHOT_INTERVAL)
            courtyard_seen = False
            LOGGER.set_stage("关闭手机绑定提示")
            if cancel_rect is not None:
                _click_region(cancel_rect, "取消手机绑定")
                cancel_clicked = True
            else:
                _click_region(bind_rect, "前往绑定")
            time.sleep(LOGIN_ACTION_DELAY_SECONDS)
            continue

        popup_matches = (_match(frame, name) for name in LOGIN_POPUP_CLOSE_TEMPLATES)
        close = max((match for match in popup_matches if match[1] is not None), default=None)
        if close is not None:
            score, rect = close
            _click_region(rect, f"关闭登录弹窗（匹配分数 {score:.3f}）")
            courtyard_seen = False
            time.sleep(LOGIN_ACTION_DELAY_SECONDS)
        elif _match(frame, "main")[1] is None:
            courtyard_seen = False
        elif courtyard_seen:
            return True
        else:
            courtyard_seen = True

    if phone_deadline is not None:
        reason = "未确认手机绑定窗口已取消" if cancel_clicked else "点击前往绑定后未识别到取消按钮"
        print(f"[ERROR] {reason}")
        _report_timeout("phone_bind_cancel", last_frame)
    else:
        print("[ERROR] 进入游戏后等待庭院超时")
        _report_timeout("wait_courtyard", last_frame)
    return False


def run(system: str = "IOS", region: str = "same") -> bool:
    """校验系统和区服 → 登录并选择系统 → 确认目标区服 → 进入游戏。"""
    return _sign_in(system, region) is not None


def sign_in_preferred(system: str, region: str, alternate_region: str) -> Optional[str]:
    """两区都有任务时，优先登录当前区服并返回实际登录的区服。"""
    normalized_alternate = normalize_region(alternate_region)
    if normalized_alternate is None:
        report_failure(f"不支持的区服 {alternate_region!r}")
        return None
    return _sign_in(system, region, normalized_alternate)


def _sign_in(system: str, region: str, alternate_region: Optional[str] = None) -> Optional[str]:
    LOGGER.set_stage("校验登录参数")
    # 1. 校验参数后才操作模拟器，避免在错误系统或区服执行后续任务。
    normalized_system = normalize_system(system)
    if normalized_system is None:
        print(f"[ERROR] 不支持的系统 {system!r}，仅支持 {VALID_SYSTEMS}")
        return None
    normalized_region = normalize_region(region)
    if normalized_region is None:
        print(f"[ERROR] 不支持的区服 {region!r}，仅支持 {VALID_REGIONS}")
        return None
    for target in (normalized_region, alternate_region):
        if target is not None and not REGION_NAMES[target]:
            label = "同区" if target == "same" else "跨区"
            reason = f"请先在全局设置中填写{label}区名，保存后重启程序"
            print(f"[ERROR] {reason}")
            report_failure(reason)
            return None

    utils.connect_to_mumu()
    region_label = REGION_NAMES[normalized_region]
    if alternate_region is not None:
        region_label = f"{region_label} 或 {REGION_NAMES[alternate_region]}"
    print(f"开始登录当前账号的 {normalized_system} 系统 / {region_label}")
    template_name = normalized_system.lower()
    # 2. 处理登录弹窗并选择系统；每一步失败立即停止后续点击。
    LOGGER.set_stage("登录及系统选择")
    if not _wait_and_select_system(template_name, LOGIN_STEP_WAIT_SECONDS):
        return None
    # 3. OCR 确认区服，必要时切换角色卡；不能仅凭卡片位置判断。
    LOGGER.set_stage("确认区服")
    if alternate_region is None:
        if not _ensure_region(template_name, normalized_region, LOGIN_STEP_WAIT_SECONDS):
            return None
        selected_region = normalized_region
    else:
        selected_region = _select_region(template_name, normalized_region, LOGIN_STEP_WAIT_SECONDS, alternate_region)
        if selected_region is None:
            return None
    # 4. 点击进入游戏，处理登录后的弹窗并确认庭院就绪。
    LOGGER.set_stage("进入游戏")
    if not _wait_and_enter_game(template_name, LOGIN_STEP_WAIT_SECONDS, target_region=selected_region):
        return None
    LOGGER.set_stage("等待庭院")
    if not _wait_for_courtyard():
        return None

    print(
        f"当前账号的 {normalized_system} 系统 / "
        f"{REGION_NAMES[selected_region]}已进入庭院"
    )
    return selected_region

if __name__ == "__main__":
    try:
        success = run()
    except KeyboardInterrupt:
        print("登录已由用户中止")
        success = False

    raise SystemExit(0 if success else 1)
