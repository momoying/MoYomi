"""RapidOCR（ONNX Runtime）初始化、兼容输出适配、离线模型与并发复用测试。"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from module.ocr import (
    DET_MODEL_FILENAME,
    REC_MODEL_FILENAME,
    RapidOcrEngine,
    _resolve_cpu_threads,
    create_ocr,
    preload_ocr_modules,
    warmup_ocr,
)


def _fake_rapidocr_module(factory):
    return SimpleNamespace(
        RapidOCR=factory,
        EngineType=SimpleNamespace(ONNXRUNTIME="onnxruntime"),
        ModelType=SimpleNamespace(MOBILE="mobile"),
        OCRVersion=SimpleNamespace(PPOCRV4="PP-OCRv4"),
    )


class OcrBackendTests(TestCase):
    def setUp(self):
        create_ocr.cache_clear()
        self.addCleanup(create_ocr.cache_clear)
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.models = Path(folder)
        for filename in (DET_MODEL_FILENAME, REC_MODEL_FILENAME):
            (self.models / filename).write_bytes(b"fake-onnx")
        self.raw_engine = Mock()
        self.factory = Mock(return_value=self.raw_engine)
        self.logger = Mock()
        self.enterContext(patch("module.model_paths.OCR_MODEL_DIR", self.models))
        self.enterContext(patch("module.logging.TaskLogger", return_value=self.logger))
        self.enterContext(
            patch.dict(
                sys.modules,
                {
                    "rapidocr": _fake_rapidocr_module(self.factory),
                    "onnxruntime": SimpleNamespace(),
                },
            )
        )

    def test_uses_local_onnx_models_and_paddle_aligned_det_params(self):
        with patch("module.ocr.os.cpu_count", return_value=8):
            engine = create_ocr()
        self.assertIsInstance(engine, RapidOcrEngine)
        self.assertEqual(engine.threads, 4)
        self.factory.assert_called_once()
        params = self.factory.call_args.kwargs["params"]
        self.assertFalse(params["Global.use_cls"])
        self.assertEqual(params["Global.log_level"], "error")
        self.assertEqual(params["Det.limit_type"], "max")
        self.assertEqual(params["Det.limit_side_len"], 960)
        self.assertEqual(params["Det.model_path"], str(self.models / DET_MODEL_FILENAME))
        self.assertEqual(params["Rec.model_path"], str(self.models / REC_MODEL_FILENAME))
        self.assertEqual(params["EngineConfig.onnxruntime.intra_op_num_threads"], 4)
        self.assertEqual(params["EngineConfig.onnxruntime.inter_op_num_threads"], 1)

    def test_cpu_threads_scale_down_for_low_core_old_pcs(self):
        for cores, expected in ((None, 1), (1, 1), (2, 1), (4, 2), (6, 3), (8, 4), (16, 4)):
            with self.subTest(cores=cores), patch("module.ocr.os.cpu_count", return_value=cores):
                self.assertEqual(_resolve_cpu_threads(), expected)

    def test_missing_local_model_raises_when_download_disabled_and_falls_back_when_allowed(self):
        (self.models / REC_MODEL_FILENAME).unlink()
        with self.assertRaisesRegex(FileNotFoundError, "模型缺失"):
            create_ocr(allow_download=False)
        self.factory.assert_not_called()

        engine = create_ocr(allow_download=True)
        self.assertIsInstance(engine, RapidOcrEngine)
        params = self.factory.call_args.kwargs["params"]
        self.assertEqual(params["Det.model_path"], str(self.models / DET_MODEL_FILENAME))
        self.assertNotIn("Rec.model_path", params)

    def test_adapter_normalizes_det_true_det_false_and_empty_outputs(self):
        engine = create_ocr()
        image = np.zeros((32, 64, 3), dtype=np.uint8)

        # det=False（仅识别单行，RapidOCR 返回对象无 boxes 属性）
        self.raw_engine.return_value = SimpleNamespace(txts=("36",), scores=(0.9969,))
        self.assertEqual(engine.ocr(image, det=False, cls=False), [[("36", 0.9969)]])
        self.assertEqual(
            self.raw_engine.call_args.kwargs,
            {"use_det": False, "use_cls": False, "use_rec": True},
        )

        # det=True（检测 + 识别）
        boxes = np.array([[[1.0, 2.0], [30.0, 2.0], [30.0, 20.0], [1.0, 20.0]]])
        self.raw_engine.return_value = SimpleNamespace(
            boxes=boxes, txts=("137****3080",), scores=(0.9975,)
        )
        self.assertEqual(
            engine.ocr(image, cls=False),
            [[[[[1.0, 2.0], [30.0, 2.0], [30.0, 20.0], [1.0, 20.0]], ("137****3080", 0.9975)]]],
        )

        # 空识别结果
        self.raw_engine.return_value = SimpleNamespace(boxes=None, txts=None, scores=None)
        self.assertEqual(engine.ocr(image, cls=False), [[]])
        self.assertEqual(engine.ocr(image, det=False, cls=False), [[]])

    def test_legacy_option_flags_share_one_cached_engine_instance(self):
        first = create_ocr()
        self.assertIs(create_ocr(prefer_gpu=False), first)
        self.assertIs(create_ocr(cpu_acceleration=True), first)
        self.assertIs(create_ocr(cpu_acceleration=True, prefer_gpu=False), first)
        self.factory.assert_called_once()

    def test_engine_survives_tool_module_reload(self):
        from ui_app.pages.tools import ToolsPageMixin

        ui = ToolsPageMixin()
        first = ui._load_tool_module("super_oni")
        engine = first.local_ocr()
        second = ui._load_tool_module("super_oni")
        self.assertIsNot(first, second)
        self.assertIs(second.local_ocr(), engine)
        self.factory.assert_called_once()

    def test_two_tool_threads_share_one_initialization(self):
        from ui_app.pages.tools import ToolsPageMixin

        first = ToolsPageMixin()._load_tool_module("super_oni")
        second = ToolsPageMixin()._load_tool_module("super_oni")
        entered, release, second_started = threading.Event(), threading.Event(), threading.Event()

        def initialize(**_kwargs):
            entered.set()
            if not release.wait(3):
                raise TimeoutError("test initialization release missing")
            return self.raw_engine

        def second_call():
            second_started.set()
            return second.local_ocr()

        self.factory.side_effect = initialize
        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(first.local_ocr)
            try:
                self.assertTrue(entered.wait(2))
                b = pool.submit(second_call)
                self.assertTrue(second_started.wait(2))
                self.assertEqual(self.factory.call_count, 1)
            finally:
                release.set()
            self.assertIs(a.result(timeout=3), b.result(timeout=3))
        self.factory.assert_called_once()

    def test_initialization_exception_is_not_cached(self):
        self.factory.side_effect = [RuntimeError("temporary initialization failure"), self.raw_engine]
        with self.assertRaisesRegex(RuntimeError, "temporary initialization failure"):
            create_ocr()
        engine = create_ocr()
        self.assertIs(create_ocr(), engine)
        self.assertEqual(self.factory.call_count, 2)

    def test_preload_ocr_modules_imports_without_creating_engine(self):
        self.assertTrue(preload_ocr_modules())
        self.factory.assert_not_called()

    def test_warmup_ocr_runs_det_and_rec_and_swallows_errors(self):
        self.raw_engine.return_value = SimpleNamespace(boxes=None, txts=None, scores=None)
        self.factory.side_effect = [RuntimeError("init error"), self.raw_engine]
        self.assertFalse(warmup_ocr())
        self.assertTrue(warmup_ocr())
        self.assertEqual(self.factory.call_count, 2)
        self.assertEqual(self.raw_engine.call_count, 2)
        self.assertEqual(
            [call.kwargs for call in self.raw_engine.call_args_list],
            [
                {"use_det": True, "use_cls": False, "use_rec": True},
                {"use_det": False, "use_cls": False, "use_rec": True},
            ],
        )
