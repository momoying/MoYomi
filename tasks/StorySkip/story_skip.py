"""独立剧情跳过脚本"""

from __future__ import annotations

import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from typing import Optional, Tuple

import cv2
import numpy as np


SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from module import automation as utils
from module.base.assets import ImageAsset
from module.base.device import TaskDevice
from module.logging import TaskLogger
from module.task_execution import report_game_stall
from tasks.CoopReward.settlement import click_random_finish_side, rapid_click_victory_transition


LOGGER = TaskLogger("剧情跳过")
DEVICE = TaskDevice(utils, LOGGER)
print = LOGGER.legacy_print


from tasks.StorySkip.assets import StoryAction, StorySkipAssets

ASSETS = StorySkipAssets
BATTLE_PREPARE_TEMPLATE = ASSETS.BATTLE_PREPARE_TEMPLATE
BATTLE_PREPARE_THRESHOLD = ASSETS.BATTLE_PREPARE_THRESHOLD
BATTLE_PREPARE_REGION = ASSETS.BATTLE_PREPARE_REGION
ACTIONS = ASSETS.ACTIONS

SCREENSHOT_INTERVAL = 1
BATTLE_SCREENSHOT_INTERVAL = 3.0
SETTLEMENT_INTERVAL = 0.5
utils.config["screenshot_speed"] = SCREENSHOT_INTERVAL


Rect = Tuple[int, int, int, int]
Point = Tuple[int, int]
Match = Tuple[StoryAction, float, Rect]


def _ring_coverage(frame, x: int, y: int) -> float:
    """比较外圈与内侧的亮度，允许高光旋转和左右边缘被裁掉。"""
    angles = np.linspace(0, 2 * np.pi, 48, endpoint=False)
    radii = np.array((19, 20, *ASSETS.RING_RADII))[:, None]
    xs = np.rint(x + radii * np.cos(angles)).astype(int)
    ys = np.rint(y - 1 + radii * np.sin(angles)).astype(int)
    visible = ((xs >= 0) & (xs < frame.shape[1]) & (ys >= 0) & (ys < frame.shape[0])).all(axis=0)
    if visible.sum() < len(angles) // 2:
        return 0.0
    # 金色高光在红通道最稳定，比较同一方向的内外采样点以排除亮背景。
    red = frame[ys[:, visible], xs[:, visible], 2]
    rim = red[2:].max(axis=0)
    return float(((rim > 150) & (rim - red[:2].mean(axis=0) > 35)).mean())


def _find_bubble(frame) -> Tuple[Optional[float], Optional[Rect]]:
    """按三个圆点的大小、间距和外圈定位，不匹配气泡内透出的场景。"""
    (left, top), (right, bottom) = ASSETS.BUBBLE_REGION
    roi = frame[top:bottom, left:right]
    if not roi.size:
        return None, None
    mask = cv2.inRange(roi, *ASSETS.DOT_COLOR_RANGE)
    _, _, stats, centers = cv2.connectedComponentsWithStats(mask)
    _, _, widths, heights, areas = stats.T
    dots = ((widths >= 4) & (widths <= 9) & (heights >= 4) & (heights <= 9)
            & (areas >= 14) & (areas <= 55))
    points = np.rint(centers[dots]).astype(int) + (left, top)
    spacing = ASSETS.DOT_SPACING
    width = frame.shape[1]
    best_score, best_rect = 0.0, None
    for x, y in points.tolist():
        row = points[np.abs(points[:, 1] - y) <= 1, 0]
        # 仅在第三个点被屏幕边界截断时允许两个点，且仍需通过圆弧复核。
        if x >= spacing and not (np.abs(row - (x - spacing)) <= 1).any():
            continue
        if x + spacing < width and not (np.abs(row - (x + spacing)) <= 1).any():
            continue
        score = _ring_coverage(frame, x, y)
        if score >= ASSETS.MIN_RING_COVERAGE and score > best_score:
            best_score = score
            best_rect = (max(0, x - 12), y - 8, min(width, x + 13), y + 9)
    return best_score, best_rect


def _find_edge_icon(frame, asset: ImageAsset) -> Tuple[Optional[float], Optional[Rect]]:
    """仅匹配至少露出半幅的图标，点击框裁到屏内可见部分。"""
    template = utils._load_template(asset.path)
    h, w = template.shape[:2]
    width = frame.shape[1]
    is_symbol = asset is ASSETS.I_UNKNOWN_SYMBOL
    # 双刀可能紧贴屏幕顶部，不能沿用气泡的纵向范围。
    (_, top), (_, bottom) = ASSETS.BUBBLE_REGION if is_symbol else asset.region
    threshold = ASSETS.EDGE_SYMBOL_THRESHOLD if is_symbol else ASSETS.EDGE_CHALLENGE_THRESHOLD
    if width < w or min(bottom, frame.shape[0]) - top < h:
        return None, None

    # 搜索带比完整模板窄一列，左边只找图标右半，右边只找左半。
    mid = w // 2
    inset = ASSETS.EDGE_CLICK_INSET
    best_score, best_rect = None, None
    for start, part, center_offset in (
        (0, template[:, mid:], 0),
        (width - w + 1, template[:, :mid + 1], mid),
    ):
        strip = frame[top:bottom, start:start + w - 1]
        matches = cv2.matchTemplate(strip, part, cv2.TM_CCOEFF_NORMED)
        _, score, _, (x, y) = cv2.minMaxLoc(matches)
        if score < threshold:
            continue
        cx, cy = start + x + center_offset, top + y + h // 2
        if is_symbol and _ring_coverage(frame, cx, cy) < ASSETS.MIN_RING_COVERAGE:
            continue
        if best_score is None or score > best_score:
            best_score = score
            best_rect = (max(inset, cx - mid), top + y, min(width - inset, cx - mid + w), top + y + h)
    return best_score, best_rect


def _match(frame, action: StoryAction) -> Tuple[Optional[float], Optional[Rect]]:
    for template in action.templates:
        score, rect = DEVICE.match_asset(template, frame=frame)
        if score is not None and rect is not None and score >= template.threshold:
            return score, rect
    return None, None


def _find_skip(frame) -> Optional[Match]:
    for action in ASSETS.SKIP_ACTIONS:
        score, rect = _match(frame, action)
        if rect is not None:
            return action, score, rect
    return None


def _find_interaction(frame) -> Optional[Match]:
    score, rect = _find_bubble(frame)
    if rect is not None:
        return ASSETS.BUBBLE, score, rect
    for action in (ASSETS.SYMBOL, ASSETS.CHALLENGE):
        score, rect = _find_edge_icon(frame, action.templates[0])
        if rect is not None:
            return action, score, rect
    return None


def _detect_story(frame, pool: ThreadPoolExecutor) -> Optional[Match]:
    """工作线程只读同一帧，主线程按优先级选择结果，不按完成先后抢点。"""
    confirmations = [
        pool.submit(DEVICE.match_asset, template, frame=frame)
        for template in ASSETS.CONFIRM.templates
    ]
    skip = pool.submit(_find_skip, frame)
    interaction = _find_interaction(frame)
    # 收齐本帧结果后再操作，避免旧帧任务积压或漏报识别异常。
    scores = [job.result() for job in confirmations]
    skipped = skip.result()
    for template, (score, rect) in zip(ASSETS.CONFIRM.templates, scores):
        if score is not None and rect is not None and score >= template.threshold:
            return ASSETS.CONFIRM, score, rect
    if skipped or interaction:
        return skipped or interaction

    # 仅在快速检查没有命中时并发执行开销较大的全屏匹配。
    results = list(pool.map(lambda action: _match(frame, action), ASSETS.FULL_ACTIONS))
    for action, (score, rect) in zip(ASSETS.FULL_ACTIONS, results):
        if rect is not None:
            return action, score, rect
    return None


def _random_inner_point(rect: Rect) -> Point:
    """在识别框内部随机落点，避开按钮边缘。"""
    left, top, right, bottom = rect
    width = max(1, right - left)
    height = max(1, bottom - top)
    margin_x = min(max(2, width // 5), max(0, (width - 1) // 2))
    margin_y = min(max(2, height // 5), max(0, (height - 1) // 2))
    x1, x2 = left + margin_x, right - 1 - margin_x
    y1, y2 = top + margin_y, bottom - 1 - margin_y
    if x1 > x2:
        x1, x2 = left, max(left, right - 1)
    if y1 > y2:
        y1, y2 = top, max(top, bottom - 1)
    return random.randint(x1, x2), random.randint(y1, y2)


def process_frame(
    frame, *, perform_click: bool = True, pool: Optional[ThreadPoolExecutor] = None
) -> Optional[str]:
    """处理一帧；只返回并点击这一帧中优先级最高的动作。"""
    with nullcontext(pool) if pool is not None else ThreadPoolExecutor(max_workers=3) as workers:
        match = _detect_story(frame, workers)
    if match is None:
        return None
    action, score, rect = match
    x, y = _random_inner_point(rect)
    print(f"识别到{action.label}，匹配分数 {score:.3f}，点击 ({x}, {y})")
    if perform_click:
        DEVICE.click(x, y)
    return action.key


def process_challenge_confirmation_frame(
    frame, *, perform_click: bool = True
) -> bool:
    """确认挑战标志是否仍在；仍在时按最新匹配框重试点击。"""
    score, rect = _find_edge_icon(frame, ASSETS.I_CHALLENGE)
    if rect is None:
        score, rect = _match(frame, ASSETS.CHALLENGE)
    if rect is None:
        return False

    x, y = _random_inner_point(rect)
    print(
        f"挑战标志点击后仍可见，匹配分数 {score:.3f}，"
        f"重新点击 ({x}, {y})"
    )
    if perform_click:
        DEVICE.click(x, y)
    return True


def process_battle_frame(
    frame, *, transition_clicked: bool = False, perform_click: bool = True
) -> Optional[str]:
    """胜利鼓只快点一组。允许漏过胜利动画直接看到福袋。"""
    score, rect = _match(frame, ASSETS.VICTORY)
    if rect is not None:
        if perform_click and not transition_clicked:
            print(f"识别到胜利鼓，匹配分数 {score:.3f}，快速跳过结算动画")
            rapid_click_victory_transition(DEVICE)
        return "victory"

    score, rect = _match(frame, ASSETS.REWARD)
    if rect is not None:
        if perform_click:
            print(f"识别到战斗奖励，匹配分数 {score:.3f}，点击侧边空白区域")
            click_random_finish_side(DEVICE)
        return "reward"
    return None


def process_battle_prepare_frame(frame, *, perform_click: bool = True) -> bool:
    """全屏识别并点击准备按钮。"""
    score, rect = DEVICE.match(
        BATTLE_PREPARE_REGION[0],
        BATTLE_PREPARE_REGION[1],
        str(BATTLE_PREPARE_TEMPLATE),
        frame=frame,
    )
    if score is None or rect is None or score < BATTLE_PREPARE_THRESHOLD:
        return False

    x, y = _random_inner_point(rect)
    if perform_click:
        print(f"识别到准备，匹配分数 {score:.3f}，点击 ({x}, {y})")
        DEVICE.click(x, y)
    return True


def run(stop_event=None) -> bool:
    """按优先级跳过剧情 → 确认挑战 → 准备和领奖 → 恢复剧情检测；支持安全停止。"""
    LOGGER.set_stage("连接模拟器")
    if not utils.connect_to_mumu():
        raise RuntimeError(
            "无法连接 MuMu ADB，无法执行点击；请检查 cfg.txt 中的 adb_path 和 adb_port"
        )

    if stop_event is None:
        print("剧情跳过脚本已启动，按 Ctrl+C 停止")
    else:
        print("剧情跳过工具已启动，可在小工具页面安全停止")
    print("剧情识别顺序：" + " > ".join(action.label for action in ACTIONS))
    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="story") as pool:
        return _run_loop(stop_event, pool)


def _run_loop(stop_event, pool: ThreadPoolExecutor) -> bool:
    phase = "story"
    prepare_clicks = 0

    while stop_event is None or not stop_event.is_set():
        # 剧情可以无限等待，退到桌面时没有页面超时可触发恢复。
        utils.probe_game()
        frame = DEVICE.screenshot()
        if frame is None:
            print("[WARN] 截图失败，等待下一次检测")
            time.sleep(utils.config["screenshot_speed"])
            continue

        if phase == "challenge":
            LOGGER.set_stage("确认进入战斗")
            if process_challenge_confirmation_frame(frame):
                continue
            phase = "prepare"
            prepare_clicks = 0
            utils.config["screenshot_speed"] = BATTLE_SCREENSHOT_INTERVAL
            print("挑战标志已消失，确认进入战斗")

        if phase == "prepare":
            LOGGER.set_stage("准备战斗")
            if process_battle_prepare_frame(frame, perform_click=prepare_clicks < 3):
                if prepare_clicks >= 3:
                    report_game_stall()
                    print("[ERROR] 准备按钮点击 3 次后仍可见，任务终止")
                    return False
                prepare_clicks += 1
                continue
            if prepare_clicks:
                phase = "battle"
                print("准备按钮已消失，开始等待战斗奖励")

        # 剧情中优先处理前景对话，未命中时也允许直接从结算页接手。
        if phase == "story":
            LOGGER.set_stage("跳过剧情")
            action = process_frame(frame, pool=pool)
            if action == "challenge":
                phase = "challenge"
                print("已点击挑战，等待下一张截图确认挑战标志消失")
            if action:
                continue
        else:
            LOGGER.set_stage("等待及领取战斗奖励")

        # 自动准备或短战斗可能漏掉准备画面，同帧也检查胜利鼓和福袋。
        result = process_battle_frame(frame, transition_clicked=phase == "victory")
        if result:
            phase = result
            utils.config["screenshot_speed"] = SETTLEMENT_INTERVAL
            continue
        # 鼓和福袋之间可能有空帧，也可能快点后直接回到剧情。
        if phase == "victory":
            action = process_frame(frame, pool=pool)
            if action:
                phase = "challenge" if action == "challenge" else "story"
                utils.config["screenshot_speed"] = SCREENSHOT_INTERVAL
        if phase == "reward":
            print("战斗奖励界面已消失，恢复普通剧情检测")
            phase = "story"
            utils.config["screenshot_speed"] = SCREENSHOT_INTERVAL

    print("剧情跳过脚本已安全停止")
    return True


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        print("\n剧情跳过脚本已停止")
    except Exception as exc:
        print(f"[ERROR] {exc}")
        raise SystemExit(1)
