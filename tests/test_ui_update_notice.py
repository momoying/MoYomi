from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import flet as ft

from module import updater
from ui_app.dashboard import AssistantDashboard


class UpdateNoticeTests(unittest.IsolatedAsyncioTestCase):
    def test_selected_mumu_port_appears_in_window_title(self):
        dashboard = object.__new__(AssistantDashboard)
        dashboard.page = SimpleNamespace(title="")
        dashboard.mumu_instances = [
            {"index": "0", "adb_port": "127.0.0.1:16384"}
        ]
        dashboard.mumu_instance = ft.Dropdown(value="0")
        dashboard.mumu_status = ft.Text()

        dashboard._update_mumu_status()

        self.assertIn("16384", dashboard.page.title)

    async def test_startup_update_stays_in_header_until_clicked(self):
        dashboard = object.__new__(AssistantDashboard)
        dashboard.page = SimpleNamespace(show_dialog=Mock())
        dashboard.running = False
        dashboard.tool_running = False
        dashboard.available_update = None
        dashboard.update_check_button = ft.Button()
        dashboard.update_status = ft.Text()
        dashboard.update_notice = ft.TextButton(visible=False)
        dashboard.update_dialog_title = ft.Text()
        dashboard.update_dialog_notes = ft.Text()
        dashboard.update_dialog_message = ft.Text()
        dashboard.update_progress = ft.ProgressRing()
        dashboard.update_install_button = ft.Button()
        dashboard.update_dialog = ft.AlertDialog()
        dashboard._safe_update = Mock()
        release = updater.ReleaseInfo(
            version="1.2.3",
            tag_name="v1.2.3",
            name="v1.2.3",
            notes="更新说明",
            page_url="https://github.com/momoying/MoYomi/releases/tag/v1.2.3",
            ota_url="",
            full_url="",
        )

        with (
            patch.object(updater, "is_git_checkout", return_value=False),
            patch.object(updater, "check_for_update", return_value=release),
        ):
            await dashboard._check_for_updates(silent=True)

        self.assertTrue(dashboard.update_notice.visible)
        self.assertIn("1.2.3", dashboard.update_notice.content)
        dashboard.page.show_dialog.assert_not_called()
        dashboard.show_available_update()
        dashboard.page.show_dialog.assert_called_once_with(dashboard.update_dialog)

    def test_repeated_show_available_update_does_not_raise_when_already_opened(self):
        dashboard = object.__new__(AssistantDashboard)
        dashboard.available_update = updater.ReleaseInfo(
            version="1.9.2",
            tag_name="v1.9.2",
            name="v1.9.2",
            notes="",
            page_url="https://github.com/momoying/MoYomi/releases/tag/v1.9.2",
            ota_url="",
            full_url="",
        )
        dashboard.update_dialog = ft.AlertDialog(open=True)
        dashboard._safe_update = Mock()

        # 场景 1：底层 show_dialog 抛出 Dialog is already opened 时不崩溃。
        dashboard.page = SimpleNamespace(
            show_dialog=Mock(side_effect=[None, RuntimeError("Dialog is already opened")])
        )
        dashboard.show_available_update()
        dashboard.show_available_update()
        self.assertEqual(dashboard.page.show_dialog.call_count, 2)

        # 场景 2：弹窗仍在 _dialogs.controls 且 open=True 时不重复调用 show_dialog。
        dashboard.page = SimpleNamespace(
            _dialogs=SimpleNamespace(controls=[dashboard.update_dialog]),
            show_dialog=Mock(),
        )
        dashboard.show_available_update()
        dashboard.page.show_dialog.assert_not_called()
        dashboard._safe_update.assert_not_called()

        # 场景 3：弹窗仍在 _dialogs.controls 但 open=False 时重新拉起并刷新。
        dashboard.update_dialog.open = False
        dashboard.show_available_update()
        self.assertTrue(dashboard.update_dialog.open)
        dashboard.page.show_dialog.assert_not_called()
        dashboard._safe_update.assert_called_once()

    def test_update_progress_updates_bar_percent_size_and_speed(self):
        dashboard = object.__new__(AssistantDashboard)
        dashboard.update_progress_panel = ft.Container(visible=False)
        dashboard.update_progress = ft.ProgressBar(visible=False)
        dashboard.update_progress_percent = ft.Text()
        dashboard.update_progress_bytes = ft.Text()
        dashboard.update_progress_speed = ft.Text()
        dashboard.update_dialog_message = ft.Text()
        dashboard.update_cancel_button = ft.TextButton(visible=True, disabled=False)

        dashboard._apply_update_progress(
            updater.DownloadProgress(
                stage="downloading_ota",
                downloaded=512 * 1024,
                total=1024 * 1024,
                speed_bps=256 * 1024,
            )
        )
        self.assertTrue(dashboard.update_progress_panel.visible)
        self.assertAlmostEqual(dashboard.update_progress.value, 0.5)
        self.assertEqual(dashboard.update_progress_percent.value, "50%")
        self.assertEqual(dashboard.update_progress_bytes.value, "512.0 KB / 1.00 MB")
        self.assertEqual(dashboard.update_progress_speed.value, "256 KB/s")
        self.assertFalse(dashboard.update_cancel_button.disabled)

        dashboard._apply_update_progress(
            updater.DownloadProgress(stage="validating", downloaded=1024 * 1024, total=1024 * 1024)
        )
        self.assertEqual(dashboard.update_progress_percent.value, "100%")
        self.assertEqual(dashboard.update_progress_speed.value, "")
        self.assertTrue(dashboard.update_cancel_button.disabled)

    async def test_cancel_available_update_sets_event_and_restores_dialog(self):
        import threading

        dashboard = object.__new__(AssistantDashboard)
        dashboard.running = False
        dashboard.tool_running = False
        dashboard._update_downloading = False
        dashboard._update_cancel_event = None
        dashboard.available_update = updater.ReleaseInfo(
            version="1.9.3",
            tag_name="v1.9.3",
            name="v1.9.3",
            notes="",
            page_url="https://github.com/momoying/MoYomi/releases/tag/v1.9.3",
            ota_url="",
            full_url="https://github.com/momoying/MoYomi/releases/download/v1.9.3/full.zip",
        )
        dashboard.update_progress_panel = ft.Container(visible=False)
        dashboard.update_progress = ft.ProgressBar(visible=False)
        dashboard.update_progress_percent = ft.Text()
        dashboard.update_progress_bytes = ft.Text()
        dashboard.update_progress_speed = ft.Text()
        dashboard.update_dialog_message = ft.Text()
        dashboard.update_close_button = ft.TextButton(visible=True)
        dashboard.update_cancel_button = ft.TextButton(visible=False)
        dashboard.update_install_button = ft.FilledButton()
        dashboard._safe_update = Mock()

        def fake_download(_release, *, progress_callback=None, cancel_event=None):
            self.assertIsInstance(cancel_event, threading.Event)
            dashboard.cancel_available_update()
            self.assertTrue(cancel_event.is_set())
            raise updater.UpdateCancelledError("已取消下载更新")

        with (
            patch.object(updater, "is_git_checkout", return_value=False),
            patch.object(updater, "download_release", side_effect=fake_download),
        ):
            await dashboard.install_available_update()

        self.assertFalse(dashboard._update_downloading)
        self.assertTrue(dashboard.update_close_button.visible)
        self.assertFalse(dashboard.update_cancel_button.visible)
        self.assertFalse(dashboard.update_install_button.disabled)
        self.assertFalse(dashboard.update_progress_panel.visible)
        self.assertEqual(dashboard.update_dialog_message.value, "已取消本次更新")

    async def test_install_available_update_destroys_window_before_exit(self):
        from unittest.mock import AsyncMock

        dashboard = object.__new__(AssistantDashboard)
        dashboard.running = False
        dashboard.tool_running = False
        dashboard._update_downloading = False
        dashboard._update_cancel_event = None
        dashboard.available_update = updater.ReleaseInfo(
            version="1.9.3",
            tag_name="v1.9.3",
            name="v1.9.3",
            notes="",
            page_url="https://github.com/momoying/MoYomi/releases/tag/v1.9.3",
            ota_url="",
            full_url="https://github.com/momoying/MoYomi/releases/download/v1.9.3/full.zip",
        )
        dashboard.update_progress_panel = ft.Container(visible=False)
        dashboard.update_progress = ft.ProgressBar(visible=False)
        dashboard.update_progress_percent = ft.Text()
        dashboard.update_progress_bytes = ft.Text()
        dashboard.update_progress_speed = ft.Text()
        dashboard.update_dialog_message = ft.Text()
        dashboard.update_close_button = ft.TextButton(visible=True)
        dashboard.update_cancel_button = ft.TextButton(visible=False)
        dashboard.update_install_button = ft.FilledButton()
        dashboard._safe_update = Mock()
        dashboard.page = SimpleNamespace(
            window=SimpleNamespace(
                prevent_close=True,
                close=AsyncMock(),
                destroy=AsyncMock(),
            )
        )
        prepared = Mock()

        with (
            patch.object(updater, "is_git_checkout", return_value=False),
            patch.object(updater, "download_release", return_value=prepared),
            patch.object(updater, "launch_installer") as launch,
            patch("ui_app.pages.settings.os._exit") as exit_process,
        ):
            await dashboard.install_available_update()

        launch.assert_called_once_with(prepared, dashboard.available_update)
        self.assertFalse(dashboard.page.window.prevent_close)
        dashboard.page.window.close.assert_not_awaited()
        dashboard.page.window.destroy.assert_awaited_once()
        exit_process.assert_called_once_with(0)

    async def test_git_checkout_skips_silent_startup_check_but_allows_manual_preview(self):
        dashboard = object.__new__(AssistantDashboard)
        dashboard.page = SimpleNamespace(show_dialog=Mock())
        dashboard.running = False
        dashboard.tool_running = False
        dashboard.available_update = None
        dashboard.update_check_button = ft.Button()
        dashboard.update_status = ft.Text()
        dashboard.update_notice = ft.TextButton(visible=False)
        dashboard.update_dialog_title = ft.Text()
        dashboard.update_dialog_notes = ft.Text()
        dashboard.update_dialog_message = ft.Text()
        dashboard.update_progress = ft.ProgressBar(visible=False)
        dashboard.update_install_button = ft.FilledButton()
        dashboard.update_dialog = ft.AlertDialog()
        dashboard._safe_update = Mock()
        release = updater.ReleaseInfo(
            version="1.9.3",
            tag_name="v1.9.3",
            name="v1.9.3",
            notes="",
            page_url="https://github.com/momoying/MoYomi/releases/tag/v1.9.3",
            ota_url="",
            full_url="",
        )

        with (
            patch.object(updater, "is_git_checkout", return_value=True),
            patch.object(updater, "check_for_update", return_value=release) as check,
        ):
            await dashboard._check_for_updates(silent=True)
            check.assert_not_called()
            self.assertFalse(dashboard.update_notice.visible)

            await dashboard._check_for_updates(silent=False)
            check.assert_called_once()
            self.assertTrue(dashboard.update_notice.visible)
            dashboard.page.show_dialog.assert_called_once_with(dashboard.update_dialog)

    async def test_git_checkout_blocks_install_to_protect_local_source(self):
        dashboard = object.__new__(AssistantDashboard)
        dashboard.running = False
        dashboard.tool_running = False
        dashboard._update_downloading = False
        dashboard.available_update = updater.ReleaseInfo(
            version="1.9.3",
            tag_name="v1.9.3",
            name="v1.9.3",
            notes="",
            page_url="https://github.com/momoying/MoYomi/releases/tag/v1.9.3",
            ota_url="",
            full_url="https://github.com/momoying/MoYomi/releases/download/v1.9.3/full.zip",
        )
        dashboard.update_dialog_message = ft.Text()
        dashboard._safe_update = Mock()

        with (
            patch.object(updater, "is_git_checkout", return_value=True),
            patch.object(updater, "download_release") as download,
        ):
            await dashboard.install_available_update()

        download.assert_not_called()
        self.assertIn("Git 开发目录", dashboard.update_dialog_message.value)

    async def test_silent_startup_check_preserves_update_error_message(self):
        dashboard = object.__new__(AssistantDashboard)
        dashboard.page = SimpleNamespace(show_dialog=Mock())
        dashboard.running = False
        dashboard.tool_running = False
        dashboard.available_update = None
        dashboard.update_check_button = ft.Button()
        dashboard.update_status = ft.Text()
        dashboard.update_notice = ft.TextButton(visible=False)
        dashboard.update_dialog_title = ft.Text()
        dashboard.update_dialog_notes = ft.Text()
        dashboard.update_dialog_message = ft.Text()
        dashboard.update_progress = ft.ProgressBar(visible=False)
        dashboard.update_install_button = ft.FilledButton()
        dashboard.update_dialog = ft.AlertDialog()
        dashboard._safe_update = Mock()
        release = updater.ReleaseInfo(
            version="1.9.4",
            tag_name="v1.9.4",
            name="v1.9.4",
            notes="",
            page_url="https://github.com/momoying/MoYomi/releases/tag/v1.9.4",
            ota_url="",
            full_url="",
        )

        with (
            patch.object(updater, "APP_VERSION_LABEL", "1.9.3"),
            patch.object(
                updater,
                "consume_update_result",
                return_value={"status": "error", "message": "依赖更新失败：WinError 5"},
            ),
        ):
            dashboard.load_update_result()

        self.assertIn("当前版本 1.9.3", dashboard.update_status.value)
        self.assertIn("WinError 5", dashboard.update_status.value)

        with (
            patch.object(updater, "is_git_checkout", return_value=False),
            patch.object(updater, "check_for_update", return_value=release),
        ):
            await dashboard._check_for_updates(silent=True)

        # 顶栏提示新版本，但设置页保留上次失败红字原因。
        self.assertTrue(dashboard.update_notice.visible)
        self.assertIn("WinError 5", dashboard.update_status.value)

        # 用户手动点击检查更新后才刷新状态栏文本。
        with (
            patch.object(updater, "is_git_checkout", return_value=False),
            patch.object(updater, "check_for_update", return_value=release),
        ):
            await dashboard._check_for_updates(silent=False)

        self.assertEqual(dashboard.update_status.value, "发现新版本 1.9.4")


if __name__ == "__main__":
    unittest.main()
