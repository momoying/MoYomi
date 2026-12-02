from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import call, patch

import main as controller
from module import notifications
from tasks.Like import like as Like
from tasks.Account import sign as Sign


NOW = datetime.fromisoformat("2026-08-07T20:00:00+08:00")


def _raw_v4_state(account_count: int = 6) -> dict:
    return {
        "version": 4,
        "accounts": {
            f"account-{index}": {"systems": {"IOS": {}}}
            for index in range(account_count)
        },
    }


class StateMigrationTests(unittest.TestCase):
    def test_v4_migration_allows_every_account_to_use_system_switch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "account_status.json"
            path.write_text(
                json.dumps(_raw_v4_state(), ensure_ascii=False),
                encoding="utf-8",
            )

            state, migrated = controller.load_state(path)

        self.assertTrue(migrated)
        for account in state["accounts"].values():
            self.assertNotIn("cross_region_available", account)
            system_state = account["systems"]["IOS"]
            self.assertFalse(system_state["cross_region_enabled"])
            self.assertNotIn("cross_region", system_state)
            self.assertEqual(set(system_state["liked"]), {"同区", "跨区"})
            self.assertEqual(
                set(system_state[controller.BOUNTY_TASK]),
                {"同区", "跨区"},
            )

    def test_v5_separate_cross_state_is_merged_into_task_fields(self) -> None:
        same_time = "2026-08-07T18:01:00+08:00"
        cross_time = "2026-08-07T18:02:00+08:00"
        raw = {
            "version": 5,
            "accounts": {
                "account": {
                    "cross_region_available": True,
                    "systems": {
                        "IOS": {
                            "liked": same_time,
                            "bounty_checked": {
                                "time": same_time,
                                "bounty_result": "no_magatama_collaboration",
                            },
                            "cross_region_enabled": True,
                            "cross_region": {
                                "liked": cross_time,
                                "bounty_checked": {
                                    "time": cross_time,
                                    "bounty_result": "normal_magatama_collaboration",
                                },
                            },
                        }
                    },
                }
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "account_status.json"
            path.write_text(json.dumps(raw), encoding="utf-8")
            state, migrated = controller.load_state(path)

        system_state = state["accounts"]["account"]["systems"]["IOS"]
        self.assertTrue(migrated)
        self.assertNotIn("cross_region_available", state["accounts"]["account"])
        self.assertNotIn("cross_region", system_state)
        self.assertEqual(system_state["liked"], {"同区": same_time, "跨区": cross_time})
        self.assertEqual(
            controller.task_record_result(
                system_state,
                controller.BOUNTY_TASK,
                controller.CROSS_REGION,
            ),
            "normal_magatama_collaboration",
        )

    def test_cross_region_queue_has_only_fixed_tasks(self) -> None:
        raw = _raw_v4_state(account_count=1)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "account_status.json"
            path.write_text(json.dumps(raw), encoding="utf-8")
            state, _ = controller.load_state(path)

        system_state = state["accounts"]["account-0"]["systems"]["IOS"]
        system_state["task_enabled"] = {
            task_name: False for task_name in controller.TASK_ORDER
        }
        system_state["cross_region_enabled"] = True

        queue = controller.build_work_queue(
            state,
            NOW,
            shuffle_tasks=lambda _items: None,
            shuffle_accounts=lambda _items: None,
            shuffle_systems=lambda _items: None,
        )

        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0].region, controller.CROSS_REGION)
        self.assertEqual(
            [task.task_name for task in queue[0].tasks],
            ["liked", controller.BOUNTY_TASK],
        )

    def test_account_after_former_first_four_can_enable_cross_region(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "account_status.json"
            path.write_text(json.dumps(_raw_v4_state()), encoding="utf-8")
            state, _ = controller.load_state(path)

        for account in state["accounts"].values():
            system_state = account["systems"]["IOS"]
            system_state["task_enabled"] = {
                task_name: False for task_name in controller.TASK_ORDER
            }
        state["accounts"]["account-5"]["systems"]["IOS"][
            "cross_region_enabled"
        ] = True

        queue = controller.build_work_queue(
            state,
            NOW,
            shuffle_tasks=lambda _items: None,
            shuffle_accounts=lambda _items: None,
            shuffle_systems=lambda _items: None,
        )

        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0].account_name, "account-5")
        self.assertEqual(queue[0].region, controller.CROSS_REGION)

    def test_controller_logs_into_cross_region_and_uses_cross_like_mode(self) -> None:
        raw = _raw_v4_state(account_count=1)
        sign_ins: list[tuple[str, str]] = []
        like_modes: list[bool] = []
        events: list[dict] = []

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "account_status.json"
            path.write_text(json.dumps(raw), encoding="utf-8")
            state, _ = controller.load_state(path)
            system_state = state["accounts"]["account-0"]["systems"]["IOS"]
            system_state["task_enabled"] = {
                task_name: False for task_name in controller.TASK_ORDER
            }
            system_state["cross_region_enabled"] = True
            controller.save_state(state, path)

            def like_runner(*, cross_region_only: bool = False) -> bool:
                like_modes.append(cross_region_only)
                return True

            task_runners = {
                task_name: (lambda: True)
                for task_name in controller.TASK_ORDER
            }
            task_runners["liked"] = like_runner
            task_runners[controller.BOUNTY_TASK] = (
                lambda: "no_magatama_collaboration"
            )
            services = controller.ControllerServices(
                select_account=lambda account, _exit: account,
                exit_to_login=lambda: True,
                sign_in=lambda system, region: sign_ins.append((system, region))
                or True,
                task_runners=task_runners,
                task_recovery_retries=0,
            )

            success = controller.run(
                status_path=path,
                services=services,
                now_provider=lambda: NOW,
                event_callback=events.append,
            )
            saved, _ = controller.load_state(path)

        self.assertTrue(success)
        self.assertEqual(sign_ins, [("IOS", controller.CROSS_REGION)])
        self.assertEqual(like_modes, [True])
        saved_system = saved["accounts"]["account-0"]["systems"]["IOS"]
        self.assertIsNotNone(saved_system["liked"]["跨区"])
        [like_event] = [event for event in events if event["type"] == "task_completed" and event["task"] == "liked"]
        self.assertEqual(like_event["region"], controller.CROSS_REGION)
        self.assertEqual(like_event["detail"], "同区好友、跨区好友各 1 位已点赞")
        self.assertEqual(
            controller.task_record_result(
                saved_system,
                controller.BOUNTY_TASK,
                controller.CROSS_REGION,
            ),
            "no_magatama_collaboration",
        )


class BountySummaryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.state = controller._empty_system_state()
        self.state["cross_region_enabled"] = True

    def _set_results(self, same: str, cross: str) -> None:
        controller.set_task_record_result(
            self.state,
            controller.BOUNTY_TASK,
            same,
            region=controller.SAME_REGION,
        )
        controller.set_task_record_result(
            self.state,
            controller.BOUNTY_TASK,
            cross,
            region=controller.CROSS_REGION,
        )

    def test_same_result_is_summarized_as_both(self) -> None:
        self._set_results(
            "normal_magatama_collaboration",
            "normal_magatama_collaboration",
        )
        self.assertEqual(controller.combined_bounty_detail(self.state), "普勾（双）")

    def test_mixed_results_keep_zone_labels_and_sharing_highlight(self) -> None:
        self._set_results(
            "normal_magatama_collaboration",
            "sharing_magatama_collaboration",
        )
        self.assertEqual(
            controller.combined_bounty_detail(self.state),
            "普勾（同） · 现世勾（跨）",
        )
        self.assertEqual(
            controller.combined_bounty_highlight_result(self.state),
            "sharing_magatama_collaboration",
        )

    def test_no_collaboration_in_both_regions_is_compact(self) -> None:
        self._set_results(
            "no_magatama_collaboration",
            "no_magatama_collaboration",
        )
        self.assertEqual(controller.combined_bounty_detail(self.state), "无勾协")

    def test_disabled_same_region_does_not_leak_stale_result(self) -> None:
        self._set_results(
            "sharing_magatama_collaboration",
            "normal_magatama_collaboration",
        )
        self.state["task_enabled"][controller.BOUNTY_TASK] = False

        self.assertEqual(controller.combined_bounty_detail(self.state), "普勾（跨）")
        self.assertEqual(
            controller.combined_bounty_highlight_result(self.state),
            "normal_magatama_collaboration",
        )

    def test_detection_notification_counts_enabled_cross_region(self) -> None:
        checked = NOW.isoformat(timespec="seconds")
        self.state["task_enabled"][controller.MERCHANT_TASK] = False
        self.state[controller.BOUNTY_TASK] = {
            "同区": {
                "time": checked,
                "bounty_result": "no_magatama_collaboration",
            },
            "跨区": {
                "time": checked,
                "bounty_result": "normal_magatama_collaboration",
            },
        }
        state = {
            "accounts": {
                "account": {
                    "systems": {"IOS": self.state},
                }
            }
        }

        summary = notifications.build_detection_summary(state, NOW)

        self.assertIsNotNone(summary)
        body = summary[2]
        self.assertIn(
            f"{notifications.BOUNTY_RESULTS['normal_magatama_collaboration']}：1",
            body,
        )
        self.assertIn(
            f"{notifications.BOUNTY_RESULTS['no_magatama_collaboration']}：1",
            body,
        )


class RegionLoginTests(unittest.TestCase):
    def setUp(self):
        names = patch.dict(Sign.REGION_NAMES, {"same": "狐之宴", "cross": "浮梦之境"})
        names.start()
        self.addCleanup(names.stop)

    def test_region_card_ocr_uses_name_only_crops(self) -> None:
        seen_regions = []

        texts = [[("浮梦之境", 0.99)], [("狐之宴", 0.98)], [("旧区服名", 0.99)], []]

        def fake_ocr(_frame, box):
            seen_regions.append(box)
            return texts[len(seen_regions) - 1]

        with (
            patch.object(Sign, "_ocr_texts_in_region", side_effect=fake_ocr),
            patch.object(Sign.LOGGER, "match"),
        ):
            card_regions, card_texts = Sign._recognize_region_cards(object())

        self.assertEqual(card_regions, {"top_left": "cross", "top_right": "same"})
        self.assertEqual(card_texts, {
            "top_left": ["浮梦之境"], "top_right": ["狐之宴"],
            "bottom_left": ["旧区服名"], "bottom_right": [],
        })
        self.assertEqual(
            seen_regions,
            list(Sign.REGION_CARD_NAME_OCR_REGIONS.values()),
        )
        for left, top, right, bottom in seen_regions:
            self.assertLessEqual(bottom - top, 36)
            self.assertLessEqual(right - left, 145)
        self.assertEqual(seen_regions[-1], (845, 264, 990, 300))

    @staticmethod
    def _match_selector(frame, name):
        if frame == "selector" and name == "region_selection":
            return 0.99, (500, 40, 670, 84)
        return None, None

    def test_unknown_region_switches_to_the_ocr_selected_card_in_any_slot(self):
        for position, region in zip(Sign.REGION_CARD_CLICK_REGIONS, ("same", "cross", "same", "cross")):
            with self.subTest(position=position):
                target = Sign.REGION_NAMES[region]
                box = Sign.REGION_CARD_NAME_OCR_REGIONS[position]

                def read_text(frame, area):
                    if frame == "selector":
                        self.assertIn(area, Sign.REGION_CARD_NAME_OCR_REGIONS.values())
                        return [(target, 0.99)] if area == box else []
                    if area == Sign.ENTER_GAME_TEXT_REGION:
                        return [("进入游戏", 0.99)]
                    return [("陌生区服" if frame == "old" else target, 0.99)]

                with (
                    patch.object(Sign, "_take_frame", side_effect=["old", "selector", "new"]),
                    patch.object(Sign, "_match", side_effect=self._match_selector),
                    patch.object(Sign, "_ocr_texts_in_region", side_effect=read_text),
                    patch.object(Sign, "_click_region") as click,
                    patch.object(Sign.time, "sleep"),
                    patch.object(Sign, "print"),
                ):
                    self.assertTrue(Sign._ensure_region("ios", region, timeout=5.0))
                self.assertEqual(click.call_args_list, [
                    call(Sign.REGION_SWITCH_CLICK_REGION, "切换区服"),
                    call(Sign.REGION_CARD_CLICK_REGIONS[position], f"切换到{target}"),
                ])

    def test_region_selection_reopens_if_card_click_leaves_the_wrong_region(self):
        now = 0.0
        frames = iter([(0, "old"), (1, "selector"), (2, "old"), (4, "old"), (5, "selector"), (6, "new")])

        def capture():
            nonlocal now
            now, frame = next(frames)
            return frame

        with (
            patch.object(Sign, "_take_frame", side_effect=capture),
            patch.object(Sign, "_match", side_effect=self._match_selector),
            patch.object(Sign, "_recognize_enter_game", return_value=(0.99, ["进入游戏"])),
            patch.object(Sign, "_recognize_current_region", side_effect=lambda frame: (
                ("same", ["狐之宴"]) if frame == "new" else (None, ["陌生区服"])
            )),
            patch.object(Sign, "_recognize_region_cards", return_value=(
                {"bottom_right": "same"}, {"bottom_right": ["狐之宴"]},
            )),
            patch.object(Sign, "_click_region") as click,
            patch.object(Sign.time, "monotonic", side_effect=lambda: now),
            patch.object(Sign.time, "sleep"),
            patch.object(Sign, "print"),
        ):
            self.assertTrue(Sign._ensure_region("ios", "same"))
        self.assertEqual(click.call_args_list, [
            call(Sign.REGION_SWITCH_CLICK_REGION, "切换区服"),
            call(Sign.REGION_CARD_CLICK_REGIONS["bottom_right"], "切换到狐之宴"),
        ] * 2)

    def test_missing_or_duplicate_target_is_rechecked_without_clicking(self):
        texts = {position: [] for position in Sign.REGION_CARD_CLICK_REGIONS}
        for cards in ({}, {"top_right": "same", "bottom_right": "same"}):
            with (
                self.subTest(cards=cards),
                patch.object(Sign, "_take_frame", return_value="selector"),
                patch.object(Sign, "_match", side_effect=self._match_selector),
                patch.object(Sign, "_recognize_region_cards", return_value=(cards, texts)) as recognize,
                patch.object(Sign, "_recognize_enter_game") as enter,
                patch.object(Sign, "_click_region") as click,
                patch.object(Sign, "_report_timeout") as timeout,
                patch.object(Sign.time, "monotonic", side_effect=[0, 0, 0, 1, 1, 3, 3, 30]),
                patch.object(Sign, "print") as log,
            ):
                self.assertFalse(Sign._ensure_region("ios", "same"))
                self.assertEqual(recognize.call_count, 2)
                enter.assert_not_called()
                click.assert_not_called()
                timeout.assert_called_once_with("wait_region_same", "selector")
                self.assertIn(str(texts), log.call_args.args[0])


class LikeModeTests(unittest.TestCase):
    def test_like_counts_for_each_server_and_either_initial_tab(self) -> None:
        for cross_account, cross_count in ((False, 2), (True, 1)):
            for first, second in (("friend", "cross_region"), ("cross_region", "friend")):
                with (
                    self.subTest(cross_account=cross_account, first=first),
                    patch.object(Like.utils, "connect_to_mumu"),
                    patch.object(Like, "_ensure_friend_menu_expanded", return_value=True),
                    patch.object(Like, "_wait_and_click", return_value=True),
                    patch.object(Like, "_wait_for_active_category", return_value=first),
                    patch.object(Like, "_switch_category", return_value=True) as switch,
                    patch.object(Like, "_like_current_category", return_value=True) as like,
                    patch.object(Like, "_click_region") as select,
                    patch.object(Like, "_wait_for_main", return_value=True),
                    patch.object(Like.time, "sleep"),
                ):
                    self.assertTrue(Like.run(cross_region_only=cross_account))

                switch.assert_called_once_with(second)
                by_category = {
                    "friend": [call("friend")],
                    "cross_region": [call("cross_region", friend_number=index) for index in range(1, cross_count + 1)],
                }
                self.assertEqual(like.call_args_list, by_category[first] + by_category[second])
                self.assertEqual([entry.args[0] for entry in select.call_args_list],
                                 list(Like.CROSS_REGION_FRIEND_CLICK_REGIONS[:cross_count]))


if __name__ == "__main__":
    unittest.main()
