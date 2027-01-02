from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from module.merchant_plan import rank_shelves
from tasks.Merchant.assets import MerchantAssets
from tasks.Merchant import merchant
from tasks.Merchant.merchant import (
    MerchantResult,
    _classify_blue_ticket_price,
    _detect_shelf,
    MerchantScan,
)


class MerchantPlanTests(unittest.TestCase):
    a, b, c, d = [(name, "IOS", "same") for name in "ABCD"]

    @staticmethod
    def record(ticket=None, shards=(), refresh="available"):
        return {
            "merchant_result": "no_blue_ticket" if ticket is None else f"blue_ticket_{ticket}",
            "special_shards": [{"count": c, "price": p} for c, p in shards],
            "refresh_state": refresh,
        }

    def test_cheapest_total_within_each_count_and_whole_shelf_protection(self):
        records = {
            self.a: self.record(50, [(1, 60), (2, 110)]),
            self.b: self.record(90, [(1, 40), (2, 90), (2, 100)]),
            self.c: self.record(60, [(3, 120)]),
            self.d: self.record(80, [(2, 110), (3, 125)]),
        }
        plan = rank_shelves(records)
        self.assertEqual(plan.best, {0: (50, self.a), 1: (40, self.b), 2: (90, self.b), 3: (120, self.c)})
        self.assertEqual(plan.refreshable, (self.d,))

    def test_ties_minimize_unspent_shelves_then_prefer_used_shelves(self):
        records = {
            self.a: self.record(50), self.b: self.record(None, [(1, 40)]),
            self.c: self.record(50, [(1, 40)]),
        }
        self.assertEqual(rank_shelves(records).refreshable, (self.a, self.b))
        records[self.a]["refresh_state"] = records[self.b]["refresh_state"] = "used"
        self.assertEqual(rank_shelves(records).refreshable, (self.c,))
        self.assertEqual(rank_shelves(records).best, {0: (50, self.a), 1: (40, self.b)})

    def test_unknown_or_unverified_shelves_are_not_refresh_candidates(self):
        records = {
            self.a: self.record(90, [(None, 60)]),
            self.b: self.record(None, [(3, None)]),
            self.c: {"merchant_result": "unknown_price", "refresh_state": "available"},
            self.d: {"merchant_result": "blue_ticket_50"},
        }
        self.assertEqual(rank_shelves(records).refreshable, ())
        self.assertTrue(rank_shelves(records).complete)
        records[self.d] = {}
        self.assertFalse(rank_shelves(records).complete)


class MerchantRefreshTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(merchant, "print"))
        self.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        for x, y, asset in [(1197, 526, MerchantAssets.I_REFRESH), (92, 8, MerchantAssets.I_COURTYARD_BACK)]:
            sample = cv2.imread(asset.path)
            h, w = sample.shape[:2]
            self.frame[y:y+h, x:x+w] = sample
        self.frame[594:615, 1196:1268] = 172

    def test_moving_arrow_and_disabled_button_and_overlay(self):
        self.frame[540:580, 1200:1254] = self.frame[540:580, 1200:1254, :][::-1].copy()
        self.assertEqual(merchant._match_refresh_state(self.frame)[:2],
                         (merchant.RefreshState.AVAILABLE, (1197, 526, 1256, 591)))
        self.frame[526:591, 1197:1256] = self.frame[526:591, 1197:1256] * 0.6
        self.assertEqual(merchant._match_refresh_state(self.frame)[0], merchant.RefreshState.ERROR)
        self.frame[594:615, 1196:1268] = 102
        self.assertEqual(merchant._match_refresh_state(self.frame)[0], merchant.RefreshState.USED)
        self.assertEqual(merchant._match_refresh_state(self.frame // 2)[0], merchant.RefreshState.ERROR)
        self.frame[582:591, 1197:1256] = 0
        self.assertEqual(merchant._match_refresh_state(self.frame)[0], merchant.RefreshState.ERROR)

    def test_slow_refresh_waits_for_two_used_frames_after_confirmation(self):
        used = self.frame.copy()
        used[526:616] = used[526:616] * 0.6
        frames = [self.frame] * 10 + [used, self.frame, used, used]
        with patch.object(merchant, "_take_frame", side_effect=frames) as take, patch.object(
            merchant, "_wait_for_template", return_value=(None, (1, 1, 4, 4), 1),
        ), patch.object(merchant, "_click_rect") as click:
            self.assertEqual(merchant._refresh_merchant_shop(), merchant.RefreshState.REFRESHED)
        self.assertEqual(take.call_count, len(frames))
        self.assertEqual(click.call_count, 2)


class MerchantPriceTests(unittest.TestCase):
    def test_price_60_is_recognized_and_reported(self):
        template = cv2.imread(MerchantAssets.I_PRICE_60.path)
        self.assertIsNotNone(template)
        frame = np.zeros((200, 200, 3), dtype=np.uint8)
        height, width = template.shape[:2]
        frame[115 : 115 + height, 25 : 25 + width] = template

        with patch.object(merchant, "_get_ocr_engine", return_value=Mock(ocr=Mock(return_value=None))), patch.object(merchant, "print"):
            price, _ = _classify_blue_ticket_price(frame, (0, 0, 87, 88))

        self.assertEqual(price, "60")
        self.assertEqual(MerchantResult.BLUE_TICKET_60.value, "blue_ticket_60")

    def test_ocr_price_takes_precedence_over_templates(self):
        engine = Mock(ocr=Mock(return_value=[[['box', ('50', 0.91)]]]))
        frame = np.zeros((200, 200, 3), dtype=np.uint8)

        with patch.object(merchant, "_get_ocr_engine", return_value=engine), patch.object(
            merchant, "_load_cv_template", side_effect=AssertionError("template should not run"),
        ), patch.object(merchant, "print"):
            price, scores = _classify_blue_ticket_price(frame, (0, 0, 87, 88))

        self.assertEqual(price, "50")
        self.assertEqual(scores, {})
        self.assertEqual(engine.ocr.call_args.kwargs, {"cls": False})

    def test_template_fallback_accepts_highest_score_without_winner_margin(self):
        frame = np.zeros((200, 200, 3), dtype=np.uint8)
        score_values = [0.95, 0.949, 0.80, 0.79, 0.78]
        matches = [np.array([[score]], dtype=np.float32) for score in score_values]
        with patch.object(merchant, "_get_ocr_engine", return_value=Mock(ocr=Mock(return_value=None))), patch.object(
            merchant, "_load_cv_template", return_value=np.zeros((10, 50, 3), dtype=np.uint8),
        ), patch.object(merchant.cv2, "matchTemplate", side_effect=matches), patch.object(
            merchant, "print",
        ):
            price, _ = _classify_blue_ticket_price(frame, (0, 0, 87, 88))

        self.assertEqual(price, "50")

    def test_template_fallback_rejects_all_scores_below_threshold(self):
        frame = np.zeros((200, 200, 3), dtype=np.uint8)
        matches = [np.array([[0.93]], dtype=np.float32) for _ in range(5)]
        with patch.object(merchant, "_get_ocr_engine", return_value=Mock(ocr=Mock(return_value=None))), patch.object(
            merchant, "_load_cv_template", return_value=np.zeros((10, 50, 3), dtype=np.uint8),
        ), patch.object(merchant.cv2, "matchTemplate", side_effect=matches), patch.object(
            merchant, "print",
        ):
            price, _ = _classify_blue_ticket_price(frame, (0, 0, 87, 88))

        self.assertIsNone(price)

    def test_same_shelf_uses_one_readable_price_when_another_ticket_is_unknown(self):
        frame = np.zeros((300, 300, 3), dtype=np.uint8)
        tickets = [((0, 0, 87, 88), 0.91), ((100, 0, 187, 88), 0.90)]
        with patch.object(merchant, "_take_frame", return_value=frame), patch.object(
            merchant, "_find_blue_ticket_rects", return_value=tickets,
        ), patch.object(merchant, "_classify_blue_ticket_price", side_effect=[("60", {}), (None, {})]), patch.object(
            merchant, "print",
        ):
            scan = _detect_shelf(timeout=1.0)

        self.assertEqual(scan.ticket, MerchantResult.BLUE_TICKET_60)
        self.assertTrue(scan.incomplete_ticket)
        with (
            patch.object(merchant.utils, "connect_to_mumu"),
            patch.object(merchant, "_ensure_store_menu_expanded", return_value=True),
            patch.object(merchant, "_wait_and_click", return_value=True),
            patch.object(merchant, "_open_merchant_page", return_value=merchant.RefreshState.AVAILABLE),
            patch.object(merchant, "_detect_shelf", return_value=scan),
            patch.object(merchant, "_refresh_merchant_shop") as refresh,
            patch.object(merchant, "_return_to_courtyard", return_value=True),
        ):
            result = merchant.check_merchant_shelf(should_refresh=lambda _: True)
        self.assertEqual(result.refresh_state, "uncertain")
        refresh.assert_not_called()

    def test_conflicting_prices_on_same_shelf_return_unknown(self):
        frame = np.zeros((300, 300, 3), dtype=np.uint8)
        tickets = [((0, 0, 87, 88), 0.91), ((100, 0, 187, 88), 0.90)]
        with patch.object(merchant, "_take_frame", return_value=frame), patch.object(
            merchant, "_find_blue_ticket_rects", return_value=tickets,
        ), patch.object(merchant, "_classify_blue_ticket_price", side_effect=[("60", {}), ("70", {})]), patch.object(
            merchant, "print",
        ):
            scan = _detect_shelf(timeout=1.0)

        self.assertEqual(scan, MerchantScan(MerchantResult.UNKNOWN_PRICE))

    def test_merchant_price_failure_completes_without_refreshing_shop(self):
        with patch.object(merchant.utils, "connect_to_mumu"), patch.object(
            merchant, "_ensure_store_menu_expanded", return_value=True,
        ), patch.object(merchant, "_wait_and_click", return_value=True), patch.object(
            merchant, "_open_merchant_page", return_value=merchant.RefreshState.AVAILABLE,
        ), patch.object(merchant, "_detect_shelf", return_value=MerchantScan(MerchantResult.UNKNOWN_PRICE)), patch.object(
            merchant, "_refresh_merchant_shop",
        ) as refresh, patch.object(merchant, "_return_to_courtyard", return_value=True), patch.object(
            merchant, "print",
        ):
            result = merchant.check_merchant()

        self.assertIs(result, MerchantResult.UNKNOWN_PRICE)
        refresh.assert_not_called()

    def test_50_blue_ticket_is_detected(self):
        frame = np.zeros((300, 300, 3), dtype=np.uint8)
        tickets = [((0, 0, 87, 88), 0.91)]
        with patch.object(merchant, "_take_frame", return_value=frame), patch.object(
            merchant, "_find_blue_ticket_rects", return_value=tickets,
        ), patch.object(merchant, "_classify_blue_ticket_price", return_value=("50", {})), patch.object(
            merchant, "print",
        ):
            scan = _detect_shelf(timeout=1.0)

        self.assertEqual(scan, MerchantScan(MerchantResult.BLUE_TICKET_50))


class SpecialShardTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.engine = Mock()
        self.engine.ocr.return_value = None
        self.enterContext(patch.object(merchant, "_get_ocr_engine", return_value=self.engine))
        self.enterContext(patch.object(merchant, "print"))

    def place(self, asset, x, y):
        sample = merchant._load_cv_template(asset.path)
        h, w = sample.shape[:2]
        self.frame[y:y+h, x:x+w] = sample

    def shard(self, x, y, count, special=True):
        self.place(MerchantAssets.I_SHARD_FACE, x, y)
        if special:
            self.place(MerchantAssets.I_SHARD_SPECIAL, x+73, y-4)
        if count:
            self.place(MerchantAssets.SHARD_COUNT_TEMPLATES[count], x+62, y+49)

    def test_normal_shard_ignores_neighbors_special_badge(self):
        self.shard(206, 375, 2, special=False)
        self.place(MerchantAssets.I_SHARD_SPECIAL, 504, 371)
        self.assertEqual(merchant._detect_special_shards(self.frame), ())
        self.engine.ocr.assert_not_called()

    def test_ticket_and_special_shard_on_same_frame_exclude_normal_offer(self):
        self.shard(431, 402, 1, special=False)
        self.shard(656, 402, 1)
        self.place(MerchantAssets.I_SHARD_PRICE_40, 708, 522)
        self.place(MerchantAssets.I_BLUE_TICKET, 875, 126)
        with patch.object(merchant, "_take_frame", return_value=self.frame) as capture, patch.object(
            merchant, "_classify_blue_ticket_price", return_value=("90", {}),
        ):
            result = merchant._detect_shelf()
        capture.assert_called_once()
        self.assertEqual(result, MerchantScan(MerchantResult.BLUE_TICKET_90, ({"count": 1, "price": 40},)))

    def test_two_offers_follow_their_own_prices_and_quantity(self):
        self.shard(431, 114, 1)
        self.shard(206, 375, 2)
        self.engine.ocr.side_effect = [[[("40", .98)]], [[("120", .99)]]]
        self.assertEqual(merchant._detect_special_shards(self.frame),
                         ({"count": 1, "price": 40}, {"count": 2, "price": 120}))

    def test_three_requires_confident_digit_not_just_missing_templates(self):
        self.shard(206, 375, None)
        for digit, score, expected in [("3", .99, 3), ("3", .52, None), ("4", .99, None), ("", .99, None)]:
            with self.subTest(digit=digit, score=score):
                # 依次模拟数量与价格的快速识别和完整识别，验证都不接受低置信度或非法数字。
                responses = iter([
                    [[(digit, score)]],
                    *([[[[None, (digit, score)]]]] if expected is None else []),
                    [[("120", .4)]],
                    [[[None, ("120", .4)]]],
                ])
                self.engine.ocr.side_effect = lambda *_args, **_kwargs: next(responses)
                self.assertEqual(merchant._detect_special_shards(self.frame), ({"count": expected, "price": None},))

    def test_shard_number_falls_back_to_det_true_when_fast_ocr_fails(self):
        self.shard(656, 403, 1)
        self.engine.ocr.side_effect = [
            [[("3", 0.65)]],
            [[[[[0, 0], [10, 0], [10, 10], [0, 10]], ("36", 0.99)]]],
        ]
        self.assertEqual(merchant._detect_special_shards(self.frame), ({"count": 1, "price": 36},))
        self.assertEqual(self.engine.ocr.call_count, 2)
        self.assertFalse(self.engine.ocr.call_args_list[0].kwargs["det"])
        self.assertTrue(self.engine.ocr.call_args_list[1].kwargs["det"])

    def test_ticket_waits_for_following_frame_when_special_shard_price_is_unknown(self):
        self.shard(656, 403, 1)
        self.place(MerchantAssets.I_BLUE_TICKET, 875, 400)
        with (
            patch.object(merchant, "_take_frame", side_effect=[self.frame, self.frame]) as capture,
            patch.object(merchant, "_classify_blue_ticket_price", return_value=("90", {})) as classify,
            patch.object(
                merchant,
                "_detect_special_shards",
                side_effect=[({"count": 1, "price": None},), ({"count": 1, "price": 36},)],
            ),
        ):
            result = merchant._detect_shelf(timeout=1.0)
        self.assertEqual(capture.call_count, 2)
        classify.assert_called_once()
        self.assertEqual(result, MerchantScan(MerchantResult.BLUE_TICKET_90, ({"count": 1, "price": 36},)))

    def test_only_empty_shelf_refreshes_and_refreshed_shelf_is_checked(self):
        empty = MerchantScan(MerchantResult.NO_BLUE_TICKET)
        offer = MerchantScan(MerchantResult.NO_BLUE_TICKET, ({"count": None, "price": None},))
        for initial in (empty, offer):
            with (
                self.subTest(initial=initial),
                patch.object(merchant.utils, "connect_to_mumu"),
                patch.object(merchant, "_ensure_store_menu_expanded", return_value=True),
                patch.object(merchant, "_wait_and_click", return_value=True),
                patch.object(merchant, "_open_merchant_page", return_value=merchant.RefreshState.AVAILABLE),
                patch.object(merchant, "_detect_shelf", side_effect=[initial, offer]),
                patch.object(merchant, "_refresh_merchant_shop", return_value=merchant.RefreshState.REFRESHED) as refresh,
                patch.object(merchant, "_return_to_courtyard", return_value=True),
            ):
                result = merchant.check_merchant_shelf()
                self.assertEqual(result.special_shards, offer.special_shards)
                self.assertEqual(result.refresh_state, "used" if initial == empty else "available")
                self.assertEqual(refresh.call_count, int(initial == empty))


if __name__ == "__main__":
    unittest.main()
