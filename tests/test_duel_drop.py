from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from module.task_execution import run_task_call
from tasks.DuelDrop import duel_drop as duel
from ui_app.pages.tools import ToolsPageMixin


def screen(*names):
    frame = np.zeros((720, 1280, 3), np.uint8)
    for name in names:
        asset = duel.ASSETS.image(name)
        template = duel.automation._load_template(asset.path)
        (x, y), (right, bottom) = asset.region
        h, w = template.shape[:2]
        x, y = (x + right - w) // 2, (y + bottom - h) // 2
        frame[y:y+h, x:x+w] = template
    return frame


class DuelDropTests(TestCase):
    def setUp(self):
        self.lobby = screen("lobby", "fight")
        self.question = screen("exit", "question", "confirm")
        self.now = 0

    def simulate(self, frames, scores, target=2180, *, interval=.2):
        def advance(_):
            self.now += interval

        self.progress = Mock()
        with (
            patch.object(duel.DEVICE, "screenshot", side_effect=frames),
            patch.object(duel.DEVICE, "click", return_value=True) as click,
            patch.object(duel, "read_score", side_effect=scores),
            patch.object(duel.time, "sleep", side_effect=advance),
            patch.object(duel.time, "monotonic", side_effect=lambda: self.now),
        ):
            result, report = run_task_call(duel.run, target, progress_callback=self.progress)
        self.assertIsNone(report.exception, report.reason)
        self.points = [call.args for call in click.call_args_list]
        return result, report

    def test_round_with_exit_visible_before_during_and_after_confirmation(self):
        exit_page, defeat = screen("exit"), screen("drum")
        result, _ = self.simulate(
            [self.lobby, self.lobby, screen(), exit_page, self.question, exit_page,
             defeat, defeat, screen(), self.lobby, self.lobby],
            [2190, 2190, 2176, 2176, 2176],
        )
        self.assertTrue(result)
        self.assertEqual(len(self.points), 4)
        for (x, y), name in zip(self.points, ("fight", "exit", "confirm")):
            (left, top), (right, bottom) = duel.ASSETS.image(name).region
            self.assertTrue(left <= x < right and top <= y < bottom)
        self.progress.assert_called_with("已达目标", 2176, 0, 1)

    def test_arena_arrow_on_red_background_and_opening_dialog(self):
        arena = screen("arena_exit")
        arrow = duel.find(arena, "arena_exit")
        left, top, right, bottom = arrow
        self.assertLessEqual(right - left, 32)
        arena[:78, :85][arena[:78, :85].sum(axis=2) == 0] = (65, 75, 165)
        opening = arena.copy()
        original = duel.match

        def match(frame, name):
            if frame is opening and name == "question":
                return .757, (535, 307, 748, 344)
            return original(frame, name)

        with patch.object(duel, "match", side_effect=match):
            result, _ = self.simulate(
                [self.lobby, self.lobby, arena, opening, self.question, screen("drum"),
                 self.lobby, self.lobby], [1941, 1941, 1931, 1931, 1931], target=1931, interval=1,
            )
        self.assertTrue(result)
        self.assertEqual(len(self.points), 4)
        x, y = self.points[1]
        self.assertTrue(left <= x < right and top <= y < bottom)

    def test_guatai_exit_and_result_retries_then_normal_round(self):
        dialog = screen("arena_exit", "question", "confirm_pressed")
        defeat = screen("drum")
        result, _ = self.simulate(
            [self.lobby, self.lobby, screen("arena_exit"), dialog, defeat, defeat,
             self.lobby, self.lobby, screen("exit"), self.question, defeat, self.lobby, self.lobby],
            [1941, 1941, 1931, 1931, 1931, 1921, 1921, 1921], target=1921, interval=1.5,
        )
        self.assertTrue(result)
        self.assertEqual(len(self.points), 9)
        x, y = self.points[2]
        self.assertTrue(638 <= x < 875 and 384 <= y < 495)
        for x, y in self.points[3:5]:
            self.assertTrue(490 <= x <= 790 and 618 <= y <= 674)
        self.assertTrue(618 <= self.points[-1][1] <= 674)
        self.progress.assert_called_with("已达目标", 1921, 0, 2)

    def test_guatai_result_without_confirmation_frame(self):
        for steps in ([], [screen("arena_exit_pressed")]):
            result, _ = self.simulate(
                [self.lobby, self.lobby, *steps, screen("drum"), self.lobby, self.lobby],
                [1941, 1941, None, 1931, 1931, 1931], target=1931,
            )
            self.assertTrue(result)
            self.assertEqual(len(self.points), 2 + len(steps))
            self.assertTrue(618 <= self.points[-1][1] <= 674)
            self.progress.assert_called_with("已达目标", 1931, 0, 1)

    def test_victory_before_exit_during_exit_or_after_confirmation(self):
        victory = screen("victory_drum")
        for steps in ([], [screen("exit")], [screen("exit"), self.question]):
            with self.subTest(actions=len(steps)):
                result, _ = self.simulate(
                    [self.lobby, self.lobby, *steps, victory, victory, screen(), self.lobby, self.lobby,
                     self.question, screen("drum"), self.lobby, self.lobby],
                    [1959, 1959, 1979, 1979, 1979, 1949, 1949, 1949], target=1950, interval=1.5,
                )
                self.assertTrue(result)
                self.assertEqual(len(self.points), 6 + len(steps))
                for x, y in self.points[1+len(steps):3+len(steps)]:
                    self.assertTrue(490 <= x <= 790 and 618 <= y <= 674)
                self.progress.assert_any_call("等待返回大厅", 1979, 1, 0)
                self.progress.assert_called_with("已达目标", 1949, 1, 1)

    def test_confirmation_without_exit_and_repeat_until_target(self):
        cycle = [self.lobby, self.lobby, self.question, screen("drum")]
        result, _ = self.simulate(cycle * 2 + [self.lobby, self.lobby],
                                  [2190, 2190, None, None, 2185, 2185, 2180, 2180, 2180])
        self.assertTrue(result)
        self.assertEqual(len(self.points), 6)
        self.progress.assert_called_with("已达目标", 2180, 0, 2)

    def test_drum_alone_retries_on_settlement_and_counts_once(self):
        defeat = screen("drum")
        result, _ = self.simulate(
            [self.lobby, self.lobby, self.question, defeat, defeat, screen(), self.lobby, self.lobby],
            [2190, 2190, None, None, 2167, 2167], interval=1.5,
        )
        self.assertTrue(result)
        self.assertEqual(len(self.points), 4)
        for x, y in self.points[-2:]:
            self.assertTrue(490 <= x <= 790 and 618 <= y <= 674)
        self.progress.assert_called_with("已达目标", 2167, 0, 1)

    def test_no_battle_when_score_invalid_unstable_or_already_at_target(self):
        result, _ = self.simulate([self.lobby] * 4, [None, 2190, 2180, 2180])
        self.assertTrue(result)
        self.assertEqual(self.points, [])
        result, report = self.simulate([self.lobby] * 3, [None] * 3, interval=16)
        self.assertFalse(result)
        self.assertIn("超时", report.reason)
        self.assertEqual(self.points, [])

    def test_unrelated_confirm_and_partial_dialog_are_not_clicked(self):
        result, _ = self.simulate([self.lobby, self.lobby, screen("confirm"), screen("exit", "question"),
                                   self.question, screen("drum"), self.lobby, self.lobby],
                                  [2190, 2190, 2176, 2176, 2176])
        self.assertTrue(result)
        self.assertEqual(len(self.points), 3)

    def test_stop_during_ocr_prevents_click(self):
        stop = Event()
        def read(*_):
            stop.set()
            return 2190
        with (patch.object(duel.DEVICE, "screenshot", return_value=self.lobby),
              patch.object(duel, "read_score", side_effect=read),
              patch.object(duel.DEVICE, "click") as click):
            _, report = run_task_call(lambda: duel.run(2100, stop), stop_event=stop)
        self.assertTrue(report.cancelled)
        click.assert_not_called()

    def test_score_uses_only_left_value(self):
        with patch.object(duel, "create_ocr") as create:
            for text, confidence, expected in [
                ("2190/2200", .99, 2190), ("2176 ／ 2200", .99, 2176),
                ("21902200", .99, None), ("2190/2200", .5, None), ("2190/22O0", .99, None),
            ]:
                create.return_value.ocr.return_value = [[(text, confidence)]]
                self.assertEqual(duel.read_score(self.lobby, "lobby"), expected)

    def test_progress_and_invalid_target(self):
        ui = ToolsPageMixin()
        ui.active_tool = "duel_drop"
        ui.tool_running = ui.running = False
        ui.tool_stop_event = Event()
        ui.duel_score, ui.duel_record, ui.tool_status = SimpleNamespace(), SimpleNamespace(), SimpleNamespace()
        ui.duel_target = SimpleNamespace(value="")
        ui._safe_update = Mock()
        ui.start_selected_tool()
        self.assertIn("整数", ui.tool_status.value)
        ui._apply_duel_progress("等待匹配", 2190, 1, 2)
        self.assertIn("2190", ui.duel_score.value)
        self.assertEqual("1 胜 · 2 负", ui.duel_record.value)
