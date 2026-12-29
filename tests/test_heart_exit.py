"""同心队退出回归：真实弹窗模板匹配、单次点击和失败停止。"""

import unittest
import threading
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from module.assets import CommonUIAssets, StartupAssets
from module import recovery
from tasks.Exp.assets import ExpMonsterAssets
from tasks.HeartTeam import heart_team as heart
from tasks.Mail.assets import MailAssets
from tasks.Merchant.assets import MerchantAssets


class HeartExitTests(unittest.TestCase):
    def setUp(self):
        self.clock = 0.0
        self.enterContext(patch.object(heart.time, "monotonic", side_effect=lambda: self.clock))
        self.enterContext(patch.object(heart.time, "sleep", side_effect=self.advance))
        self.enterContext(patch.object(heart, "print"))

    def advance(self, seconds):
        self.clock += seconds

    def test_latest_confirm_matches_reported_exit_dialog_and_all_normal_confirm_routes(self):
        crop = cv2.imread(str(Path(__file__).parent / "fixtures" / "heart_exit_confirm.png"))
        self.assertIsNotNone(crop)
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame[350:520, 600:900] = crop
        score, rect = heart._match(frame, "confirm")
        self.assertIsNotNone(rect)
        self.assertGreaterEqual(score, heart.ASSETS.I_CONFIRM.threshold)
        self.assertEqual(recovery._detect_state(frame)[0], "exit_confirm")
        for asset in (
            heart.ASSETS.I_CONFIRM,
            heart.ASSETS.I_RESERVE_CONFIRM,
            StartupAssets.I_EXIT_CONFIRM,
            ExpMonsterAssets.I_EXIT_CONFIRM,
            MerchantAssets.I_CONFIRM,
            MailAssets.I_CONFIRM,
        ):
            self.assertEqual(asset.file, CommonUIAssets.I_CONFIRM.file)

    def test_confirm_that_remains_visible_is_not_clicked_again(self):
        rect = (660, 402, 850, 476)
        self.enterContext(patch.object(heart, "_take_frame", return_value=object()))
        self.enterContext(patch.object(heart, "_match", return_value=(0.95, rect)))
        click = self.enterContext(patch.object(heart, "_click_rect"))

        self.assertFalse(heart._click_and_confirm("confirm", "退出确认", rect, 2.0))
        click.assert_called_once_with(rect, "退出确认")

    def test_normal_exit_handles_both_confirm_dialogs_with_one_click_each(self):
        state = ["challenge"]
        actions = []
        visible = {
            "challenge": "back",
            "panel_confirm": "confirm",
            "gathering": "exit_team",
            "gather_confirm": "confirm",
            "courtyard": "main",
        }
        next_state = {
            "challenge": "panel_confirm",
            "panel_confirm": "gathering",
            "gathering": "gather_confirm",
            "gather_confirm": "courtyard",
        }

        def click(rect, label):
            actions.append(visible[state[0]])
            state[0] = next_state[state[0]]

        self.enterContext(patch.object(heart, "_take_frame", side_effect=lambda **kwargs: state[0]))
        self.enterContext(patch.object(
            heart, "_match", side_effect=lambda frame, name:
            (0.95, (20, 20, 70, 70)) if name == visible[frame] else (0.0, None),
        ))
        self.enterContext(patch.object(heart, "_click_rect", side_effect=click))
        self.enterContext(patch.object(heart, "_click_exit_team_center", side_effect=click))

        self.assertTrue(heart._leave_team_to_courtyard())
        self.assertEqual(actions, ["back", "confirm", "exit_team", "confirm"])
        self.assertEqual(state[0], "courtyard")

    def test_recovery_stops_after_one_back_click_when_no_confirm_or_page_change(self):
        rect = (26, 15, 75, 64)
        self.enterContext(patch.object(heart, "_take_frame", return_value=object()))
        self.enterContext(patch.object(
            heart, "_match",
            side_effect=lambda frame, name: (0.98, rect) if name == "back" else (0.0, None),
        ))
        click = self.enterContext(patch.object(heart, "_click_rect"))

        self.assertFalse(heart.recover_after_completed_battles(timeout=20.0))
        click.assert_called_once_with(rect, "战后恢复/左上角返回")
        self.assertLess(self.clock, 20.0)

    def test_exit_x_is_clicked_once_when_confirm_does_not_appear(self):
        rect = (820, 20, 885, 85)
        click = self.enterContext(patch.object(heart, "_click_exit_team_center"))
        self.enterContext(patch.object(heart, "_take_frame", return_value=object()))
        self.enterContext(patch.object(heart, "_match", return_value=(0.0, None)))

        self.assertFalse(heart._click_exit_team_and_confirm(exit_rect=rect, label="退出集结"))
        click.assert_called_once_with(rect, "退出集结")

    def test_borderless_confirmation_requires_reserve_prompt_for_member(self):
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        tile = cv2.imdecode(np.frombuffer(heart.ASSETS.I_EXIT_CONFIRM_TEXT.file.read_bytes(), np.uint8), 1)
        frame[420:458, 704:804] = tile
        self.assertEqual(heart._match(frame, "confirm")[1], (704, 420, 804, 458))
        self.assertIsNone(heart._match(frame, "reserve_confirm")[1])
        prompt = cv2.imdecode(np.frombuffer(heart.ASSETS.I_RESERVE_PROMPT.file.read_bytes(), np.uint8), 1)
        frame[315:347, 508:634] = prompt
        self.assertEqual(heart._match(frame, "reserve_confirm")[1], (704, 420, 804, 458))

    def test_reserve_ignores_dimmed_button_and_waits_for_updated_value(self):
        tile = cv2.imdecode(np.frombuffer(heart.ASSETS.I_ONE_CLICK_RESERVE.file.read_bytes(), np.uint8), 1)
        page = np.zeros((720, 1280, 3), dtype=np.uint8)
        h, w = tile.shape[:2]
        page[490:490+h, 1180:1180+w] = tile
        self.enterContext(patch.object(heart, "_take_frame", side_effect=[page // 2, page, page]))
        read = self.enterContext(patch.object(heart, "_read_reserved_stamina",
                                              side_effect=[(332, 400), (400, 400)]))
        self.assertEqual(heart._wait_for_reserved_stamina(previous=(332, 400)), (400, 400))
        self.assertEqual(read.call_count, 2)

    def test_reserve_count_follows_gap_and_stops_if_balance_stalls(self):
        for readings, count, warn in (
            ([400], 0, False),
            ([332, 400], 1, False),
            ([232, 332, 400], 2, False),
            ([0, 100, 200, 300, 400], 4, False),
            ([100, 400], 1, False),
            ([200, 200], 1, True),
        ):
            with (
                self.subTest(readings=readings),
                patch.object(heart, "_wait_and_click", return_value=True) as click,
                patch.object(heart, "_wait_for_reserved_stamina", side_effect=[(n, 400) for n in readings]),
                patch.object(heart, "_return_member_to_courtyard", return_value=True),
            ):
                warnings = []
                self.assertTrue(heart._run_member_reserve(on_warning=warnings.append))
                self.assertEqual(bool(warnings), warn)
                self.assertEqual([c.args[0] for c in click.call_args_list],
                                 ["reserve"] + ["one_click_reserve", "reserve_confirm"] * count)

    def test_member_back_once_per_visible_page(self):
        frames = iter([{"back"}, {"one_click_reserve", "back"}, {"one_click_reserve", "back"},
                       {"reserve", "back"}, {"reserve", "back"}, {"heart_team", "back"}, {"main"}])
        self.enterContext(patch.object(heart, "_take_frame", side_effect=lambda **kwargs: next(frames)))
        self.enterContext(patch.object(heart, "_match", side_effect=lambda frame, name:
            (0.95, (20, 20, 70, 70)) if name in frame else (0.0, None)))
        click = self.enterContext(patch.object(heart, "_click_rect"))
        self.assertTrue(heart._return_member_to_courtyard())
        self.assertEqual(click.call_count, 3)

    def test_awakening_rally_follows_text_across_rows(self):
        tile = cv2.imdecode(np.frombuffer(heart.ASSETS.I_AWAKENING_RALLY.file.read_bytes(), np.uint8), 1)
        for y in (324, 406, 488):
            with self.subTest(y=y):
                frame = np.zeros((720, 1280, 3), dtype=np.uint8)
                frame[y:y+36, 530:590] = tile
                self.assertEqual(heart._match(frame, "awakening_rally")[1], (530, y, 590, y+36))

    def test_delayed_banner_and_single_frame_confirm(self):
        frames = iter([{"main"}, {"main", "exit_team"}, {"confirm", "exit_team"},
                       {"rally", "back"}, {"rally", "back"}, set(), {"main"}])
        self.enterContext(patch.object(heart, "_take_frame", side_effect=lambda **kwargs: next(frames)))
        self.enterContext(patch.object(heart, "_match", side_effect=lambda frame, name:
            (0.95, (20, 20, 70, 70)) if name in frame else (0.0, None)))
        click_x = self.enterContext(patch.object(heart, "_click_exit_team_center"))
        click = self.enterContext(patch.object(heart, "_click_rect"))
        self.assertTrue(heart._cleanup_stale_gathering_before_start())
        click_x.assert_called_once()
        self.assertEqual([c.args[1] for c in click.call_args_list],
                         ["重试前清理/退出组队确认", "重试前清理/集结页返回"])

    def test_existing_exit_dialog_precedes_background_courtyard_and_banner(self):
        frames = iter([{"main", "exit_team", "exit_gathering_prompt", "confirm"}, {"main"}, {"main"}])
        self.enterContext(patch.object(heart, "_take_frame", side_effect=lambda **kwargs: next(frames)))
        self.enterContext(patch.object(heart, "_match", side_effect=lambda frame, name:
            (0.95, (20, 20, 70, 70)) if name in frame else (0.0, None)))
        click_x = self.enterContext(patch.object(heart, "_click_exit_team_center"))
        click = self.enterContext(patch.object(heart, "_click_rect"))
        self.assertTrue(heart._cleanup_stale_gathering_before_start())
        click_x.assert_not_called()
        click.assert_called_once()

    def test_recovery_exit_steps_share_outer_deadline(self):
        state = ["gathering"]
        actions = []
        visible = {"gathering": "exit_team", "dialog": "confirm", "missing_back": None}

        def click_x(*args):
            actions.append("exit_team")
            state[0] = "dialog"

        def click_confirm(*args):
            actions.append("confirm")
            state[0] = "missing_back"

        self.enterContext(patch.object(heart, "_take_frame", side_effect=lambda **kwargs: state[0]))
        self.enterContext(patch.object(
            heart, "_match", side_effect=lambda frame, name:
            (0.95, (20, 20, 70, 70)) if name == visible[frame] else (0.0, None),
        ))
        self.enterContext(patch.object(heart, "_click_exit_team_center", side_effect=click_x))
        self.enterContext(patch.object(heart, "_click_rect", side_effect=click_confirm))

        self.assertFalse(heart.recover_after_completed_battles(timeout=2.0))
        self.assertEqual(actions, ["exit_team", "confirm"])
        self.assertLessEqual(self.clock, 2.0)

    def test_recovery_stops_inside_exit_steps_without_clicking_confirm(self):
        stop = threading.Event()
        self.enterContext(patch.object(heart, "_take_frame", return_value=object()))
        self.enterContext(patch.object(
            heart, "_match", side_effect=lambda frame, name:
            (0.95, (20, 20, 70, 70)) if name in {"exit_team", "confirm"} else (0.0, None),
        ))
        # 从已识别的退出叉号进入内部流程，点击后立即收到停止请求。
        self.enterContext(patch.object(heart, "_click_exit_team_center", side_effect=lambda *args: stop.set()))
        click = self.enterContext(patch.object(heart, "_click_rect"))
        self.assertFalse(heart._exit_gathering_to_courtyard(
            exit_rect=(20, 20, 70, 70), deadline=2.0, stop_event=stop,
        ))
        click.assert_not_called()
        self.assertEqual(self.clock, 0.0)

    def test_generic_fallback_receives_only_remaining_timeout(self):
        self.enterContext(patch.object(heart, "_take_frame", return_value=object()))
        self.enterContext(patch.object(heart, "_match", return_value=(0.0, None)))
        fallback = self.enterContext(patch.object(heart, "recover_to_courtyard", return_value=False))

        self.assertFalse(heart.recover_after_completed_battles(timeout=5.0, fallback=fallback))
        fallback.assert_called_once_with(None, timeout=2.0)

    def test_expired_deadline_does_not_start_an_exit_click(self):
        click = self.enterContext(patch.object(heart, "_click_exit_team_center"))
        self.assertFalse(heart._exit_gathering_to_courtyard(
            exit_rect=(20, 20, 70, 70), deadline=0.0,
        ))
        click.assert_not_called()


if __name__ == "__main__":
    unittest.main()
