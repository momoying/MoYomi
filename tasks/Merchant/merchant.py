"""奸商检测：同帧识别蓝票和特惠御行达摩碎片，按整座货架比价刷新。"""

from __future__ import annotations

import random
import re
import sys
import time
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Optional, Tuple

import cv2
import numpy as np


SCRIPT_DIR = Path(__file__).resolve().parent
DAILY_DIR = SCRIPT_DIR.parent
PROJECT_ROOT = DAILY_DIR.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from module import automation as utils
from module.base.device import TaskDevice
from module.menu import try_open_activity_menu_once
from module.logging import TaskLogger
from module.ocr import create_ocr


from tasks.Merchant.assets import MerchantAssets

ASSETS = MerchantAssets
TEMPLATES = ASSETS.TEMPLATES
REGIONS = ASSETS.REGIONS
PRICE_TEMPLATES = ASSETS.PRICE_TEMPLATES
MATCH_THRESHOLDS = ASSETS.MATCH_THRESHOLDS
BLUE_TICKET_TEMPLATE_THRESHOLDS = ASSETS.BLUE_TICKET_TEMPLATE_THRESHOLDS
PRICE_SEARCH_OFFSET = ASSETS.PRICE_SEARCH_OFFSET
PRICE_DIGIT_LEFT = ASSETS.PRICE_DIGIT_LEFT
PRICE_MATCH_THRESHOLD = ASSETS.PRICE_MATCH_THRESHOLD
POPULAR_FALLBACK_THRESHOLD = ASSETS.POPULAR_FALLBACK_THRESHOLD
_TEMPLATE_CACHE = ASSETS._TEMPLATE_CACHE

LOGGER = TaskLogger("奸商检测")
DEVICE = TaskDevice(utils, LOGGER)
print = LOGGER.legacy_print


SCREENSHOT_INTERVAL = 0.5
utils.config["screenshot_speed"] = SCREENSHOT_INTERVAL
REFRESH_STATE_STABLE_FRAMES = 2

MENU_WAIT_SECONDS = 15.0
ENTRY_WAIT_SECONDS = 15.0
PAGE_WAIT_SECONDS = 15.0
DETECTION_WAIT_SECONDS = 3.0
CONFIRM_WAIT_SECONDS = 12.0
RETURN_WAIT_SECONDS = 20.0
OCR_MIN_CONFIDENCE = 0.60
OCR_SCALE = 3

Rect = Tuple[int, int, int, int]


class MerchantResult(str, Enum):
    BLUE_TICKET_50 = "blue_ticket_50"
    BLUE_TICKET_60 = "blue_ticket_60"
    BLUE_TICKET_70 = "blue_ticket_70"
    BLUE_TICKET_80 = "blue_ticket_80"
    BLUE_TICKET_90 = "blue_ticket_90"
    NO_BLUE_TICKET = "no_blue_ticket"
    UNKNOWN_PRICE = "unknown_price"
    ERROR = "error"


@dataclass(frozen=True)
class MerchantScan:
    ticket: MerchantResult
    special_shards: tuple[dict[str, Optional[int]], ...] = ()
    refresh_state: Optional[str] = None
    incomplete_ticket: bool = False

    @property
    def value(self) -> str:
        """沿用蓝票结果码，特惠黑碎与刷新状态单独传回。"""
        return self.ticket.value


class RefreshState(str, Enum):
    AVAILABLE = "available"
    USED = "used"
    REFRESHED = "refreshed"
    ERROR = "error"


_ocr_engine = None


def _get_ocr_engine():
    """按需加载本地 RapidOCR 模型。"""
    global _ocr_engine
    if _ocr_engine is not None:
        return _ocr_engine

    _ocr_engine = create_ocr()
    return _ocr_engine




def _score_text(score: Optional[float]) -> str:
    return "无" if score is None else f"{score:.3f}"


def _match(frame, name: str) -> Tuple[Optional[float], Optional[Rect]]:
    top_left, bottom_right = REGIONS[name]
    threshold = MATCH_THRESHOLDS[name]
    score, rect = DEVICE.match(
        top_left,
        bottom_right,
        TEMPLATES[name],
        frame=frame,
    )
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


def _match_refresh_state(
    frame,
) -> Tuple[RefreshState, Optional[Rect], Optional[float], Optional[float]]:
    """避开变化的箭头，校验双边框、页面亮度和价格条。分歧时只复查。"""
    template = _load_cv_template(TEMPLATES["refresh"])
    height, width = template.shape[:2]
    top_left, bottom_right = REGIONS["refresh"]
    score, anchor = DEVICE.match(
        top_left, bottom_right, template[:ASSETS.REFRESH_TOP_HEIGHT], frame=frame,
    )
    threshold = MATCH_THRESHOLDS["refresh"]
    if anchor is None or score is None or score < threshold:
        return RefreshState.ERROR, None, score, None
    x, y = anchor[:2]
    rect = (x, y, x + width, y + height)
    button = frame[y:y + height, x:x + width]
    if button.shape != template.shape:
        return RefreshState.ERROR, None, score, None
    n = ASSETS.REFRESH_BOTTOM_HEIGHT
    bottom_score = cv2.matchTemplate(button[-n:], template[-n:], cv2.TM_CCOEFF_NORMED)[0, 0]
    score = min(score, float(bottom_score))
    if score < threshold:
        return RefreshState.ERROR, None, score, None
    _, back = _match(frame, "courtyard_back")
    if back is None:
        return RefreshState.ERROR, None, score, None
    left, top, right, bottom = back
    if np.percentile(frame[top:bottom, left:right, 2], 90) < ASSETS.COURTYARD_BRIGHT_MIN:
        return RefreshState.ERROR, None, score, None
    price = _offset_region(frame, rect, ASSETS.REFRESH_PRICE_OFFSET)
    if not price.size:
        return RefreshState.ERROR, None, score, None
    levels = tuple(float(np.percentile(area[:, :, 2], 90)) for area in (button, price))
    if all(value >= low for value, low in zip(levels, ASSETS.REFRESH_BRIGHT_MIN)):
        state = RefreshState.AVAILABLE
    elif all(low <= value <= high for value, low, high in zip(
        levels, ASSETS.REFRESH_DIM_MIN, ASSETS.REFRESH_DIM_MAX,
    )):
        state = RefreshState.USED
    else:
        return RefreshState.ERROR, None, score, levels[0]
    LOGGER.match("刷新状态", "refresh", score, threshold, rect,
                 search_region=(*top_left, *bottom_right))
    return state, rect, score, levels[0]


def _wait_for_refresh_state(
    label: str,
    timeout: float,
    *, expected: Optional[RefreshState] = None,
) -> Tuple[RefreshState, Optional[Rect]]:
    deadline = time.monotonic() + timeout
    best_score: Optional[float] = None
    last_red_value: Optional[float] = None
    last_state = RefreshState.ERROR
    last_rect: Optional[Rect] = None
    stable_frames = 0
    frame_count = 0
    while time.monotonic() < deadline:
        frame = _take_frame()
        frame_count += 1
        if frame is None:
            last_state = RefreshState.ERROR
            last_rect = None
            stable_frames = 0
            continue
        state, rect, score, red_value = _match_refresh_state(frame)
        if score is not None and (best_score is None or score > best_score):
            best_score = score
        if red_value is not None:
            last_red_value = red_value
        if state is RefreshState.ERROR or (expected is not None and state is not expected):
            last_state = RefreshState.ERROR
            last_rect = None
            stable_frames = 0
            continue

        if state is last_state and rect == last_rect:
            stable_frames += 1
        else:
            last_state = state
            stable_frames = 1
        last_rect = rect
        if stable_frames >= REFRESH_STATE_STABLE_FRAMES:
            state_text = "可刷新" if state is RefreshState.AVAILABLE else "今日已刷新"
            print(
                f"连续 {stable_frames} 帧识别到{label}：{state_text}，"
                f"模板分数 {_score_text(score)}，"
                f"按钮亮度 {_score_text(red_value)}"
            )
            return state, last_rect

    print(
        f"[ERROR] {frame_count} 帧内未能连续 {REFRESH_STATE_STABLE_FRAMES} 帧确认{label}，"
        f"模板最高分 {_score_text(best_score)}，最近按钮亮度 "
        f"{_score_text(last_red_value)}"
    )
    return RefreshState.ERROR, None


def _load_cv_template(path: str):
    template = _TEMPLATE_CACHE.get(path)
    if template is None:
        template = cv2.imread(path)
        if template is None:
            raise FileNotFoundError(f"识图模板不存在或无法读取: {path}")
        _TEMPLATE_CACHE[path] = template
    return template


def _rect_iou(first: Rect, second: Rect) -> float:
    left = max(first[0], second[0])
    top = max(first[1], second[1])
    right = min(first[2], second[2])
    bottom = min(first[3], second[3])
    intersection = max(0, right - left) * max(0, bottom - top)
    if intersection == 0:
        return 0.0
    first_area = (first[2] - first[0]) * (first[3] - first[1])
    second_area = (second[2] - second[0]) * (second[3] - second[1])
    return intersection / float(first_area + second_area - intersection)


def _find_product_rects(frame, product: str, thresholds: dict[str, float]) -> list[Tuple[Rect, float]]:
    """同一货架可有多件同类商品，合并重复匹配框。"""
    top_left, bottom_right = REGIONS[product]
    crop = frame[
        top_left[1] : bottom_right[1],
        top_left[0] : bottom_right[0],
    ]
    candidates: list[Tuple[Rect, float, str]] = []

    for name, threshold in thresholds.items():
        template = _load_cv_template(TEMPLATES[name])
        template_height, template_width = template.shape[:2]
        if crop.shape[0] < template_height or crop.shape[1] < template_width:
            continue
        scores = cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED)
        local_maxima = scores == cv2.dilate(scores, np.ones((3, 3), np.uint8))
        rows, columns = np.where((scores >= threshold) & local_maxima)
        for row, column in zip(rows.tolist(), columns.tolist()):
            rect = (
                top_left[0] + column,
                top_left[1] + row,
                top_left[0] + column + template_width,
                top_left[1] + row + template_height,
            )
            candidates.append((rect, float(scores[row, column]), name))

    accepted: list[Tuple[Rect, float]] = []
    for rect, score, name in sorted(candidates, key=lambda item: item[1], reverse=True):
        if any(_rect_iou(rect, existing_rect) >= 0.35 for existing_rect, _ in accepted):
            continue
        accepted.append((rect, score))
        LOGGER.match(
            product,
            name,
            score,
            thresholds[name],
            rect,
            search_region=(
                top_left[0],
                top_left[1],
                bottom_right[0],
                bottom_right[1],
            ),
        )
    return accepted


def _find_blue_ticket_rects(frame) -> list[Tuple[Rect, float]]:
    return _find_product_rects(frame, "blue_ticket", BLUE_TICKET_TEMPLATE_THRESHOLDS)


def _offset_region(frame, rect: Rect, offset: Rect):
    x, y = rect[:2]
    left, top, right, bottom = offset
    return frame[max(0, y + top):y + bottom, max(0, x + left):x + right]


def _shard_matches(region, asset) -> bool:
    template = _load_cv_template(asset.path)
    if any(a < b for a, b in zip(region.shape[:2], template.shape[:2])):
        return False
    scores = cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED)
    return cv2.minMaxLoc(scores)[1] >= asset.threshold


def _read_shard_number(region, pattern: str) -> Optional[int]:
    """只识别定位好的单个数字串；快速识别未命中时回退完整检测，拒绝截断和冲突结果。"""
    if not region.size:
        return None
    enlarged = cv2.resize(region, None, fx=OCR_SCALE, fy=OCR_SCALE, interpolation=cv2.INTER_CUBIC)
    engine = _get_ocr_engine()
    last_attempt: Optional[Tuple[str, float]] = None
    try:
        result = engine.ocr(enlarged, cls=False, det=False)
        if result and result[0] and len(result[0]) == 1:
            text, confidence = result[0][0]
            text = str(text).strip()
            conf = float(confidence)
            last_attempt = (text, conf)
            if conf >= ASSETS.SHARD_OCR_CONFIDENCE and re.fullmatch(pattern, text):
                return int(text)
    except Exception as exc:
        print(f"[WARN] 特惠黑碎快速数字识别失败：{exc}")

    try:
        result = engine.ocr(enlarged, cls=False, det=True)
        if result and result[0] and len(result[0]) == 1:
            text, confidence = result[0][0][1]
            text = str(text).strip()
            conf = float(confidence)
            last_attempt = (text, conf)
            if conf >= ASSETS.SHARD_OCR_CONFIDENCE and re.fullmatch(pattern, text):
                return int(text)
    except Exception as exc:
        print(f"[WARN] 特惠黑碎完整数字识别失败：{exc}")

    if last_attempt is not None:
        print(
            f"[WARN] 特惠黑碎数字识别未通过（文本={last_attempt[0]!r}，"
            f"置信度={last_attempt[1]:.3f}，要求>={ASSETS.SHARD_OCR_CONFIDENCE:.2f}）"
        )
    return None


def _read_shard_count(frame, rect: Rect) -> Optional[int]:
    corner = _offset_region(frame, rect, ASSETS.SHARD_COUNT_OFFSET)
    for count, asset in ASSETS.SHARD_COUNT_TEMPLATES.items():
        if _shard_matches(corner, asset):
            return count
    # 暂无三张实图，不把其他模板的漏匹配直接当作三张。
    return _read_shard_number(_offset_region(frame, rect, ASSETS.SHARD_DIGIT_OFFSET), "[23]")


def _read_shard_price(frame, rect: Rect) -> Optional[int]:
    region = _offset_region(frame, rect, ASSETS.SHARD_PRICE_OFFSET)
    price = _read_shard_number(region, r"[1-9][0-9]{1,2}")
    if price is None and _shard_matches(region, ASSETS.I_SHARD_PRICE_40):
        return 40
    return price


def _detect_special_shards(frame) -> tuple[dict[str, Optional[int]], ...]:
    faces = _find_product_rects(frame, "shard_face", {"shard_face": ASSETS.I_SHARD_FACE.threshold})
    offers = []
    for rect, _ in sorted(faces, key=lambda item: (item[0][1], item[0][0])):
        badge = _offset_region(frame, rect, ASSETS.SHARD_SPECIAL_OFFSET)
        if not _shard_matches(badge, ASSETS.I_SHARD_SPECIAL):
            continue
        count = _read_shard_count(frame, rect)
        price = _read_shard_price(frame, rect)
        offers.append({"count": count, "price": price})
    return tuple(offers)


def _classify_blue_ticket_price(frame, ticket_rect: Rect) -> Tuple[Optional[str], dict[str, float]]:
    """OCR 优先识别价格；OCR 无唯一结果时用最高分模板兜底。"""
    offset_left, offset_top, offset_right, offset_bottom = PRICE_SEARCH_OFFSET
    search_left = max(0, ticket_rect[0] + offset_left)
    search_top = max(0, ticket_rect[1] + offset_top)
    search_right = min(frame.shape[1], ticket_rect[0] + offset_right)
    search_bottom = min(frame.shape[0], ticket_rect[1] + offset_bottom)
    price_region = frame[search_top:search_bottom, search_left:search_right]

    ocr_price = None
    if price_region.size:
        enlarged = cv2.resize(
            price_region,
            None,
            fx=OCR_SCALE,
            fy=OCR_SCALE,
            interpolation=cv2.INTER_CUBIC,
        )
        try:
            result = _get_ocr_engine().ocr(enlarged, cls=False)
        except Exception as exc:
            print(f"[WARN] 蓝票价格 OCR 失败，改用图片模板兜底：{exc}")
            result = None

        recognized_prices: set[str] = set()
        if result and result[0]:
            for line in result[0]:
                try:
                    text, confidence = line[1]
                    if float(confidence) < OCR_MIN_CONFIDENCE:
                        continue
                    recognized_prices.update(
                        re.findall(r"(?<!\d)(?:50|60|70|80|90)(?!\d)", str(text))
                    )
                except (TypeError, ValueError, IndexError):
                    continue
        if len(recognized_prices) == 1:
            ocr_price = next(iter(recognized_prices))
            print(f"蓝票价格 OCR 识别为 {ocr_price}，置信度阈值 {OCR_MIN_CONFIDENCE:.2f}")
        elif len(recognized_prices) > 1:
            print(f"[WARN] 蓝票价格 OCR 结果冲突：{sorted(recognized_prices)}，改用图片模板兜底")
        else:
            print("[INFO] 蓝票价格 OCR 未识别到支持的价格，改用图片模板兜底")

    if ocr_price is not None:
        return ocr_price, {}

    if price_region.size == 0:
        print("[WARN] 蓝票价格区域为空，无法进行图片模板兜底")
        return None, {}

    scores: dict[str, float] = {}
    for price, path in PRICE_TEMPLATES.items():
        full_template = _load_cv_template(path)
        template = full_template[:, PRICE_DIGIT_LEFT[price]:]
        if (
            price_region.shape[0] < template.shape[0]
            or price_region.shape[1] < template.shape[1]
        ):
            scores[price] = -1.0
            continue
        match_scores = cv2.matchTemplate(
            price_region,
            template,
            cv2.TM_CCOEFF_NORMED,
        )
        scores[price] = float(cv2.minMaxLoc(match_scores)[1])

    ordered = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    best_price, best_score = ordered[0]
    score_text = "/".join(f"{price}={score:.3f}" for price, score in sorted(scores.items()))
    print(f"蓝票价格分类：{score_text}")
    if best_score < PRICE_MATCH_THRESHOLD:
        print(
            "[WARN] 蓝票价格分类置信度不足，"
            f"最高分 {best_score:.3f}，阈值 {PRICE_MATCH_THRESHOLD:.3f}"
        )
        return None, scores
    print(f"蓝票图片模板兜底识别为 {best_price}，最高分 {best_score:.3f}")
    return best_price, scores


def _take_frame():
    frame = DEVICE.screenshot()
    if frame is None:
        print("[WARN] 截图失败，等待下一帧")
        time.sleep(SCREENSHOT_INTERVAL)
    return frame


def _click_rect(rect: Rect, label: str) -> None:
    DEVICE.click_rect(rect, label=label)


def _click_and_confirm(name: str, label: str, rect: Rect, timeout: float) -> bool:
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
        log_callback=lambda message: LOGGER.message(label, message),
    )


def _wait_for_template(
    name: str,
    label: str,
    timeout: float,
) -> Tuple[Optional[object], Optional[Rect], Optional[float]]:
    deadline = time.monotonic() + timeout
    best_score: Optional[float] = None
    last_frame = None
    while time.monotonic() < deadline:
        frame = _take_frame()
        if frame is None:
            continue
        last_frame = frame
        score, rect = _match(frame, name)
        if score is not None and (best_score is None or score > best_score):
            best_score = score
        if rect is not None:
            print(f"识别到{label}，匹配分数 {score:.3f}")
            return frame, rect, score

    print(
        f"[ERROR] 未识别到{label}，最高匹配分数 {_score_text(best_score)}，"
        f"要求 {MATCH_THRESHOLDS[name]:.2f}"
    )
    return None, None, best_score


def _wait_and_click(name: str, label: str, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    _, rect, _ = _wait_for_template(name, label, timeout)
    remaining = deadline - time.monotonic()
    if rect is None or remaining <= 0:
        return False
    return _click_and_confirm(name, label, rect, remaining)


def _ensure_store_menu_expanded() -> bool:
    """确认庭院后寻找商店；不可见时依次尝试卷轴和活动菜单兜底。"""
    deadline = time.monotonic() + MENU_WAIT_SECONDS
    last_frame = None
    best_main: Optional[float] = None
    best_store: Optional[float] = None
    best_scroll: Optional[float] = None
    fallback_clicked = False

    while time.monotonic() < deadline:
        frame = _take_frame()
        if frame is None:
            continue
        last_frame = frame

        main_score, main_rect = _match(frame, "main")
        if main_score is not None and (best_main is None or main_score > best_main):
            best_main = main_score
        if main_rect is None:
            continue

        store_score, store_rect = _match(frame, "store_entry")
        if store_score is not None and (
            best_store is None or store_score > best_store
        ):
            best_store = store_score
        if store_rect is not None:
            print(f"商店入口已经显示，匹配分数 {store_score:.3f}")
            return True

        scroll_score, scroll_rect = _match(frame, "menu_scroll")
        if scroll_score is not None and (
            best_scroll is None or scroll_score > best_scroll
        ):
            best_scroll = scroll_score
        if scroll_rect is not None:
            print(f"识别到右下角卷轴，匹配分数 {scroll_score:.3f}")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if not _click_and_confirm(
                "menu_scroll",
                "展开功能栏卷轴",
                scroll_rect,
                remaining,
            ):
                return False
            continue

        if not fallback_clicked and try_open_activity_menu_once(frame, LOGGER):
            fallback_clicked = True
            print("未识别到普通卷轴，已点击活动菜单共有区域")
            time.sleep(SCREENSHOT_INTERVAL)

    print(
        "[ERROR] 未能显示商店入口，探索/商店/卷轴最高分 "
        f"{_score_text(best_main)}/{_score_text(best_store)}/"
        f"{_score_text(best_scroll)}"
    )
    return False


def _wait_for_shop_landing() -> Tuple[str, Optional[Rect]]:
    deadline = time.monotonic() + PAGE_WAIT_SECONDS
    best_popular: Optional[float] = None
    best_merchant: Optional[float] = None
    best_shop_back: Optional[float] = None

    while time.monotonic() < deadline:
        frame = _take_frame()
        if frame is None:
            continue

        merchant_score, merchant_rect = _match(frame, "merchant_entry")
        if merchant_score is not None and (
            best_merchant is None or merchant_score > best_merchant
        ):
            best_merchant = merchant_score
        if merchant_rect is not None:
            print(f"已进入商店街，识别到神秘商店，匹配分数 {merchant_score:.3f}")
            return "merchant", merchant_rect

        shop_back_score, shop_back_rect = _match(frame, "shop_back")
        if shop_back_score is not None and (
            best_shop_back is None or shop_back_score > best_shop_back
        ):
            best_shop_back = shop_back_score

        popular_score, popular_rect = _match(frame, "popular_marker")
        if popular_score is not None and (
            best_popular is None or popular_score > best_popular
        ):
            best_popular = popular_score
        if popular_rect is not None:
            print(
                f"进入了热门推荐页，匹配分数 {popular_score:.3f}，"
                "将点击左上角退出键"
            )
            return "popular", shop_back_rect

        # 标题发生轻微 UI 变化时，必须同时看到左上角退出键
        # 才允许以较低的标题分数进入热门推荐兜底分支。
        if (
            popular_score is not None
            and popular_score >= POPULAR_FALLBACK_THRESHOLD
            and shop_back_rect is not None
        ):
            print(
                "[WARN] 热门推荐标题未达标准阈值，但与左上角"
                f"退出键组合确认，分数 {popular_score:.3f}/"
                f"{shop_back_score:.3f}"
            )
            return "popular", shop_back_rect

    print(
        "[ERROR] 点击商店后未识别落点，热门推荐/"
        "左上退出/神秘商店最高分 "
        f"{_score_text(best_popular)}/{_score_text(best_shop_back)}/"
        f"{_score_text(best_merchant)}"
    )
    return "error", None


def _open_merchant_page() -> RefreshState:
    entry_deadline = time.monotonic() + PAGE_WAIT_SECONDS
    landing, landing_rect = _wait_for_shop_landing()
    merchant_rect = landing_rect if landing == "merchant" else None
    if landing == "popular":
        back_rect = landing_rect
        if back_rect is None:
            _, back_rect, _ = _wait_for_template(
                "shop_back",
                "热门推荐左上角退出键",
                PAGE_WAIT_SECONDS,
            )
        if back_rect is None:
            return RefreshState.ERROR
        # 商店街也存在同一个左上返回键，因此只点一次，
        # 不能等待该模板消失，否则会继续退回庭院。
        _click_rect(back_rect, "退出热门推荐")
        time.sleep(1.0)
        entry_deadline = time.monotonic() + PAGE_WAIT_SECONDS
        _, merchant_rect, _ = _wait_for_template(
            "merchant_entry",
            "返回商店街后的神秘商店入口",
            PAGE_WAIT_SECONDS,
        )
        if merchant_rect is None:
            return RefreshState.ERROR
    elif landing == "error":
        return RefreshState.ERROR

    remaining = entry_deadline - time.monotonic()
    if merchant_rect is None or remaining <= 0:
        return RefreshState.ERROR
    if not _click_and_confirm(
        "merchant_entry",
        "神秘商店入口",
        merchant_rect,
        remaining,
    ):
        return RefreshState.ERROR
    refresh_state, _ = _wait_for_refresh_state(
        "神秘商店刷新状态",
        PAGE_WAIT_SECONDS,
    )
    return refresh_state


def _shards_incomplete(shards: tuple[dict[str, Optional[int]], ...]) -> bool:
    return any(None in offer.values() for offer in shards)


def _merge_shard_offers(
    current: tuple[dict[str, Optional[int]], ...],
    candidate: tuple[dict[str, Optional[int]], ...],
) -> tuple[dict[str, Optional[int]], ...]:
    """优先保留信息更完整的特惠黑碎结果，避免后续帧闪光把已读清价格覆盖回未知。"""
    if not candidate:
        return current
    if not current:
        return candidate
    if len(current) == len(candidate):
        return tuple(
            {
                "count": old["count"] if old["count"] is not None else new["count"],
                "price": old["price"] if old["price"] is not None else new["price"],
            }
            for old, new in zip(current, candidate)
        )
    old_known = sum(value is not None for offer in current for value in offer.values())
    new_known = sum(value is not None for offer in candidate for value in offer.values())
    return candidate if new_known >= old_known else current


def _detect_shelf(timeout: float = DETECTION_WAIT_SECONDS) -> MerchantScan:
    """蓝票命中后也要检查同一帧的特惠黑碎，两种价格独立记录；黑碎未读清时继续在窗口内重试。"""
    deadline = time.monotonic() + timeout
    saw_frame = False
    saw_blue_ticket = False
    shards = ()
    confirmed_ticket: Optional[MerchantScan] = None
    while time.monotonic() < deadline:
        frame = _take_frame()
        if frame is None:
            continue
        saw_frame = True
        if not shards or _shards_incomplete(shards):
            shards = _merge_shard_offers(shards, _detect_special_shards(frame))

        if confirmed_ticket is None:
            tickets = _find_blue_ticket_rects(frame)
            saw_blue_ticket = saw_blue_ticket or bool(tickets)
            detected_prices: list[str] = []
            for ticket_rect, _ticket_score in tickets:
                try:
                    price, _ = _classify_blue_ticket_price(frame, ticket_rect)
                except Exception as exc:
                    print(f"[WARN] 蓝票价格检测异常，当前商品价格记为未知：{exc}")
                    price = None
                if price is not None:
                    detected_prices.append(price)
            if detected_prices:
                unique_prices = set(detected_prices)
                if len(unique_prices) != 1:
                    print(f"[WARN] 同一货架蓝票价格识别结果冲突：{sorted(unique_prices)}")
                    confirmed_ticket = MerchantScan(MerchantResult.UNKNOWN_PRICE)
                else:
                    price = next(iter(unique_prices))
                    print(f"检测到 {price} 蓝票")
                    # 同一货架可能有多张票。保留读清的价格，但不可为此刷掉未读清的票。
                    confirmed_ticket = MerchantScan(
                        MerchantResult(f"blue_ticket_{price}"),
                        incomplete_ticket=len(detected_prices) != len(tickets),
                    )

        if confirmed_ticket is not None and not _shards_incomplete(shards):
            return replace(confirmed_ticket, special_shards=shards)

    if confirmed_ticket is not None:
        return replace(confirmed_ticket, special_shards=shards)
    if not saw_frame:
        return MerchantScan(MerchantResult.ERROR)
    if saw_blue_ticket:
        print("[WARN] 看见蓝票图标但无法确认价格；为保护蓝票不会刷新")
        return MerchantScan(MerchantResult.UNKNOWN_PRICE, shards)
    print("当前货架没有识别到蓝票")
    return MerchantScan(MerchantResult.NO_BLUE_TICKET, shards)


def _refresh_merchant_shop(before_confirm=None) -> RefreshState:
    refresh_state, refresh_rect = _wait_for_refresh_state(
        "神秘商店刷新状态",
        PAGE_WAIT_SECONDS,
    )
    if refresh_state is RefreshState.ERROR or refresh_rect is None:
        return RefreshState.ERROR
    if refresh_state is RefreshState.USED:
        print("神秘商店今天已经刷新过，本账号不再刷新")
        return RefreshState.USED

    _click_rect(refresh_rect, "刷新神秘商店")

    _, confirm, _ = _wait_for_template("confirm", "刷新确认键", CONFIRM_WAIT_SECONDS)
    if confirm is None or (before_confirm is not None and not before_confirm()):
        return RefreshState.ERROR
    # 付费确认只点一次，网络慢时继续等变暗，不能按旧画面重复提交。
    _click_rect(confirm, "刷新确认键")
    final_state, _ = _wait_for_refresh_state(
        "刷新后的神秘商店页面", PAGE_WAIT_SECONDS, expected=RefreshState.USED,
    )
    if final_state is not RefreshState.USED:
        print("[ERROR] 刷新确认后未识别到今日已刷新标志")
        return RefreshState.ERROR
    return RefreshState.REFRESHED


def _return_to_courtyard() -> bool:
    if not _wait_and_click(
        "courtyard_back",
        "返回庭院",
        RETURN_WAIT_SECONDS,
    ):
        return False
    _, main_rect, _ = _wait_for_template(
        "main",
        "庭院探索灯笼",
        RETURN_WAIT_SECONDS,
    )
    return main_rect is not None


def check_merchant_shelf(*, should_refresh=None, before_confirm=None) -> MerchantScan:
    """中控按实时价格决定是否刷新。独立运行时只刷新空货架。"""
    LOGGER.set_stage("进入神秘商店")
    utils.connect_to_mumu()
    print("开始奸商检测")

    # 1. 展开商店入口并确认进入神秘商店页。
    if not _ensure_store_menu_expanded():
        return MerchantScan(MerchantResult.ERROR)
    if not _wait_and_click("store_entry", "商店入口", ENTRY_WAIT_SECONDS):
        return MerchantScan(MerchantResult.ERROR)

    page_state = _open_merchant_page()
    if page_state is RefreshState.ERROR:
        return MerchantScan(MerchantResult.ERROR)

    LOGGER.set_stage("检测蓝票和特惠黑碎")
    scan = _detect_shelf()
    if scan.ticket is MerchantResult.ERROR:
        return scan
    if page_state is RefreshState.AVAILABLE and scan.incomplete_ticket:
        print("[WARN] 同一货架还有蓝票价格未读清，保留本次货架")
    elif page_state is RefreshState.AVAILABLE and (
        should_refresh(scan) if should_refresh is not None
        else scan.ticket is MerchantResult.NO_BLUE_TICKET and not scan.special_shards
    ):
        LOGGER.set_stage("刷新神秘商店")
        refresh_state = _refresh_merchant_shop(before_confirm)
        if refresh_state is RefreshState.ERROR:
            return MerchantScan(MerchantResult.ERROR)
        # 复核时若已变暗，旧货架的商品也不再可信。
        page_state = RefreshState.USED
        LOGGER.set_stage("复核刷新后商品")
        scan = _detect_shelf()
    uncertain = page_state is RefreshState.AVAILABLE and scan.incomplete_ticket
    scan = replace(scan, refresh_state="uncertain" if uncertain else page_state.value)

    for offer in scan.special_shards:
        count = f"{offer['count']} 张" if offer["count"] else "数量未知"
        price = f"{offer['price']} 勾玉" if offer["price"] else "价格未知"
        print(f"特惠黑碎 {count}，总价 {price}，保留当前货架")

    # 3. 返回庭院后才提交本次识别结果。
    LOGGER.set_stage("返回庭院")
    if not _return_to_courtyard():
        return MerchantScan(MerchantResult.ERROR)
    return scan


def check_merchant() -> MerchantResult:
    """兼容只使用蓝票结果的调用方。"""
    return check_merchant_shelf().ticket


def run() -> bool:
    return check_merchant() is not MerchantResult.ERROR


if __name__ == "__main__":
    try:
        success = run()
    except KeyboardInterrupt:
        print("任务已由用户中止")
        success = False
    raise SystemExit(0 if success else 1)
