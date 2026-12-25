"""斗技掉分，1280×720。每次开战前以大厅分数为准。"""
import re
import time

import cv2

from module import automation
from module.base.device import TaskDevice
from module.ocr import OCR_LOCK, create_ocr
from module.task_execution import TaskCancelled, check_stopped, report_failure, set_stage, report_game_stall
from tasks.DuelDrop.assets import DuelDropAssets as ASSETS


DEVICE = TaskDevice(automation)


def match(frame, name):
    return DEVICE.match_asset(ASSETS.image(name), frame=frame)


def find(frame, name):
    score, rect = match(frame, name)
    return rect if score is not None and score >= ASSETS.image(name).threshold else None


def read_score(frame, page):
    x, y, right, bottom = ASSETS.SCORE_BOXES[page]
    crop = cv2.resize(frame[y:bottom, x:right], None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    with OCR_LOCK:
        result = create_ocr(prefer_gpu=False).ocr(crop, det=False, cls=False)
    if not result or not result[0]:
        return None
    text, confidence = result[0][0]
    match = re.fullmatch(r"([0-9]{1,5})[/／]([0-9]{1,5})", "".join(text.split()))
    if not match or confidence < .95:
        return None
    score, limit = map(int, match.groups())
    return score if 0 <= score <= limit and limit > 0 else None


def run(target, stop_event=None, progress_callback=None):
    if type(target) is not int or target < 0:
        raise ValueError("目标分数必须为非负整数")
    wins = losses = 0
    score = None
    last_progress = None

    def progress(stage):
        nonlocal last_progress
        current = (stage, score, wins, losses)
        if current != last_progress:
            set_stage(stage)
            if progress_callback:
                progress_callback(*current)
            last_progress = current

    def check():
        check_stopped()
        if stop_event is not None and stop_event.is_set():
            raise TaskCancelled()

    def tap(rect, label):
        check()
        point = DEVICE.random_point(rect, inset=12)
        if DEVICE.click(*point, retry_on_failure=False) is False:
            report_failure(f"点击{label}失败")
            return False
        print(f"{label} · {point}")
        return True

    phase = "lobby"
    candidate = None
    next_tap = 0
    deadline = time.monotonic() + 45
    progress("识别大厅分数")
    while True:
        check()
        if time.monotonic() >= deadline:
            report_game_stall(f"{last_progress[0]}超时")
            return False
        frame = DEVICE.screenshot()
        if frame is None or frame.shape[:2] != (720, 1280):
            report_failure("请检查模拟器截图及 1280×720 分辨率")
            return False
        now = time.monotonic()
        if phase == "lobby":
            fight = find(frame, "fight") if find(frame, "lobby") else None
            value = read_score(frame, "lobby") if fight else None
            check()
            if value is not None and candidate == value:
                score = value
                print(f"当前 {score} 分 · 目标 {target} 分")
                if score <= target:
                    progress("已达目标")
                    return True
                if not tap(fight, "战"):
                    return False
                phase = "matching"
                progress("等待匹配")
                deadline = time.monotonic() + 120
            candidate = value
        elif phase in ("matching", "exiting", "confirmed"):
            # 确认框背后的退出图标仍然可见。确认后短暂回到选人画面时不再点退出。
            question_score, _ = match(frame, "question")
            if question_score is not None and question_score >= ASSETS.I_QUESTION.threshold:
                confirm = find(frame, "confirm") or find(frame, "confirm_pressed")
                if confirm and (phase != "confirmed" or now >= next_tap):
                    if not tap(confirm, "确认退出"):
                        return False
                    if phase != "confirmed":
                        deadline = now + 30
                    phase = "confirmed"
                    next_tap = now + 1
                    progress("等待斗技结算")
            # 对方可能先退出，此时还没出现过我方的退出确认框。
            elif (victory := find(frame, "victory_drum")) or find(frame, "drum"):
                result_drum = "victory_drum" if victory else "drum"
                if not tap(ASSETS.C_RESULT_BLANK.area, "点击空白处退出结算"):
                    return False
                next_tap = time.monotonic() + 1.2
                if victory:
                    wins += 1
                else:
                    losses += 1
                score = read_score(frame, "result")
                if score is None:
                    score = read_score(frame, "guatai")
                outcome = "胜利" if victory else "失败"
                detail = f"{score} 分" if score is not None else "回大厅复核分数"
                print(f"第 {wins + losses} 场 · {outcome} · {detail}")
                phase = "returning"
                progress("等待返回大厅")
                deadline = time.monotonic() + 30
            # 弹窗展开时标题被压扁，弱匹配只拦截退出，不授权点击确认。
            elif (phase != "confirmed" and now >= next_tap
                  and (question_score is None or question_score < .70)):
                exit_button = (find(frame, "exit") or find(frame, "arena_exit")
                               or find(frame, "arena_exit_pressed"))
                if exit_button:
                    if not tap(exit_button, "退出战斗"):
                        return False
                    if phase == "matching":
                        deadline = now + 20
                    phase = "exiting"
                    next_tap = now + .8
                    progress("等待退出确认")
        elif phase == "returning":
            if find(frame, "lobby") and find(frame, "fight"):
                phase = "lobby"
                candidate = read_score(frame, "lobby")
                deadline = time.monotonic() + 15
                progress("复核大厅分数")
            elif now >= next_tap and find(frame, result_drum):
                if not tap(ASSETS.C_RESULT_BLANK.area, "点击空白处退出结算"):
                    return False
                next_tap = time.monotonic() + 1.2
        interval = .08 if phase in ("matching", "exiting") else .2
        if stop_event is None:
            time.sleep(interval)
        elif stop_event.wait(interval):
            raise TaskCancelled()
