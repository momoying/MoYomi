"""账号切换：手机号标准化、按类型选图标、跳过无关账号与「添加新账号」触底判断。"""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import cv2
import numpy as np

from tasks.Account import switch
from tasks.Account.assets import SwitchAssets


def _entry(name: str, y: int = 350) -> switch.AccountEntry:
    rect = (379, y, 901, y + 100)
    return switch.AccountEntry(
        name=switch._normalize_account(name),
        raw_name=name,
        confidence=0.98,
        click_rect=rect,
        flag_rect=(402, y + 20, 442, y + 66),
    )


class AccountSwitchPhoneTests(unittest.TestCase):
    def test_normalize_account_supports_phones_and_emails(self):
        cases = {
            "13711113080": "137****3080",
            "137****3080": "137****3080",
            "137***3080": "137****3080",
            "137*****3080": "137****3080",
            "137＊＊＊＊3080常用": "137****3080",
            "ff159357_02@163.com常用": "ff159357_02@163.com",
            "user＠163。c0m": "user@163.com",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(switch._normalize_account(raw), expected)

    def test_flag_template_matches_target_type(self):
        self.assertEqual(switch._flag_template_for("13711113080"), "phone_flag")
        self.assertEqual(switch._flag_template_for("137****3080"), "phone_flag")
        self.assertEqual(switch._flag_template_for("ff159357_02@163.com"), "count_flag")

    def test_find_account_skips_unrelated_phones_and_empty_email_pages(self):
        allowlist = {"137****3080": "13711113080"}
        pages = [
            ([], []),  # 例如纯邮箱页，未匹配到手机图标
            ([_entry("139****9999")], [(402, 300, 442, 346)]),  # 名单外手机号
            ([_entry("137****3080")], [(402, 420, 442, 466)]),  # 目标手机号
        ]
        frames = [np.zeros((720, 1280, 3), dtype=np.uint8) for _ in pages]
        with (
            patch.object(switch, "_load_account_allowlist", return_value=allowlist),
            patch.object(switch, "_login_button_visible", return_value=False),
            patch.object(switch, "_is_at_list_bottom", return_value=False),
            patch.object(switch, "_take_frame", side_effect=frames),
            patch.object(switch, "recognize_account_entries", side_effect=pages) as recognize,
            patch.object(switch.DEVICE, "swipe") as swipe,
            patch.object(switch.time, "sleep"),
        ):
            result = switch.find_account_in_list("13711113080")

        self.assertEqual(result.reason, "target_account")
        self.assertEqual(result.entry.name, "137****3080")
        self.assertEqual(swipe.call_count, 2)
        for call in recognize.call_args_list:
            self.assertEqual(call.kwargs["flag_template"], "phone_flag")

    def test_find_account_tolerates_incomplete_ocr_and_stops_at_add_account_bottom(self):
        allowlist = {"137****3080": "13711113080"}
        frame1 = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame2 = np.zeros((720, 1280, 3), dtype=np.uint8)
        # 第 1 页有 2 个图标但仅识别出 1 个无关账号，不中断继续滑
        # 第 2 页出现「添加新账号」且仍未命中，立即返回 target_not_found 且不再滑动
        pages = [
            ([_entry("138****0000")], [(402, 300, 442, 346), (402, 420, 442, 466)]),
            ([_entry("139****9999")], [(402, 300, 442, 346)]),
        ]
        with (
            patch.object(switch, "_load_account_allowlist", return_value=allowlist),
            patch.object(switch, "_login_button_visible", return_value=False),
            patch.object(switch, "_is_at_list_bottom", side_effect=[False, True]),
            patch.object(switch, "_take_frame", side_effect=[frame1, frame2]),
            patch.object(switch, "recognize_account_entries", side_effect=pages),
            patch.object(switch.DEVICE, "swipe") as swipe,
            patch.object(switch.time, "sleep"),
        ):
            result = switch.find_account_in_list("13711113080")

        self.assertEqual(result.reason, "target_not_found")
        self.assertIsNone(result.entry)
        self.assertEqual(swipe.call_count, 1)

    def test_find_account_checks_current_page_even_when_at_bottom(self):
        allowlist = {"137****3080": "13711113080"}
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        entry = _entry("137****3080")
        with (
            patch.object(switch, "_load_account_allowlist", return_value=allowlist),
            patch.object(switch, "_login_button_visible", return_value=False),
            patch.object(switch, "_is_at_list_bottom", return_value=True),
            patch.object(switch, "_take_frame", return_value=frame),
            patch.object(switch, "recognize_account_entries", return_value=([entry], [entry.flag_rect])),
            patch.object(switch.DEVICE, "swipe") as swipe,
        ):
            result = switch.find_account_in_list("13711113080")

        self.assertEqual(result.reason, "target_account")
        swipe.assert_not_called()

    def test_select_account_recognizes_phone_already_selected_on_login_page(self):
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        entry = _entry("137****3080")
        with (
            patch.object(switch, "_take_frame", return_value=frame),
            patch.object(switch, "recognize_account_entries", return_value=([entry], [entry.flag_rect])) as recognize,
            patch.object(switch, "open_account_list") as open_list,
        ):
            selected = switch.select_account("13711113080")

        self.assertEqual(selected, "13711113080")
        recognize.assert_called_once_with(frame, flag_template="phone_flag")
        open_list.assert_not_called()

    def test_cropped_templates_exist_with_expected_dimensions(self):
        phone_path = Path(SwitchAssets.TEMPLATES["phone_flag"])
        add_path = Path(SwitchAssets.TEMPLATES["add_account"])
        self.assertTrue(phone_path.is_file())
        self.assertTrue(add_path.is_file())
        self.assertEqual(cv2.imread(str(phone_path)).shape[:2], (46, 40))
        self.assertEqual(cv2.imread(str(add_path)).shape[:2], (31, 158))

    def test_ocr_text_band_uses_fast_rec_only_when_confident(self):
        frame = np.full((720, 1280, 3), 255, dtype=np.uint8)
        frame[415:435, 470:620] = 20  # 模拟白底黑字区域
        engine = Mock()
        engine.ocr.return_value = [[("137****3080", 0.99)]]
        with patch.object(switch, "_get_ocr_engine", return_value=engine):
            text, confidence = switch._ocr_text_band(frame, (402, 412, 442, 458))

        self.assertEqual(text, "137****3080")
        self.assertAlmostEqual(confidence, 0.99)
        engine.ocr.assert_called_once()
        self.assertEqual(engine.ocr.call_args.kwargs, {"det": False, "cls": False})

    def test_ocr_text_band_falls_back_to_det_when_fast_rec_low_confidence(self):
        frame = np.full((720, 1280, 3), 255, dtype=np.uint8)
        frame[415:435, 470:620] = 20
        engine = Mock()
        det_line = [[[10, 5], [150, 5], [150, 25], [10, 25]], ("ff159357_02@163.com", 0.96)]
        engine.ocr.side_effect = [
            [[("乱码", 0.72)]],
            [[det_line]],
        ]
        with patch.object(switch, "_get_ocr_engine", return_value=engine):
            text, confidence = switch._ocr_text_band(frame, (402, 412, 442, 458))

        self.assertEqual(text, "ff159357_02@163.com")
        self.assertAlmostEqual(confidence, 0.96)
        self.assertEqual(engine.ocr.call_count, 2)
        self.assertEqual(engine.ocr.call_args_list[0].kwargs, {"det": False, "cls": False})
        self.assertEqual(engine.ocr.call_args_list[1].kwargs, {"cls": False})

    def test_ocr_text_band_skips_blank_crop(self):
        frame = np.full((720, 1280, 3), 255, dtype=np.uint8)
        engine = Mock()
        with patch.object(switch, "_get_ocr_engine", return_value=engine):
            text, confidence = switch._ocr_text_band(frame, (402, 412, 442, 458))

        self.assertEqual((text, confidence), ("", 0.0))
        engine.ocr.assert_not_called()


if __name__ == "__main__":
    unittest.main()
