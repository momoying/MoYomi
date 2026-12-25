"""协战和剧情共用的结算操作，设备和日志跟随当前任务。"""

import random
import time

from module.base.device import TaskDevice
from tasks.CoopReward.assets import CoopRewardAssets as ASSETS


def rapid_click_victory_transition(device: TaskDevice) -> int:
    """识别到胜利鼓后，在右下空白区快点一组。"""
    count = random.randint(2, 3)
    for index in range(count):
        x, y = device.random_point(ASSETS.VICTORY_TRANSITION_CLICK_AREA, inset=0)
        if device.logger:
            device.logger.debug("胜利过渡", f"右下角快速点击 {index + 1}/{count} ({x}, {y})")
        device.click(x, y)
        if index + 1 < count:
            time.sleep(random.uniform(0.1, 0.3))
    return count


def click_random_finish_side(device: TaskDevice) -> None:
    """奖励页只点一次空白，下一帧重新识别后再决定是否补点。"""
    side, area = random.choice(tuple(ASSETS.FINISH_BLANK_AREAS.items()))
    x, y = device.random_point(area, inset=0)
    if device.logger:
        device.logger.debug("战斗结算", f"点击 {side}空白区域 ({x}, {y})")
    device.click(x, y)
