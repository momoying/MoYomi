"""拟人触控参数：按压时长、落点分布与点击前微延迟/最小间隔。

只提供数值，不依赖设备；真正发送触控的模块决定如何使用。
将 ENABLED 设为 False 即可回到原来的“瞬时点击 + 均匀落点 + 无点击延迟”。
"""

from __future__ import annotations

import math
import random

ENABLED = True

# 单次点击的按压时长（毫秒）：对数正态偏态分布，截断到常见手指点按范围。
# 目前仅对 Minitouch 生效（参考 OAS），ADB 保持原生 input tap。
HOLD_MEDIAN_MS = 80
HOLD_SIGMA = 0.30
HOLD_MIN_MS = 45
HOLD_MAX_MS = 160

# 点击前微延迟（秒）：对数正态偏态分布，参考 MAA pre_delay 思路。
PRE_DELAY_MEDIAN_S = 0.08
PRE_DELAY_SIGMA = 0.35
PRE_DELAY_MIN_S = 0.04
PRE_DELAY_MAX_S = 0.18

# 最小点击间隔（秒）：两次点击之间至少间隔基础值 + 随机抖动，参考 OAS 点击冷却。
MIN_CLICK_INTERVAL_S = 0.18
CLICK_INTERVAL_JITTER_S = 0.08


def tap_hold_ms() -> int:
    """返回本次点击的按压时长；关闭拟人时返回 0（表示不额外按住）。"""
    if not ENABLED:
        return 0
    value = random.lognormvariate(math.log(HOLD_MEDIAN_MS), HOLD_SIGMA)
    return int(round(min(HOLD_MAX_MS, max(HOLD_MIN_MS, value))))


def normal_int(low: int, high: int, n: int = 3) -> int:
    """参考 OAS random_normal_distribution_int：在 [low, high] 内取 n 次均匀随机平均，近似正态分布且不越界。"""
    if low >= high:
        return int(low)
    if not ENABLED:
        return random.randint(low, high)
    total = sum(random.uniform(low, high) for _ in range(max(1, int(n))))
    value = round(total / max(1, int(n)))
    return int(min(high, max(low, value)))


# 兼容旧名称。
gaussian_int = normal_int


def pre_click_delay_s(
    last_click_at: float | None = None,
    now: float | None = None,
) -> float:
    """返回本次点击前应等待的秒数（兼顾 pre_delay 与最小点击间隔冷却）。"""
    if not ENABLED:
        return 0.0
    delay = random.lognormvariate(math.log(PRE_DELAY_MEDIAN_S), PRE_DELAY_SIGMA)
    delay = min(PRE_DELAY_MAX_S, max(PRE_DELAY_MIN_S, delay))
    if last_click_at is not None and now is not None:
        min_interval = MIN_CLICK_INTERVAL_S + random.uniform(0.0, CLICK_INTERVAL_JITTER_S)
        remaining = min_interval - (now - last_click_at)
        if remaining > delay:
            delay = remaining
    return delay
