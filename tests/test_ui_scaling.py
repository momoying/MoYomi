from __future__ import annotations

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import flet as ft

from ui_app.dashboard import AssistantDashboard
from ui_app.window_layout import CANVAS_HEIGHT, CANVAS_WIDTH, fit_canvas, fit_window


class WindowScalingTests(unittest.TestCase):
    def test_initial_window_fits_work_area_at_different_resolutions_and_dpi(self):
        for physical_width, physical_height, dpi in (
            (1366, 728, 1), (1920, 1032, 1), (1920, 1032, 1.25),
            (1920, 1032, 1.5), (3840, 2080, 2),
        ):
            with self.subTest(screen=(physical_width, physical_height), dpi=dpi):
                width, height = fit_window((physical_width / dpi, physical_height / dpi))
                self.assertLessEqual(width * dpi, physical_width * 0.9 + 0.001)
                self.assertLessEqual(height * dpi, physical_height * 0.9 + 0.001)
                self.assertAlmostEqual(width / height, 1350 / 860)
        self.assertEqual(fit_window(None), (1350, 860))

    def test_canvas_keeps_proportions_and_centers_at_any_viewport(self):
        for width, height in ((1334, 821), (996, 606), (1920, 1032), (700, 1000)):
            with self.subTest(viewport=(width, height)):
                scale, left, top = fit_canvas(width, height)
                self.assertGreater(scale, 0)
                self.assertGreaterEqual(left, -0.001)
                self.assertGreaterEqual(top, -0.001)
                self.assertAlmostEqual(left * 2 + CANVAS_WIDTH * scale, width)
                self.assertAlmostEqual(top * 2 + CANVAS_HEIGHT * scale, height)
                self.assertTrue(abs(left) < 0.001 or abs(top) < 0.001)
        for width, height in ((0, 0), (-1, 500), (float("nan"), 500), (500, float("inf"))):
            self.assertIsNone(fit_canvas(width, height))

    def test_monitor_changes_clamp_normal_window_and_preserve_maximized_window(self):
        dashboard = object.__new__(AssistantDashboard)
        dashboard.page = SimpleNamespace(title="MoYomi", window=ft.Window())
        dashboard._safe_update = Mock()
        with patch("ui_app.pages.layout.windows_work_area", return_value=(1920, 1032)):
            dashboard._configure_window()
        self.assertIsNone(dashboard.page.window.alignment)
        self.assertAlmostEqual(dashboard.page.window.aspect_ratio, 1350 / 860)
        self.assertTrue(dashboard.page.window.maximizable)
        with patch("ui_app.pages.layout.windows_work_area", return_value=(1280, 688)):
            dashboard._fit_window_to_screen()
            width, height = dashboard.page.window.width, dashboard.page.window.height
            self.assertLess(height, 688)
            self.assertLessEqual(dashboard.page.window.min_height, height)
            dashboard.page.window.width = width - 20
            dashboard._fit_window_to_screen()
            self.assertEqual(dashboard.page.window.width, width - 20)
        dashboard.page.window.maximized = True
        with patch("ui_app.pages.layout.windows_work_area", return_value=(1000, 600)):
            dashboard._fit_window_to_screen()
        self.assertEqual(dashboard.page.window.width, width - 20)

    def test_scaling_preserves_hit_testing_and_does_not_change_design_size(self):
        dashboard = object.__new__(AssistantDashboard)
        dashboard.page = SimpleNamespace(title="MoYomi")
        dashboard._window_work_area = None
        dashboard._layout_surface = ft.Container(width=CANVAS_WIDTH, height=CANVAS_HEIGHT)
        dashboard._safe_update = Mock()
        with patch("ui_app.pages.layout.windows_work_area", return_value=None):
            dashboard._on_viewport_size_change(SimpleNamespace(width=996, height=606))
        surface = dashboard._layout_surface
        self.assertEqual((surface.width, surface.height), (CANVAS_WIDTH, CANVAS_HEIGHT))
        self.assertTrue(surface.scale.transform_hit_tests)
        self.assertIsNone(surface.scale.scale_x)
        self.assertIsNone(surface.scale.scale_y)
        self.assertAlmostEqual(surface.scale.scale, 606 / CANVAS_HEIGHT)

    def test_rebuilding_theme_preserves_the_viewport_scale_until_the_next_resize(self):
        dashboard = object.__new__(AssistantDashboard)
        dashboard.page = SimpleNamespace(title="MoYomi", window=ft.Window(), controls=[])
        dashboard.settings = {}
        dashboard.active_section = "tools"
        dashboard.update_notice = ft.Text()
        dashboard.running_badge = ft.Text()
        dashboard._build_daily_page = ft.Column
        dashboard._build_tools_page = ft.Column
        dashboard._build_settings_page = ft.Column
        dashboard._build_navigation = ft.Row
        dashboard._apply_navigation_style = Mock()
        dashboard.refresh_cards = Mock()
        dashboard._show_section = Mock()
        dashboard._safe_update = Mock()

        with patch("ui_app.pages.layout.windows_work_area", return_value=None):
            dashboard._configure_window()
            dashboard.page.controls.append(dashboard._build_layout())
            dashboard._on_viewport_size_change(SimpleNamespace(width=1266, height=778))
            original = dashboard._layout_surface
            dashboard._rebuild_theme_layout()

            rebuilt = dashboard._layout_surface
            self.assertIsNot(rebuilt, original)
            self.assertEqual((rebuilt.scale.scale, rebuilt.left, rebuilt.top),
                             (original.scale.scale, original.left, original.top))

            dashboard._on_viewport_size_change(SimpleNamespace(width=996, height=606))
            dashboard._on_viewport_size_change(SimpleNamespace(width=1266, height=778))
            self.assertEqual((rebuilt.scale.scale, rebuilt.left, rebuilt.top),
                             (original.scale.scale, original.left, original.top))


class WindowCloseTests(unittest.IsolatedAsyncioTestCase):
    async def test_close_stops_daily_and_tool_workers_before_destroying_window(self):
        dashboard = object.__new__(AssistantDashboard)
        dashboard.stop_event = threading.Event()
        dashboard.tool_stop_event = threading.Event()
        dashboard.screenshot_stop_event = threading.Event()
        dashboard._super_oni_lock = threading.RLock()
        slot_event = threading.Event()
        dashboard._super_oni_runs = {1: {"stop_event": slot_event}}

        async def destroy():
            self.assertTrue(dashboard.stop_event.is_set())
            self.assertTrue(dashboard.tool_stop_event.is_set())
            self.assertTrue(dashboard.screenshot_stop_event.is_set())
            self.assertTrue(slot_event.is_set())

        window = SimpleNamespace(destroy=AsyncMock(side_effect=destroy))
        dashboard.page = SimpleNamespace(window=window)
        await dashboard._on_window_event(SimpleNamespace(type=ft.WindowEventType.CLOSE))
        window.destroy.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
