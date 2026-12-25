"""剧情识别回归，只使用本地模板和模拟画面，不连接设备。"""

import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import get_ident
from unittest.mock import Mock, patch

import cv2
import numpy as np

from tasks.StorySkip import story_skip as story
from tasks.StorySkip.assets import RES_DIR
from tasks.CoopReward.assets import CoopRewardAssets


def place(frame, name, x, y):
    return place_file(frame, RES_DIR / (name + ".png"), x, y)


def place_file(frame, path, x, y):
    data = path.read_bytes()
    tile = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    h, w = tile.shape[:2]
    frame[y:y+h, x:x+w] = tile
    return x, y, x+w, y+h


def draw_bubble(frame, x, y, offsets=(-13, 0, 13)):
    cv2.circle(frame, (x, y-1), 27, (85, 185, 240), 2)
    for dx in offsets:
        cv2.circle(frame, (x+dx, y), 3, (206, 207, 218), -1)


class StorySkipTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.full((720, 1280, 3), (60, 35, 30), np.uint8)
        self.click = self.enterContext(patch.object(story.DEVICE, "click"))
        self.enterContext(patch.object(story, "print"))

    def assert_action(self, action, rect):
        self.click.reset_mock()
        self.assertEqual(story.process_frame(self.frame), action)
        self.click.assert_called_once()
        x, y = self.click.call_args.args
        self.assertTrue(rect[0] <= x < rect[2] and rect[1] <= y < rect[3], (x, y))

    def test_courtyard_dialogue_precedes_persistent_bubble(self):
        draw_bubble(self.frame, 860, 276)
        self.assert_action("dialog_bubble", (848, 268, 873, 285))
        rect = place(self.frame, "dialogue_skip", 838, 556)
        self.assert_action("dialogue_skip", rect)

    def test_clipped_question_mark_on_either_edge(self):
        # 先放在加宽的画布上，再按屏幕边界裁掉部分字形和外圈。
        for cx in (0, 5, 1278, 1279):
            with self.subTest(cx=cx):
                canvas = np.full((720, 1380, 3), 30, np.uint8)
                cv2.circle(canvas, (cx + 50, 249), 27, (85, 185, 240), 2)
                place(canvas, "unknown_symbol", cx + 50 - 12, 232)
                self.frame = canvas[:, 50:1330].copy()
                self.assert_action("unknown_symbol", (max(5, cx-12), 232, min(1275, cx+13), 269))

    def test_question_mark_fallback_requires_edge_and_ring(self):
        place(self.frame, "unknown_symbol", 550, 232)
        self.assert_action("unknown_symbol", (550, 232, 575, 269))
        self.frame[:, 564:] = 30
        self.frame[:, -14:] = self.frame[:, 550:564]
        cv2.circle(self.frame, (562, 249), 27, (85, 185, 240), 2)
        self.click.reset_mock()
        self.assertIsNone(story.process_frame(self.frame))
        self.click.assert_not_called()

    def test_challenge_relocates_from_one_edge_to_the_other_then_inside(self):
        canvas = np.full((720, 1400, 3), 30, np.uint8)
        place(canvas, "challenge", 1241 + 60, 45)
        self.frame = canvas[:, 60:1340].copy()
        self.assert_action("challenge", (1241, 45, 1275, 113))
        canvas.fill(30)
        place(canvas, "challenge", 60 - 29, 270)
        self.frame = canvas[:, 60:1340].copy()
        self.assert_action("challenge", (5, 270, 30, 338))
        self.click.reset_mock()
        self.assertTrue(story.process_challenge_confirmation_frame(self.frame))
        self.click.assert_called_once()
        x, y = self.click.call_args.args
        self.assertTrue(5 <= x < 30 and 270 <= y < 338)
        self.frame.fill(30)
        rect = place(self.frame, "challenge", 550, 300)
        self.click.reset_mock()
        self.assertTrue(story.process_challenge_confirmation_frame(self.frame))
        self.click.assert_called_once()
        x, y = self.click.call_args.args
        self.assertTrue(rect[0] <= x < rect[2] and rect[1] <= y < rect[3])
        self.frame.fill(30)
        self.assertFalse(story.process_challenge_confirmation_frame(self.frame))
        self.click.assert_called_once()

    def test_grouped_detection_uses_one_frame_and_clicks_only_on_caller(self):
        draw_bubble(self.frame, 390, 265)
        place(self.frame, "dialogue_skip", 838, 556)
        place(self.frame, "confirm_skip_small", 665, 425)
        caller = get_ident()
        workers = set()
        original = story.DEVICE.match_asset

        def match(asset, *, frame):
            self.assertIs(frame, self.frame)
            self.assertNotIn(asset.name, ("challenge", "unknown_symbol", "tianyan"))
            workers.add(get_ident())
            return original(asset, frame=frame)

        self.click.side_effect = lambda *_: self.assertEqual(get_ident(), caller)
        with ThreadPoolExecutor(max_workers=3) as pool, patch.object(story.DEVICE, "match_asset", match):
            self.assertEqual(story.process_frame(self.frame, pool=pool), "confirm_skip")
            self.assertEqual(story.process_frame(self.frame, pool=pool, perform_click=False), "confirm_skip")
        self.assertTrue(workers)
        self.assertNotIn(caller, workers)
        self.click.assert_called_once()

    def test_shared_victory_clicks_only_one_burst(self):
        place_file(self.frame, CoopRewardAssets.I_VICTORY_TRANSITION.file, 560, 160)
        with patch("tasks.CoopReward.settlement.time.sleep"):
            self.assertEqual(story.process_battle_frame(self.frame), "victory")
            count = self.click.call_count
            self.assertIn(count, (2, 3))
            self.assertEqual(story.process_battle_frame(self.frame, transition_clicked=True), "victory")
            self.assertEqual(self.click.call_count, count)
        left, top, right, bottom = CoopRewardAssets.VICTORY_TRANSITION_CLICK_AREA
        for click in self.click.call_args_list:
            x, y = click.args
            self.assertTrue(left <= x <= right and top <= y <= bottom)

    def test_reward_without_drum_uses_sides(self):
        for asset in (CoopRewardAssets.I_WIN, story.ASSETS.I_BATTLE_REWARD):
            with self.subTest(asset=asset.name):
                self.frame.fill(25)
                place_file(self.frame, asset.file, 540, 420)
                self.click.reset_mock()
                self.assertEqual(story.process_battle_frame(self.frame), "reward")
                self.click.assert_called_once()
                x, y = self.click.call_args.args
                self.assertTrue(any(
                    l <= x <= r and t <= y <= b
                    for l, t, r, b in CoopRewardAssets.FINISH_BLANK_AREAS.values()
                ))

    def test_missed_prepare_and_gap_before_reward(self):
        drum, reward = self.frame.copy(), self.frame.copy()
        place_file(drum, CoopRewardAssets.I_VICTORY_TRANSITION.file, 560, 160)
        place_file(reward, CoopRewardAssets.I_WIN.file, 540, 420)
        frames = [self.frame, drum, drum, self.frame, drum, reward, reward, self.frame, self.frame]
        stop = Mock()
        stop.is_set.side_effect = [False] * len(frames) + [True]
        self.enterContext(patch.dict(story.utils.config))
        self.enterContext(patch.object(story.utils, "connect_to_mumu", return_value=True))
        self.enterContext(patch.object(story.utils, "probe_game"))
        self.enterContext(patch.object(story.DEVICE, "screenshot", side_effect=frames))
        self.enterContext(patch.object(story, "process_frame", side_effect=["challenge", None, "story_skip"]))
        self.enterContext(patch.object(story, "process_challenge_confirmation_frame", return_value=False))
        self.enterContext(patch.object(story, "process_battle_prepare_frame", return_value=False))
        burst = self.enterContext(patch.object(story, "rapid_click_victory_transition"))
        self.assertTrue(story.run(stop_event=stop))
        burst.assert_called_once_with(story.DEVICE)
        self.assertEqual(self.click.call_count, 2)
        self.assertEqual(story.utils.config["screenshot_speed"], story.SCREENSHOT_INTERVAL)

    def test_both_story_buttons_and_foreground_confirmation(self):
        for icon, confirm in (("story_skip", "confirm_skip_small"), ("story_skip_large", "confirm_skip")):
            with self.subTest(icon=icon):
                self.frame.fill(20)
                self.assert_action("story_skip", place(self.frame, icon, 1198, 41))
                self.assert_action("confirm_skip", place(self.frame, confirm, 665, 425))

    def test_dots_require_outer_ring_in_both_backgrounds(self):
        for name, dx, dy in [("dialog_bubble", 19, 17), ("dialog_bubble2", 17, 6)]:
            with self.subTest(name=name):
                self.frame.fill(30)
                place(self.frame, name, 500-dx, 300-dy)
                self.assertIsNone(story._find_bubble(self.frame)[1])
                cv2.circle(self.frame, (500, 299), 27, (95, 180, 212), 2)
                self.assert_action("dialog_bubble", (488, 292, 513, 309))

    def test_clipping_is_only_allowed_at_screen_edges(self):
        for x in (8, 1272):
            with self.subTest(x=x):
                self.frame.fill(40)
                draw_bubble(self.frame, x, 246)
                self.assert_action("dialog_bubble", (max(0, x-12), 238, min(1280, x+13), 255))
        self.frame.fill(40)
        draw_bubble(self.frame, 600, 250, (-13, 0))
        draw_bubble(self.frame, 800, 250, (-9, 0, 9))
        draw_bubble(self.frame, 1220, 34)
        self.assertIsNone(story._find_bubble(self.frame)[1])
