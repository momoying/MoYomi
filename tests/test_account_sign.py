"""登录阶段回归：系统弹窗优先，背景登录按钮不能触发误点击。"""

import unittest
from contextlib import ExitStack
from unittest.mock import call, patch

import cv2
import numpy as np

from module import startup
from module.task_execution import run_task_call
from tasks.Account import sign


class AccountSignTests(unittest.TestCase):
    def test_preferred_login_enters_current_region_without_switching(self):
        for region in ("same", "cross"):
            with (
                self.subTest(region=region),
                patch.dict(sign.REGION_NAMES, {"same": "测试同区", "cross": "测试跨区"}),
                patch.object(sign.utils, "connect_to_mumu"),
                patch.object(sign, "_wait_and_select_system", return_value=True),
                patch.object(sign, "_take_frame", return_value=object()),
                patch.object(sign, "_match", return_value=(None, None)),
                patch.object(sign, "_recognize_current_region", return_value=(region, [])),
                patch.object(sign, "_recognize_enter_game", return_value=(1.0, [])),
                patch.object(sign, "_click_region") as click,
                patch.object(sign, "_wait_and_enter_game", return_value=True) as enter,
                patch.object(sign, "_wait_for_courtyard", return_value=True),
                patch.object(sign, "print"),
            ):
                self.assertEqual(sign.sign_in_preferred("IOS", "same", "cross"), region)
                enter.assert_called_once_with("ios", sign.LOGIN_STEP_WAIT_SECONDS, target_region=region)
                click.assert_not_called()

    def test_system_selection_takes_priority_over_login(self):
        rect = (500, 350, 570, 410)
        for system in ("ios", "android"):
            with self.subTest(system=system), ExitStack() as stack:
                stack.enter_context(patch.object(sign, "_take_frame", return_value=object()))
                stack.enter_context(patch.object(
                    sign, "_match", return_value=(1.0, rect),
                ))
                click = stack.enter_context(patch.object(sign, "_click_region"))
                stack.enter_context(patch.object(sign.time, "sleep"))
                stack.enter_context(patch.object(sign, "print"))
                self.assertTrue(sign._wait_and_select_system(system, 5.0))
                click.assert_called_once_with(rect, f"{'IOS' if system == 'ios' else 'Android'} 系统")

    def test_other_system_blocks_background_login_click(self):
        rect = (500, 350, 570, 410)
        with ExitStack() as stack:
            stack.enter_context(patch.object(sign, "_take_frame", return_value=object()))
            stack.enter_context(patch.object(
                sign, "_match",
                side_effect=lambda frame, name: (0.49, None) if name == "ios" else (1.0, rect),
            ))
            stack.enter_context(patch.object(sign.time, "monotonic", side_effect=[0, 0, 6]))
            click = stack.enter_context(patch.object(sign, "_click_region"))
            stack.enter_context(patch.object(sign, "_report_timeout"))
            stack.enter_context(patch.object(sign, "print"))
            self.assertFalse(sign._wait_and_select_system("ios", 5.0))
            click.assert_not_called()

    def test_unverified_system_cannot_succeed_from_enter_game_ocr(self):
        with ExitStack() as stack:
            stack.enter_context(patch.object(sign, "_take_frame", return_value=object()))
            stack.enter_context(patch.object(sign, "_match", return_value=(0.49, None)))
            stack.enter_context(patch.object(sign, "_recognize_current_region", return_value=("same", ["狐之宴"])))
            stack.enter_context(patch.object(sign, "_ocr_texts_in_region", return_value=[("进入游戏", 0.99)]))
            stack.enter_context(patch.object(sign.time, "monotonic", side_effect=[0, 0, 6]))
            click = stack.enter_context(patch.object(sign, "_click_region"))
            save = stack.enter_context(patch.object(sign, "_report_timeout"))
            stack.enter_context(patch.object(sign, "print"))
            self.assertFalse(sign._wait_and_select_system("ios", 5.0))
            click.assert_not_called()
            save.assert_called_once()

    def test_dimmed_login_does_not_override_real_system_templates(self):
        # 构造回归画面验证算法和控制流，不作为朋友现场截图。
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        template = cv2.imread(sign.TEMPLATES["login"])
        frame[418:474, 407:885] = cv2.convertScaleAbs(template, alpha=0.5)
        for name, x in (("ios", 540), ("android", 675)):
            template = cv2.imread(sign.TEMPLATES[name])
            h, w = template.shape[:2]
            frame[350:350 + h, x:x + w] = template
        with patch.object(sign.LOGGER, "match"):
            for name in ("ios", "android"):
                score, rect = sign._match(frame, name)
                self.assertGreater(score, 0.99)
                self.assertIsNotNone(rect)
            score, rect = sign._match(frame, "login")
            self.assertGreater(score, 0.99)
            self.assertIsNone(rect)
        with (
            patch.object(sign, "_take_frame", return_value=frame),
            patch.object(sign, "_click_region") as click,
            patch.object(sign.time, "sleep"),
            patch.object(sign.LOGGER, "match"),
            patch.object(sign, "print"),
        ):
            self.assertTrue(sign._wait_and_select_system("ios", 5.0))
            self.assertEqual(click.call_args.args[1], "IOS 系统")

    def test_login_retry_records_system_scores_and_matching_frame(self):
        frame, rect = object(), (407, 418, 885, 474)
        with ExitStack() as stack:
            stack.enter_context(patch.object(sign, "_take_frame", return_value=frame))
            stack.enter_context(patch.object(
                sign, "_match",
                side_effect=lambda frame, name: (1.0, rect) if name == "login" else (0.49, None),
            ))
            stack.enter_context(patch.object(sign.time, "monotonic", side_effect=[0, 0, 1, 3.5, 6]))
            stack.enter_context(patch.object(sign.time, "sleep"))
            click = stack.enter_context(patch.object(sign, "_click_region"))
            report = stack.enter_context(patch.object(sign, "_report_timeout"))
            log = stack.enter_context(patch.object(sign, "print"))
            self.assertFalse(sign._wait_and_select_system("ios", 5.0))
            self.assertEqual(click.call_count, 2)
            report.assert_called_once_with("wait_ios", frame)
            self.assertIn("当前帧 IOS 分数 0.490", log.call_args_list[0].args[0])

    def test_login_cooldown_prevents_second_click_while_slow_emulator_opens_system_popup(self):
        login_rect = (407, 418, 885, 474)
        ios_rect = (540, 350, 608, 411)
        frames = [object(), object(), object(), object()]
        index = {"value": 0}

        def take_frame():
            current = frames[index["value"]]
            index["value"] += 1
            return current

        def match(frame, name):
            if frame is frames[3] and name == "ios":
                return (0.99, ios_rect)
            if name == "login":
                return (1.0, login_rect)
            return (0.20, None)

        with ExitStack() as stack:
            stack.enter_context(patch.object(sign, "_take_frame", side_effect=take_frame))
            stack.enter_context(patch.object(sign, "_match", side_effect=match))
            stack.enter_context(patch.object(sign.time, "monotonic", side_effect=[0, 0, 1.0, 2.0, 2.5]))
            sleep = stack.enter_context(patch.object(sign.time, "sleep"))
            click = stack.enter_context(patch.object(sign, "_click_region"))
            stack.enter_context(patch.object(sign, "print"))
            self.assertTrue(sign._wait_and_select_system("ios", 5.0))
            self.assertEqual(
                [call.args[1] for call in click.call_args_list],
                ["登录", "IOS 系统"],
            )
            self.assertEqual(sleep.call_args_list[0].args, (sign.SCREENSHOT_INTERVAL,))

    def test_enter_game_ocr_accepts_split_text_and_rejects_low_confidence(self):
        cases = (
            ([("进 入", 0.98), ("游戏", 0.99)], 0.99),
            ([("进入游戏", 0.59)], None),
            ([("其他文字", 0.99)], None),
            ([], None),
        )
        for texts, expected in cases:
            with self.subTest(texts=texts), patch.object(sign, "_ocr_texts_in_region", return_value=texts):
                confidence, raw_texts = sign._recognize_enter_game(object())
                self.assertEqual(confidence, expected)
                self.assertEqual(raw_texts, [text for text, _ in texts])

    def test_startup_opens_landing_user_center_then_switches_account(self):
        switch_button = (938, 180, 1071, 237)

        def match(frame, name):
            matches = {
                ("landing", "daily_back"): (0.90, (24, 24, 75, 70)),
                ("center", "switch_account"): (0.99, switch_button),
                ("center", "login"): (0.90, (407, 418, 885, 474)),
                ("login", "login"): (0.99, (407, 418, 885, 474)),
            }
            return matches.get((frame, name), (None, None))

        with (
            patch.object(startup.utils, "connect_to_mumu"),
            patch.object(startup.DEVICE, "screenshot", side_effect=["landing", "center", "login"]),
            patch.object(startup, "_match", side_effect=match),
            patch.object(startup, "_click_rect") as click,
            patch.object(startup, "_click_and_confirm", return_value=True) as confirm,
            patch.object(startup.time, "sleep"),
            patch.object(startup, "print"),
            patch.object(sign, "_match", return_value=(None, None)),
            patch.object(sign, "_ocr_texts_in_region", side_effect=[
                [("进入游戏", 0.99)], [("用户中心", 0.99)],
            ]) as ocr,
        ):
            result = startup.recover_to_login(lambda: self.fail("不应从庭院退出"))

        self.assertTrue(result.success)
        click.assert_called_once_with(startup.ASSETS.C_LANDING_USER_CENTER.area, "登录落地页用户中心")
        confirm.assert_called_once_with("switch_account", "切换账号", switch_button)
        self.assertEqual(ocr.call_count, 2)

    def test_landing_user_center_requires_sidebar_text_and_checks_region_popup_first(self):
        frame = object()
        for selection_open, sidebar in ((True, "用户中心"), (False, "账号")):
            with (
                self.subTest(selection_open=selection_open),
                patch.object(sign, "_match", return_value=(.99, (480, 35, 785, 100))
                             if selection_open else (None, None)),
                patch.object(sign, "_ocr_texts_in_region", side_effect=[
                    [("进入游戏", 0.99)], [(sidebar, 0.99)],
                ]) as ocr,
            ):
                self.assertFalse(sign.has_landing_user_center(frame))
                self.assertEqual(ocr.call_count, 0 if selection_open else 2)

    def test_region_ocr_matches_complete_configured_names_without_character_aliases(self):
        with patch.dict(sign.REGION_NAMES, {"same": "狐之宴", "cross": "砂狐乐园"}):
            self.assertIsNone(sign.normalize_region("沙狐乐园"))
            self.assertEqual(sign._match_region_name([(" 狐\t之 宴 ", 0.99)]), ("same", 0.99))
            self.assertEqual(sign._match_region_name([("砂狐乐园", 0.99)]), ("cross", 0.99))
            for name, confidence in (("新狐之宴", 0.99), ("沙狐乐园", 0.99), ("狐之宴", 0.59)):
                with self.subTest(name=name, confidence=confidence):
                    self.assertIsNone(sign._match_region_name([(name, confidence)]))

    def test_enter_game_click_waits_for_two_absent_frames(self):
        with ExitStack() as stack:
            stack.enter_context(patch.object(sign, "_take_frame", return_value=object()))
            stack.enter_context(patch.object(sign, "_match", return_value=(0.2, None)))
            stack.enter_context(patch.object(sign, "_recognize_current_region", return_value=("same", ["狐之宴"])))
            ocr = stack.enter_context(patch.object(
                sign, "_ocr_texts_in_region", side_effect=[[("进入游戏", 0.99)], [], []],
            ))
            click = stack.enter_context(patch.object(sign, "_click_region"))
            stack.enter_context(patch.object(sign.time, "sleep"))
            stack.enter_context(patch.object(sign.LOGGER, "match"))
            stack.enter_context(patch.object(sign, "print"))
            self.assertTrue(sign._wait_and_enter_game("ios", 5.0, target_region="same"))
            click.assert_called_once_with(sign.ENTER_GAME_CLICK_REGION, "进入游戏")
            self.assertEqual(ocr.call_count, 3)

    def test_enter_game_timeout_reports_actual_ocr_texts(self):
        with ExitStack() as stack:
            stack.enter_context(patch.object(sign, "_take_frame", return_value=object()))
            stack.enter_context(patch.object(sign, "_match", return_value=(0.2, None)))
            stack.enter_context(patch.object(sign, "_ocr_texts_in_region", return_value=[("游戈", 0.9)]))
            stack.enter_context(patch.object(sign.time, "monotonic", side_effect=[0, 0, 6]))
            stack.enter_context(patch.object(sign, "_report_timeout"))
            log = stack.enter_context(patch.object(sign, "print"))
            self.assertFalse(sign._wait_and_enter_game("ios", 5.0, target_region="same"))
            self.assertIn("游戈", log.call_args.args[0])

    def test_enter_game_rechecks_region_and_ignores_text_behind_the_selector(self):
        for rejected in ("region_changed", "selector"):
            with self.subTest(frame=rejected), ExitStack() as stack:
                stack.enter_context(patch.object(sign, "_take_frame", side_effect=[rejected, "target", "loading", "loading"]))
                stack.enter_context(patch.object(sign, "_match", side_effect=lambda frame, name: (
                    (0.99, (500, 40, 670, 84)) if frame == "selector" and name == "region_selection" else (None, None)
                )))
                recognize = stack.enter_context(patch.object(sign, "_recognize_enter_game", side_effect=lambda frame: (
                    (None, []) if frame == "loading" else (0.99, ["进入游戏"])
                )))
                stack.enter_context(patch.object(sign, "_recognize_current_region", side_effect=lambda frame: (
                    ("same", ["狐之宴"]) if frame == "target" else (None, ["陌生区服"])
                )))
                reselect = stack.enter_context(patch.object(sign, "_ensure_region", return_value=True))
                click = stack.enter_context(patch.object(sign, "_click_region"))
                stack.enter_context(patch.object(sign.time, "sleep"))
                stack.enter_context(patch.object(sign, "print"))

                self.assertTrue(sign._wait_and_enter_game("ios", 5.0, target_region="same"))
                click.assert_called_once_with(sign.ENTER_GAME_CLICK_REGION, "进入游戏")
                reselect.assert_called_once()
                self.assertEqual(reselect.call_args.args[:2], ("ios", "same"))
                self.assertLessEqual(reselect.call_args.args[2], 5.0)
                self.assertNotIn("selector", [call.args[0] for call in recognize.call_args_list])

    def test_login_closes_chained_popups_before_confirming_courtyard(self):
        red_rect = (1186, 42, 1215, 77)
        pink_rect = (1183, 35, 1221, 85)
        sign_in_rect = (890, 75, 972, 130)
        courtyard = (650, 130, 695, 183)
        detections = {
            "activity": {"close_pink": (.85, pink_rect), "close_red": (.95, red_rect), "main": (.9, courtyard)},
            "sign_in": {"sign_in_close": (.92, sign_in_rect), "main": (.9, courtyard)},
            "courtyard": {"main": (.9, courtyard)},
        }
        frames = ["activity", "courtyard", "sign_in", "courtyard", "courtyard"]

        with (
            patch.dict(sign.REGION_NAMES, {"same": "测试同区"}),
            patch.object(sign.utils, "connect_to_mumu"),
            patch.object(sign, "_wait_and_select_system", return_value=True),
            patch.object(sign, "_ensure_region", return_value=True),
            patch.object(sign, "_wait_and_enter_game", return_value=True) as enter,
            patch.object(sign, "_take_frame", side_effect=frames) as capture,
            patch.object(sign, "_match", side_effect=lambda frame, name: detections[frame].get(name, (None, None))) as match,
            patch.object(sign, "_click_region") as click,
            patch.object(sign.time, "sleep"),
            patch("builtins.print"),
        ):
            result, report = run_task_call(sign.run)

        self.assertTrue(result)
        self.assertIsNone(report.reason)
        enter.assert_called_once_with("ios", sign.LOGIN_STEP_WAIT_SECONDS, target_region="same")
        self.assertEqual(capture.call_count, len(frames))
        self.assertEqual([entry.args[0] for entry in click.call_args_list], [red_rect, sign_in_rect])
        self.assertNotIn(call("activity", "main"), match.call_args_list)

    def test_login_courtyard_timeout_preserves_the_last_frame(self):
        frame = object()
        with (
            patch.object(sign, "_take_frame", return_value=frame),
            patch.object(sign, "_match", return_value=(None, None)),
            patch.object(sign, "_click_region") as click,
            patch.object(sign.time, "monotonic", side_effect=[0, 0, 31]),
            patch("builtins.print"),
        ):
            result, report = run_task_call(sign._wait_for_courtyard)

        self.assertFalse(result)
        self.assertIs(report.frame, frame)
        self.assertIn("等待庭院", report.reason)
        click.assert_not_called()

    def test_phone_binding_waits_for_cancel_even_with_a_visible_courtyard(self):
        bind = (975, 456, 1041, 533)
        cancel = (450, 425, 575, 466)
        main = {"main": (650, 130, 695, 183)}
        activity = {"close_pink": (1190, 30, 1230, 80)}
        frames = [
            main | {"phone_bind": bind},
            main | activity | {"phone_bind": bind},
            main | activity, main | activity,
            main | activity | {"phone_bind_cancel": cancel},
            main | {"phone_bind_cancel": cancel},
            main, main,
        ]
        with (
            patch.object(sign, "_take_frame", side_effect=frames) as capture,
            patch.object(sign, "_match", side_effect=lambda frame, name: (0.98, frame.get(name))),
            patch.object(sign, "_click_region") as click,
            patch.object(sign.time, "sleep"),
        ):
            self.assertTrue(sign._wait_for_courtyard())

        self.assertEqual(capture.call_count, len(frames))
        self.assertEqual(click.call_args_list, [
            call(bind, "前往绑定"), call(cancel, "取消手机绑定"), call(cancel, "取消手机绑定"),
        ])

    def test_phone_binding_timeout_reports_missing_cancel(self):
        bind = (975, 456, 1041, 533)
        frames = iter([(1, {"phone_bind": bind}), (2, {"main": bind}), (17, {"main": bind})])
        now = 0

        def capture():
            nonlocal now
            now, frame = next(frames)
            return frame

        with (
            patch.object(sign, "_take_frame", side_effect=capture),
            patch.object(sign, "_match", side_effect=lambda frame, name: (0.98, frame.get(name))),
            patch.object(sign, "_click_region") as click,
            patch.object(sign.time, "monotonic", side_effect=lambda: now),
            patch.object(sign.time, "sleep"),
            patch("builtins.print"),
        ):
            result, report = run_task_call(sign._wait_for_courtyard)

        self.assertFalse(result)
        self.assertIn("未识别到取消按钮", report.reason)
        click.assert_called_once_with(bind, "前往绑定")


if __name__ == "__main__":
    unittest.main()
