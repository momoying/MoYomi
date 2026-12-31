"""拟人触控参数的取值范围、分布与点击前微延迟/冷却。"""

from __future__ import annotations

import random
import statistics
import unittest
from unittest.mock import Mock, patch

from module import humanize
from module.base.device import TaskDevice


class HumanizeTests(unittest.TestCase):
    def test_hold_duration_stays_in_range_and_varies(self):
        values = [humanize.tap_hold_ms() for _ in range(500)]
        self.assertGreaterEqual(min(values), humanize.HOLD_MIN_MS)
        self.assertLessEqual(max(values), humanize.HOLD_MAX_MS)
        self.assertGreater(len(set(values)), 20)

    def test_disabled_keeps_instant_tap_uniform_points_and_no_delay(self):
        with patch.object(humanize, "ENABLED", False):
            self.assertEqual(humanize.tap_hold_ms(), 0)
            self.assertEqual(humanize.pre_click_delay_s(last_click_at=10.0, now=10.01), 0.0)
            random.seed(1)
            points = [humanize.normal_int(0, 100) for _ in range(200)]
        self.assertTrue(all(0 <= point <= 100 for point in points))

    def test_points_stay_inside_rect_and_cluster_near_center(self):
        random.seed(7)
        rect = (100, 200, 300, 260)
        points = [TaskDevice.random_point(rect, inset=5) for _ in range(2000)]
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        self.assertTrue(all(105 <= x <= 295 for x in xs))
        self.assertTrue(all(205 <= y <= 255 for y in ys))
        self.assertLess(abs(statistics.mean(xs) - 200), 4)
        inner = sum(150 <= x <= 250 for x in xs) / len(xs)
        # n=3 平均在中心一半宽度内的占比明显高于均匀分布 (~0.53)
        self.assertGreater(inner, 0.7)

    def test_degenerate_range_returns_single_value(self):
        self.assertEqual(humanize.normal_int(5, 5), 5)
        self.assertIs(humanize.gaussian_int, humanize.normal_int)

    def test_pre_click_delay_respects_range_and_min_interval(self):
        values = [humanize.pre_click_delay_s() for _ in range(500)]
        self.assertGreaterEqual(min(values), humanize.PRE_DELAY_MIN_S)
        self.assertLessEqual(max(values), humanize.PRE_DELAY_MAX_S)
        self.assertGreater(len(set(round(v, 4) for v in values)), 20)

        # 刚点完紧接着再点，应补足到最小点击间隔（含随机抖动）
        cooldown = humanize.pre_click_delay_s(last_click_at=100.0, now=100.0)
        self.assertGreaterEqual(cooldown, humanize.MIN_CLICK_INTERVAL_S)
        self.assertLessEqual(cooldown, humanize.MIN_CLICK_INTERVAL_S + humanize.CLICK_INTERVAL_JITTER_S)

    def test_task_device_click_honors_pre_delay_flag(self):
        backend = Mock(adb_click=Mock(return_value=True))
        device = TaskDevice(backend)
        with patch("module.base.device.time.sleep") as sleep, \
                patch.object(humanize, "pre_click_delay_s", return_value=0.12):
            device.click(10, 20, pre_delay=False)
            sleep.assert_not_called()
            device.click(10, 20, pre_delay=True)
            sleep.assert_called_once_with(0.12)
        self.assertEqual(backend.adb_click.call_count, 2)


if __name__ == "__main__":
    unittest.main()
