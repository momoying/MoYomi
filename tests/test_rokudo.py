from contextlib import nullcontext
from io import BytesIO
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import cv2
import numpy as np

from module.assets import StartupAssets
from module import minitouch
from module.task_execution import record_frame, run_task_call
from tasks.RokuDo import rokudo
from ui_app.pages.settings import SettingsPageMixin
from ui_app.pages.tools import ToolsPageMixin


def place_template(frame, asset, x, y, scale=1, brightness=0):
    marker = rokudo.automation._load_template(asset.path)
    if scale != 1:
        marker = cv2.resize(marker, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
    height, width = marker.shape[:2]
    padding = 0
    if brightness:
        padding = 8
        marker = cv2.copyMakeBorder(marker, padding, padding, padding, padding, cv2.BORDER_REPLICATE)
        marker = cv2.convertScaleAbs(marker, alpha=.8, beta=brightness)
    frame[y - padding:y + height + padding, x - padding:x + width + padding] = marker
    return x, y, x + width, y + height


def island_map():
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    place_template(frame, rokudo.IMAGES["map_title"], 98, 26)
    place_template(frame, rokudo.IMAGES["map_summon_silver"], 1141, 589)
    return frame


class RokuDoTests(TestCase):
    def setUp(self):
        shell = patch.object(rokudo.automation, "adb_tap_shell", side_effect=lambda: nullcontext(None))
        self.addCleanup(shell.stop)
        shell.start()

    def test_minitouch_maps_landscape_to_touch_axes_and_sends_one_tap(self):
        viewport = (
            b"DisplayViewport{type=INTERNAL, valid=true, isActive=true, displayId=0, "
            b"orientation=1, logicalFrame=Rect(0, 0 - 1280, 720)}\n"
        )
        process = Mock(
            poll=Mock(return_value=None),
            stdout=BytesIO(viewport + b"v 1\n^ 10 720 1280 0\n$ 123\n"),
        )
        with patch.object(minitouch.subprocess, "Popen", return_value=process), \
                patch.object(minitouch.humanize, "tap_hold_ms", return_value=0):
            with minitouch.touch_session("adb.exe", "test-device") as device:
                self.assertTrue(device.tap(1279, 0))
                self.assertIsNone(device.tap(1280, 0))
                process.poll.return_value = 1
                self.assertIsNone(device.tap(20, 30))

        process.stdin.write.assert_called_once_with(b"d 0 720 1280 0\nc\nu 0\nc\n")
        process.stdin.close.assert_called_once()
        process.wait.assert_called_once_with(timeout=1)

    def test_minitouch_tap_holds_contact_for_humanized_duration(self):
        process = Mock(poll=Mock(return_value=None))
        device = minitouch.TouchInput(process, 0, 1280, 720, 1279, 719, 50)
        with patch.object(minitouch.time, "sleep") as wait, \
                patch.object(minitouch.humanize, "tap_hold_ms", return_value=90):
            self.assertTrue(device.tap(10, 20))

        process.stdin.write.assert_called_once_with(b"d 0 10 20 50\nc\nw 90\nu 0\nc\n")
        wait.assert_called_once_with(.09)

    def test_minitouch_swipe_preserves_duration_and_releases_contact(self):
        process = Mock(poll=Mock(return_value=None))
        device = minitouch.TouchInput(process, 0, 1280, 720, 1279, 719, 50)
        with patch.object(minitouch.time, "sleep") as wait:
            self.assertTrue(device.swipe(10, 20, 210, 220, 100))

        commands = process.stdin.write.call_args.args[0].splitlines()
        self.assertEqual(commands[:2], [b"d 0 10 20 50", b"c"])
        self.assertEqual(commands[-4:], [b"m 0 210 220 50", b"c", b"u 0", b"c"])
        self.assertEqual(sum(int(line.split()[1]) for line in commands if line.startswith(b"w ")), 100)
        wait.assert_called_once_with(.1)

    def test_trial_uses_adb_if_minitouch_disconnects_before_sending(self):
        selected = ("map", "神秘", ((30, 40, 50, 60),), "mystery_node")
        mini_tap = Mock(return_value=None)
        adb_tap = Mock(return_value=False)
        backend = Mock()
        with (
            patch.object(rokudo.automation, "connect_to_mumu", return_value=True),
            patch.object(rokudo.automation, "adb_tap_shell", return_value=nullcontext(adb_tap)),
            patch.object(rokudo.automation, "get_minitouch", return_value=Mock(tap=mini_tap)),
            patch.object(rokudo, "_wait_for_page", return_value=selected),
            patch.object(rokudo, "_wait"),
        ):
            self.assertFalse(rokudo.run(1, touch_callback=backend))

        mini_tap.assert_called_once()
        adb_tap.assert_called_once_with(*mini_tap.call_args.args)
        backend.assert_called_once_with("Minitouch 不可用，改用 ADB")

    def test_starting_in_courtyard_reports_wrong_page_immediately(self):
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        marker = rokudo.automation._load_template(StartupAssets.I_MAIN.path)
        height, width = marker.shape[:2]
        frame[155:155 + height, 653:653 + width] = marker

        with patch.object(rokudo.DEVICE, "screenshot", side_effect=[frame]) as capture:
            result, report = run_task_call(rokudo._wait_for_page, rokudo.ENTRY_PAGES, 15, None)

        self.assertIsNone(result)
        self.assertIn("截到的是庭院", report.reason)
        np.testing.assert_array_equal(report.frame, frame)
        capture.assert_called_once()

    def test_chained_bounty_invites_take_priority_over_the_visible_route(self):
        route = island_map()
        place_template(route, rokudo.NODES["神秘"], 650, 320)
        jade_invite = route.copy()
        accept_area = place_template(jade_invite, rokudo.IMAGES["bounty_accept"], 852, 472)
        reject_area = place_template(jade_invite, rokudo.IMAGES["bounty_reject"], 848, 560)
        other_invite = jade_invite.copy()
        place_template(jade_invite, rokudo.IMAGES["bounty_jade"], 682, 518)

        for accept_magatama in (False, True):
            with self.subTest(accept_magatama=accept_magatama):
                now = 0.0

                def wait(seconds, _stop_event):
                    nonlocal now
                    now += seconds

                with (
                    patch.object(rokudo.time, "monotonic", side_effect=lambda: now),
                    patch.object(rokudo, "_wait", side_effect=wait),
                    patch.object(rokudo.DEVICE, "screenshot", side_effect=[jade_invite, jade_invite, other_invite, route]),
                    patch.object(rokudo.DEVICE, "click", return_value=True) as click,
                ):
                    on_click = Mock()
                    progress = Mock()
                    found = rokudo._wait_for_page(
                        rokudo.ROUTE_PAGES, .2, None, click_callback=on_click,
                        accept_bounty_magatama=accept_magatama, progress_callback=progress,
                    )

                self.assertEqual(found[:2], ("map", "神秘"))
                first_template = "bounty_accept" if accept_magatama else "bounty_reject"
                self.assertEqual([item.args for item in progress.call_args_list], [
                    ("bounty", True), ("action", first_template), ("action", "bounty_reject"), ("bounty", False),
                ])
                self.assertEqual([item.args[0] for item in on_click.call_args_list], [first_template, "bounty_reject"])
                self.assertEqual(click.call_count, 2)
                for tap, area in zip(click.call_args_list, (accept_area if accept_magatama else reject_area, reject_area)):
                    x, y = tap.args
                    self.assertTrue(area[0] < x < area[2] and area[1] < y < area[3])

    def test_single_bounty_button_does_not_trigger_invite_handling(self):
        frame = island_map()
        place_template(frame, rokudo.NODES["神秘"], 650, 320)
        place_template(frame, rokudo.IMAGES["bounty_accept"], 852, 472)
        place_template(frame, rokudo.IMAGES["bounty_jade"], 682, 518)

        with patch.object(rokudo.DEVICE, "screenshot", return_value=frame), patch.object(rokudo.DEVICE, "click") as click:
            found = rokudo._wait_for_page(rokudo.ROUTE_PAGES, 1, None, accept_bounty_magatama=True)

        self.assertEqual(found[:2], ("map", "神秘"))
        click.assert_not_called()

    def test_stuck_bounty_invite_stops_without_clicking_the_route(self):
        frame = island_map()
        place_template(frame, rokudo.NODES["神秘"], 650, 320)
        place_template(frame, rokudo.IMAGES["bounty_accept"], 852, 472)
        place_template(frame, rokudo.IMAGES["bounty_reject"], 848, 560)
        now = 0.0

        def wait(seconds, _stop_event):
            nonlocal now
            now += seconds

        with (
            patch.object(rokudo, "BOUNTY_TIMEOUT", 1.5),
            patch.object(rokudo.time, "monotonic", side_effect=lambda: now),
            patch.object(rokudo, "_wait", side_effect=wait),
            patch.object(rokudo.DEVICE, "screenshot", return_value=frame),
            patch.object(rokudo.DEVICE, "click", return_value=True),
        ):
            on_click = Mock()
            result, report = run_task_call(rokudo._wait_for_page, rokudo.ROUTE_PAGES, 1, None, click_callback=on_click)

        self.assertIsNone(result)
        self.assertIn("悬赏协作邀请未能关闭", report.reason)
        self.assertEqual([item.args[0] for item in on_click.call_args_list], ["bounty_reject", "bounty_reject"])

    def test_tools_refresh_stale_mumu_target_before_launch(self):
        class Dashboard(ToolsPageMixin, SettingsPageMixin):
            pass

        dashboard = Dashboard()
        dashboard.active_tool = "story_skip"
        dashboard.running = dashboard.tool_running = False
        dashboard.mumu_path_field = SimpleNamespace(value="C:/MuMu")
        dashboard.adb_path_field = SimpleNamespace(value="C:/MuMu/adb.exe")
        dashboard.settings_message = SimpleNamespace()
        dashboard.mumu_instance = SimpleNamespace(value="0")
        dashboard.mumu_instances = [{"index": "0", "name": "MuMu 0", "adb_port": "127.0.0.1:16384"}]
        dashboard.tool_stop_event = Event()
        dashboard.page = SimpleNamespace(run_thread=Mock())
        dashboard._update_mumu_status = Mock()
        dashboard._begin_tool_run = Mock()
        dashboard._safe_update = Mock()
        dashboard.save_settings = Mock(side_effect=lambda: dashboard._selected_mumu() == running_instance)
        running_instance = {"index": "1", "name": "MuMu 1", "adb_port": "127.0.0.1:16416"}

        with (
            patch("ui_app.pages.settings.resolve_mumu_manager_path") as manager_path,
            patch("ui_app.pages.settings.resolve_mumu_adb_path", return_value=None),
            patch("ui_app.pages.settings.discover_running_mumu_instances", return_value=[running_instance]),
        ):
            manager_path.return_value.is_file.return_value = True
            dashboard.start_selected_tool()

        self.assertEqual(dashboard.mumu_instance.value, "1")
        dashboard.page.run_thread.assert_called_once_with(dashboard._tool_worker, "story_skip")

    def test_elite_rewards_and_clear_limit(self):
        rect = (0, 0, 10, 10)
        route = [
            ("map", "混沌"), ("elite_monster", None), ("elite_challenge", None),
            ("elite_buff_first", None), ("elite_buff_second", None), ("combat_reward", None),
            ("boss", None), ("final_reward", None), ("results", None), ("start", None),
        ]
        pages = iter([
            ("resume", None), *route,
            ("confirm", None), ("lineup", None), ("relic", None), ("initial_buff", None),
            *route,
        ])

        def next_page(expected, _timeout, _stop_event, *, previous, **_kwargs):
            if previous is not None and previous[0] == "map":
                self.assertEqual(rokudo.automation.config["screenshot_speed"], .20)
            elif "map" in expected:
                self.assertEqual(rokudo.automation.config["screenshot_speed"], .30)
            page, node = next(pages)
            self.assertIn(page, expected)
            template = "chaos_node" if page == "map" else page
            return page, node, rokudo.FIXED_CLICK_AREAS.get(page, (rect,)), template

        on_click = Mock()
        timing = Mock()
        device = Mock()
        device.random_point.side_effect = [(5 + i, 5) for i in range(24)]
        waits = Mock()
        with (
            patch.object(rokudo.automation, "connect_to_mumu", return_value=True),
            patch.object(rokudo, "DEVICE", device),
            patch.object(rokudo, "_wait_for_page", side_effect=next_page),
            patch.object(rokudo.time, "monotonic", side_effect=[100.0, 160.0]),
            patch.object(rokudo, "_wait", waits),
            patch.object(rokudo.random, "choice", side_effect=lambda areas: areas[-1]),
            patch.object(rokudo.random, "uniform", return_value=.15),
        ):
            self.assertTrue(rokudo.run(2, Event(), on_click, timing_callback=timing))

        self.assertEqual(device.click.call_count, 24)
        self.assertEqual(on_click.call_count, 24)
        timing.assert_called_once_with(60.0, 60.0, 1)
        self.assertEqual(on_click.call_args_list[0].args, ("resume", device.click.call_args_list[0].args))
        self.assertEqual(on_click.call_args_list[1].args, ("chaos_node", device.click.call_args_list[1].args))
        self.assertEqual(on_click.call_args_list[10].args, ("start", device.click.call_args_list[10].args))
        for page, click_index in (("combat_reward", 6), ("final_reward", 8), ("results", 9)):
            self.assertEqual(device.random_point.call_args_list[click_index].args,
                             (rokudo.FIXED_CLICK_AREAS[page][-1],))
        self.assertEqual([c.args[0] for c in waits.call_args_list if c.args[0] >= 1], [5, 10, 5, 10])
        click_delays = [c.args[0] for c in waits.call_args_list if c.args[0] < 1]
        self.assertAlmostEqual(click_delays[6], .35)
        self.assertAlmostEqual(click_delays[20], .35)
        self.assertEqual(click_delays[8], .15)
        self.assertIsNone(next(pages, None))

    def test_average_uses_only_completed_runs_started_at_the_opening_page(self):
        full_run = (*rokudo.START_PAGES, "boss", "final_reward", "results")
        for entry in ("start", "confirm", "lineup", "boss", "results"):
            with self.subTest(entry=entry):
                passes = iter((*full_run[full_run.index(entry):], *full_run, *full_run, "start"))
                timing = Mock()
                progress = Mock()
                clock = [0.0, 100.0, 120.0, 160.0]
                expected_timings = [(100.0, 100.0, 1), (40.0, 70.0, 2)]
                if entry == "start":
                    clock.extend((170.0, 210.0))
                    expected_timings.append((40.0, 60.0, 3))

                def next_page(expected, *_args, **_kwargs):
                    page = next(passes)
                    self.assertIn(page, expected)
                    return page, None, (), page

                with (
                    patch.object(rokudo.automation, "connect_to_mumu", return_value=True),
                    patch.object(rokudo, "_wait_for_page", side_effect=next_page),
                    patch.object(rokudo, "_click_match", return_value=True),
                    patch.object(rokudo, "_wait"),
                    patch.object(rokudo.time, "monotonic", side_effect=clock),
                ):
                    self.assertTrue(rokudo.run(3, timing_callback=timing, progress_callback=progress))
                self.assertEqual([c.args[1] for c in progress.call_args_list if c.args[0] == "completed"], [1, 2, 3])
                self.assertEqual([call.args for call in timing.call_args_list], expected_timings)

    def test_boss_uses_blessing_before_opening_final_reward(self):
        def screen(*names):
            frame = np.zeros((720, 1280, 3), dtype=np.uint8)
            for name in names:
                asset = rokudo.IMAGES[name]
                marker = rokudo.automation._load_template(asset.path)
                height, width = marker.shape[:2]
                left, top = asset.region[0]
                frame[top:top + height, left:left + width] = marker
            return frame

        popup = screen("blessing_prompt", "use_blessing")
        self.assertEqual(rokudo._recognize(popup, rokudo.ENTRY_PAGES)[0], "blessing")
        self.assertIsNone(rokudo._recognize(screen("use_blessing"), ("blessing",)))
        boss = screen("boss_title", "challenge")
        frames = iter(zip((0, .5, .7, .9, 1.1, 1.3),
                          (boss, boss, popup, screen("final_reward"), screen("results"),
                           screen("map_title", "start"))))
        now = 0.0

        def capture():
            nonlocal now
            now, frame = next(frames)
            return frame

        on_click = Mock()
        with (
            patch.object(rokudo.automation, "connect_to_mumu", return_value=True),
            patch.object(rokudo.DEVICE, "screenshot", side_effect=capture),
            patch.object(rokudo.DEVICE, "click", return_value=True),
            patch.object(rokudo.time, "monotonic", side_effect=lambda: now),
            patch.object(rokudo, "_wait"),
        ):
            self.assertTrue(rokudo.run(1, click_callback=on_click))

        self.assertEqual([call.args[0] for call in on_click.call_args_list],
                         ["challenge", "challenge", "use_blessing", "final_reward", "results"])
        x, y = on_click.call_args_list[2].args[1]
        left, top, right, bottom = rokudo._find(popup, "use_blessing")
        self.assertTrue(left <= x < right and top <= y < bottom)

    def test_minimap_and_overlapping_labels_are_excluded_before_priority_selection(self):
        for x, y in ((1052, 123), (1120, 160), (1028, 203), (1052, 270)):
            with self.subTest(x=x, y=y):
                frame = island_map()
                place_template(frame, rokudo.NODES["神秘"], x, y)
                self.assertIsNone(rokudo._map_node(frame))
                safe = place_template(frame, rokudo.NODES["鏖战"], 645, 408)
                self.assertEqual(rokudo._map_node(frame), ("鏖战", safe, "normal_node"))

    def test_minimap_guard_runs_before_both_touch_backends(self):
        match = ("map", "鏖战", ((1052, 123, 1078, 184),), "normal_node")
        callback, tap = Mock(), Mock()
        with patch.object(rokudo.DEVICE, "click", return_value=True) as click:
            for point in ((1063, 149), (1040, 270)):
                for backend in (None, tap):
                    self.assertIsNone(rokudo._click_match(match, callback, point, island_tap=backend))
            click.assert_not_called()
            tap.assert_not_called()
            callback.assert_not_called()
            for point in ((1039, 270), (1040, 271)):
                self.assertTrue(rokudo._click_match(match, callback, point))
            self.assertTrue(rokudo._click_match(("boss", None, (), "challenge"), callback, (1063, 149)))

    def test_blocked_first_tap_reselects_without_entering_battle_wait(self):
        frame = island_map()
        place_template(frame, rokudo.NODES["鏖战"], 645, 408)
        callback = Mock()
        with (
            patch.object(rokudo.automation, "connect_to_mumu", return_value=True),
            patch.object(rokudo.automation, "get_minitouch", return_value=None),
            patch.object(rokudo.DEVICE, "screenshot", side_effect=[frame, frame]),
            patch.object(rokudo.DEVICE, "random_point", side_effect=[(1063, 149), (658, 440)]),
            patch.object(rokudo.DEVICE, "click", return_value=False) as click,
            patch.object(rokudo, "_wait"),
        ):
            self.assertFalse(rokudo.run(1, click_callback=callback))
        click.assert_called_once_with(658, 440, retry_on_failure=False, pre_delay=False)
        callback.assert_called_once_with("normal_node", (658, 440))

    def test_blocked_retry_does_not_consume_the_retry_budget(self):
        frame = island_map()
        selected = ("map", "鏖战", ((645, 408, 671, 469),), "normal_node")
        arrived = ("normal_challenge", None, (), "challenge")
        blocked = ("鏖战", (1052, 123, 1078, 184), "normal_node")
        safe = ("鏖战", selected[2][0], "normal_node")
        now = 0

        def wait(seconds, _stop):
            nonlocal now
            now += seconds

        with (
            patch.object(rokudo.time, "monotonic", side_effect=lambda: now),
            patch.object(rokudo, "_wait", side_effect=wait),
            patch.object(rokudo.DEVICE, "screenshot", return_value=frame),
            patch.object(rokudo.DEVICE, "click", return_value=True) as click,
            patch.object(rokudo, "_map_node", side_effect=[blocked, safe]),
            patch.object(rokudo, "_recognize", side_effect=lambda *_: arrived if click.called else None),
            patch.object(rokudo, "ISLAND_RETRY_LIMIT", 1),
        ):
            self.assertEqual(rokudo._wait_for_page(rokudo.NODE_PAGES["鏖战"], 5, None, previous=selected), arrived)
        click.assert_called_once_with(658, 438, retry_on_failure=False, pre_delay=False)

    def test_scaled_high_priority_island_clicks_only_matched_text(self):
        frame = island_map()
        positions = ((80, 164), (621, 328), (1160, 295))
        for target in positions:
            snapshot = frame.copy()
            for x, y in positions:
                if (x, y) == target:
                    sign = place_template(snapshot, rokudo.NODES["宁息"], x, y, .9)
                else:
                    place_template(snapshot, rokudo.NODES["鏖战"], x, y)
            match = rokudo._recognize(snapshot, rokudo.ROUTE_PAGES)
            self.assertEqual(match, ("map", "宁息", (sign,), "shop_node"))
            with patch.object(rokudo.DEVICE, "click", return_value=True) as click:
                self.assertTrue(rokudo._click_match(match, None))
            x, y = click.call_args.args
            left, top, right, bottom = sign
            self.assertTrue(left <= x < right and top <= y < bottom)

    def test_each_island_uses_its_text_at_different_positions_and_scales(self):
        frame = island_map()
        self.assertIsNone(rokudo._map_node(frame))
        for node, asset in rokudo.NODES.items():
            for x, y, scale in ((122, 331, 1.1), (613, 196, .65), (1081, 403, 1)):
                with self.subTest(node=node, scale=scale):
                    snapshot = frame.copy()
                    sign = place_template(snapshot, asset, x, y, scale, brightness=37)
                    self.assertEqual(rokudo._map_node(snapshot), (node, sign, asset.name))

    def test_three_island_map_clicks_first_match_during_animation(self):
        map_frame = island_map()
        place_template(map_frame, rokudo.NODES["鏖战"], 285, 330)
        place_template(map_frame, rokudo.NODES["混沌"], 645, 416)
        asset = rokudo.NODES["神秘"]
        distant, near = map_frame.copy(), map_frame.copy()
        left, top, right, bottom = place_template(distant, asset, 622, 170, .65)
        place_template(near, asset, 780, 240, .75)
        island_tap = Mock(return_value=False)

        with (
            patch.object(rokudo.automation, "connect_to_mumu", return_value=True),
            patch.object(rokudo.automation, "adb_tap_shell", return_value=nullcontext(island_tap)),
            patch.object(rokudo.DEVICE, "screenshot", side_effect=[distant, near]) as capture,
            patch.object(rokudo.DEVICE, "click") as click,
            patch.object(rokudo, "_wait"),
            patch("module.humanize.pre_click_delay_s") as click_delay,
        ):
            self.assertFalse(rokudo.run(1))

        capture.assert_called_once()
        click_delay.assert_not_called()
        click.assert_not_called()
        island_tap.assert_called_once()
        x, y = island_tap.call_args.args
        self.assertTrue(left <= x < right and top <= y < bottom, (x, y))

    def test_map_tap_rechecks_then_retries_at_fresh_coordinates_up_to_five_times(self):
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        selected = ("map", "神秘", ((357, 454, 420, 533),), "mystery_node")
        areas = (
            (890, 280, 953, 359),
            (357, 418, 420, 497),
            (427, 308, 490, 387),
            (457, 258, 520, 337),
            (560, 318, 623, 397),
        )
        shifted = [("神秘", area, "mystery_node") for area in areas]
        arrived = ("mystery", None, rokudo.FIXED_CLICK_AREAS["mystery"], "mystery_title")
        expected = rokudo.NODE_PAGES["神秘"]
        now = 0
        capture_times = []
        tap_times = []

        def wait(seconds, _stop_event):
            nonlocal now
            now += seconds

        def capture():
            capture_times.append(round(now, 2))
            return frame

        def tap(*_args):
            tap_times.append(round(now, 2))
            return True

        with (
            patch.object(rokudo.DEVICE, "screenshot", side_effect=capture),
            patch.object(rokudo.time, "monotonic", side_effect=lambda: now),
            patch.object(rokudo, "_recognize", side_effect=lambda *_: arrived if now >= 4.3 else None),
            patch.object(rokudo, "_is_map", return_value=True) as verify_map,
            patch.object(rokudo, "_map_node", side_effect=shifted) as locate,
            patch.object(rokudo, "_wait", side_effect=wait),
            patch.object(rokudo.random, "uniform", return_value=.50),
            patch.object(rokudo, "_click_match", side_effect=tap) as click,
        ):
            self.assertEqual(rokudo._wait_for_page(expected, 5, None, previous=selected), arrived)
        self.assertEqual(verify_map.call_count, 5)
        self.assertEqual(locate.call_count, 5)
        self.assertTrue(all(call.args == (frame, selected) for call in locate.call_args_list))
        self.assertEqual(capture_times[:4], [.50, .70, 1.20, 1.40])
        self.assertEqual(tap_times, [.70, 1.40, 2.10, 2.80, 3.50])
        self.assertEqual([call.args[-1] for call in click.call_args_list],
                         [(921, 319), (388, 476), (458, 328), (488, 297), (591, 376)])

    def test_reward_click_areas_stay_clear_of_summon(self):
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        place_template(frame, rokudo.IMAGES["combat_buff"], 1050, 558)
        choice = rokudo._recognize(frame, ("normal_buff",))
        self.assertIsNotNone(choice)
        areas = [choice[2]]
        areas.extend(rokudo.FIXED_CLICK_AREAS[page]
                     for page in ("combat_reward", "final_reward", "results"))

        for rectangles in areas:
            for left, top, right, bottom in rectangles:
                self.assertLess(left, right)
                self.assertLess(top, bottom)
                self.assertTrue(right <= 1095 or bottom <= 565)

    def test_leave_waits_one_second_before_recognition_and_after_a_retry(self):
        old_frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        place_template(old_frame, rokudo.IMAGES["shop_title"], 98, 26)
        place_template(old_frame, rokudo.IMAGES["leave"], 1150, 620)
        previous = rokudo._recognize(old_frame, ("shop",))
        self.assertEqual(previous[3], "leave")
        map_frame = island_map()
        place_template(map_frame, rokudo.NODES["神秘"], 650, 320)
        for map_ready_at, expected_captures, expected_clicks in ((1, [1], []), (2, [1, 2], [1])):
            with self.subTest(map_ready_at=map_ready_at):
                now = 0.0
                capture_times = []
                click_times = []

                def wait(seconds, _stop_event):
                    nonlocal now
                    now += seconds

                def capture():
                    capture_times.append(now)
                    return old_frame if now < map_ready_at else map_frame

                def click(*_args):
                    click_times.append(now)
                    return True

                with (
                    patch.object(rokudo.DEVICE, "screenshot", side_effect=capture),
                    patch.object(rokudo.time, "monotonic", side_effect=lambda: now),
                    patch.object(rokudo, "_wait", side_effect=wait),
                    patch.object(rokudo, "_click_match", side_effect=click),
                ):
                    match = rokudo._wait_for_page(rokudo.ROUTE_PAGES, 3, None, previous=previous)

                self.assertEqual(match[:2], ("map", "神秘"))
                self.assertEqual(capture_times, expected_captures)
                self.assertEqual(click_times, expected_clicks)

    def test_treasure_and_hub_only_retry_leave_if_the_map_has_not_appeared(self):
        map_without_island = island_map()
        route = map_without_island.copy()
        place_template(route, rokudo.NODES["神秘"], 650, 320)

        for page, marker, position in (("treasure", "treasure", (550, 180)), ("hub", "hub_title", (98, 26))):
            old_frame = np.zeros_like(route)
            place_template(old_frame, rokudo.IMAGES[marker], *position)
            place_template(old_frame, rokudo.IMAGES["leave"], 1150, 620)
            previous = rokudo._recognize(old_frame, (page,))
            self.assertEqual(previous[3], "leave")
            for map_ready_at, map_seen_early, expected_retries in (
                (2, False, 0), (7, True, 0), (12, False, 1),
            ):
                with self.subTest(page=page, map_ready_at=map_ready_at, map_seen_early=map_seen_early):
                    now = 0.0
                    retries = []

                    def wait(seconds, _stop_event):
                        nonlocal now
                        now += seconds

                    def capture():
                        if now >= map_ready_at:
                            return route
                        if map_seen_early and 2 <= now < 5:
                            return map_without_island
                        return old_frame

                    def tap(match, _callback, _point):
                        retries.append((now, match[3]))
                        return True

                    with (
                        patch.object(rokudo.DEVICE, "screenshot", side_effect=capture),
                        patch.object(rokudo.time, "monotonic", side_effect=lambda: now),
                        patch.object(rokudo, "_wait", side_effect=wait),
                    ):
                        found = rokudo._wait_for_page(rokudo.ROUTE_PAGES, 15, None, previous=previous, click_match=tap)

                    self.assertEqual(found[:2], ("map", "神秘"))
                    self.assertEqual(len(retries), expected_retries)
                    if retries:
                        retry_at, action = retries[0]
                        self.assertEqual(action, "leave")
                        self.assertGreaterEqual(retry_at, 5)
                        self.assertLessEqual(retry_at, 5 + rokudo.MAP_POLL_INTERVAL)

    def test_leave_timeout_cancels_summon_and_rechecks_island_once(self):
        popup = np.zeros((720, 1280, 3), dtype=np.uint8)
        cancel_area = place_template(popup, rokudo.IMAGES["summon_cancel"], 436, 407)
        map_frame = island_map()
        place_template(map_frame, rokudo.NODES["神秘"], 650, 320)
        previous = ("hub", None, ((1150, 620, 1200, 670),), "leave")
        timeout = 1.5

        for recovered_frame in (map_frame, popup, np.zeros_like(popup)):
            with self.subTest(island_found=recovered_frame is map_frame, popup_still_open=recovered_frame is popup):
                now = 0.0
                capture_times = []
                click_times = []
                on_click = Mock()

                def wait(seconds, _stop_event):
                    nonlocal now
                    now += seconds

                def capture():
                    capture_times.append(now)
                    return recovered_frame if click_times else popup

                def tap(*_point, **_options):
                    click_times.append(now)
                    return True

                with (
                    patch.object(rokudo.time, "monotonic", side_effect=lambda: now),
                    patch.object(rokudo, "_wait", side_effect=wait),
                    patch.object(rokudo.DEVICE, "screenshot", side_effect=capture),
                    patch.object(rokudo.DEVICE, "click", side_effect=tap) as click,
                ):
                    result, report = run_task_call(
                        rokudo._wait_for_page, rokudo.ROUTE_PAGES, timeout, None,
                        previous=previous, click_callback=on_click,
                    )

                click.assert_called_once()
                x, y = click.call_args.args
                left, top, right, bottom = cancel_area
                self.assertTrue(left < x < right and top < y < bottom)
                on_click.assert_called_once_with("summon_cancel", (x, y))
                self.assertGreaterEqual(click_times[0], timeout)
                self.assertEqual(capture_times[-2:], [click_times[0], click_times[0] + .5])
                if recovered_frame is map_frame:
                    self.assertEqual(result[:2], ("map", "神秘"))
                    self.assertIsNone(report.reason)
                else:
                    self.assertIsNone(result)
                    self.assertIn("点击「离开」后，等待下一界面超时", report.reason)

    def test_reward_popup_retries_in_lower_blank_area_until_page_changes(self):
        def reward_frame(name):
            asset = rokudo.IMAGES[name]
            marker = rokudo.automation._load_template(asset.path)
            height, width = marker.shape[:2]
            left, top = asset.region[0]
            frame = np.zeros((720, 1280, 3), dtype=np.uint8)
            frame[top:top + height, left:left + width] = marker
            return frame

        popup = reward_frame("final_reward")
        results = reward_frame("results")
        loading = np.zeros_like(popup)
        previous = rokudo._recognize(popup, ("final_reward",))
        expected = ("results",)
        left, top, right, bottom = previous[2][-1]

        for next_frame in (results, popup):
            with self.subTest(switched=next_frame is results):
                now = 0.0
                frames = iter(zip((.49, .5, 1, 1.5, 3.5, 3.75, 4, 7, 8),
                                  (popup, popup, popup, popup, loading, popup, popup, next_frame, next_frame)))
                tap_times = []
                on_click = Mock()

                def capture():
                    nonlocal now
                    now, frame = next(frames)
                    record_frame(frame)
                    return frame

                def tap(*_point, **_options):
                    tap_times.append(now)
                    return True

                with (
                    patch.object(rokudo.DEVICE, "screenshot", side_effect=capture),
                    patch.object(rokudo.time, "monotonic", side_effect=lambda: now),
                    patch.object(rokudo, "_wait"),
                    patch.object(rokudo.DEVICE, "click", side_effect=tap) as click,
                ):
                    result, report = run_task_call(
                        rokudo._wait_for_page, expected, 8, None, previous=previous, click_callback=on_click,
                    )
                self.assertEqual(result, rokudo._recognize(next_frame, expected))
                self.assertEqual(tap_times, [.5, 1.5, 4])
                points = [call.args for call in click.call_args_list]
                self.assertEqual(len(set(points)), 3)
                self.assertTrue(all(left < x < right and top < y < bottom for x, y in points))
                self.assertEqual([call.args for call in on_click.call_args_list],
                                 [("final_reward", point) for point in points])
                if next_frame is popup:
                    self.assertIn("点击「获得最终奖励」后，等待下一界面超时（已补点 3 次）", report.reason)
                    np.testing.assert_array_equal(report.frame, popup)
                else:
                    self.assertEqual(now, 7)
                    self.assertIsNone(report.reason)
