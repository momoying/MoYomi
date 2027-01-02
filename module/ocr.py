"""本地 RapidOCR（ONNX Runtime）初始化：轻量离线优先，按核心数限流兼顾老电脑性能。"""

from __future__ import annotations

from functools import lru_cache
import logging
import os
import threading
from pathlib import Path
from typing import Any, Optional

OCR_LOCK = threading.RLock()
DET_MODEL_FILENAME = "ch_PP-OCRv4_det_mobile.onnx"
REC_MODEL_FILENAME = "ch_PP-OCRv4_rec_mobile.onnx"
ONNX_MODEL_FILES = (DET_MODEL_FILENAME, REC_MODEL_FILENAME)


def _resolve_cpu_threads() -> int:
    """按逻辑核心数动态半核限流（1–4 线程），避免老电脑上与模拟器争抢 CPU。"""
    return min(4, max(1, (os.cpu_count() or 2) // 2))


def _resolve_local_model_paths(model_dir: Path) -> tuple[Optional[Path], Optional[Path]]:
    det_path = model_dir / DET_MODEL_FILENAME
    rec_path = model_dir / REC_MODEL_FILENAME
    return (
        det_path if det_path.is_file() else None,
        rec_path if rec_path.is_file() else None,
    )


class RapidOcrEngine:
    """封装 RapidOCR，提供与原有任务代码一致的 .ocr(img, cls=False, det=True) 接口。"""

    def __init__(self, engine: Any, *, threads: int) -> None:
        self._engine = engine
        self.threads = threads

    def ocr(self, img: Any, *, det: bool = True, cls: bool = False):
        result = self._engine(img, use_det=det, use_cls=cls, use_rec=True)
        txts = getattr(result, "txts", None) or ()
        scores = getattr(result, "scores", None) or ()
        if not txts:
            return [[]]
        if not det:
            return [[(str(text), float(score)) for text, score in zip(txts, scores)]]
        boxes = getattr(result, "boxes", None)
        if boxes is None:
            return [[]]
        box_list = boxes.tolist() if hasattr(boxes, "tolist") else list(boxes)
        lines = [
            [box, (str(text), float(score))]
            for box, text, score in zip(box_list, txts, scores)
        ]
        return [lines] if lines else [[]]


@lru_cache(maxsize=2)
def _create_ocr_cached(*, allow_download: bool = True) -> RapidOcrEngine:
    """同一进程内复用单个轻量 ONNX 引擎，工具模块重新加载也不会重复占用内存。"""
    from module.logging import TaskLogger
    from module.model_paths import OCR_MODEL_DIR

    det_path, rec_path = _resolve_local_model_paths(OCR_MODEL_DIR)
    missing = [
        name
        for name, path in ((DET_MODEL_FILENAME, det_path), (REC_MODEL_FILENAME, rec_path))
        if path is None
    ]
    if missing and not allow_download:
        raise FileNotFoundError(f"本地 OCR 模型缺失：{', '.join(missing)}")

    from rapidocr import EngineType, ModelType, OCRVersion, RapidOCR

    # 抑制 RapidOCR 的英文信息与空检测告警，避免混入 UI 任务日志。
    logging.getLogger("RapidOCR").setLevel(logging.ERROR)

    threads = _resolve_cpu_threads()
    params: dict[str, Any] = {
        "Global.use_cls": False,
        "Global.log_level": "error",
        "Det.engine_type": EngineType.ONNXRUNTIME,
        "Det.ocr_version": OCRVersion.PPOCRV4,
        "Det.model_type": ModelType.MOBILE,
        # 对齐原 PaddleOCR 默认值，避免小裁图被按 min 边放大失真。
        "Det.limit_type": "max",
        "Det.limit_side_len": 960,
        "Rec.engine_type": EngineType.ONNXRUNTIME,
        "Rec.ocr_version": OCRVersion.PPOCRV4,
        "Rec.model_type": ModelType.MOBILE,
        "EngineConfig.onnxruntime.intra_op_num_threads": threads,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
    }
    if det_path is not None:
        params["Det.model_path"] = str(det_path)
    if rec_path is not None:
        params["Rec.model_path"] = str(rec_path)

    logger = TaskLogger("OCR")
    raw_engine = RapidOCR(params=params)
    mode = "本地离线模型" if not missing else "在线缓存模型"
    logger.info("初始化", f"使用 RapidOCR (ONNX Runtime CPU, {threads} 线程, {mode})")
    return RapidOcrEngine(raw_engine, threads=threads)


def create_ocr(
    *,
    cpu_acceleration: bool = False,
    prefer_gpu: bool = True,
    allow_download: bool = True,
) -> RapidOcrEngine:
    """线程安全地复用本地 OCR 引擎；保留旧参数签名以兼容各任务调用方。"""
    del cpu_acceleration, prefer_gpu
    with OCR_LOCK:
        return _create_ocr_cached(allow_download=allow_download)


create_ocr.cache_clear = _create_ocr_cached.cache_clear


def preload_ocr_modules() -> bool:
    """仅预加载 OCR 依赖模块，不初始化底层推理会话。"""
    try:
        import onnxruntime  # noqa: F401
        from rapidocr import RapidOCR  # noqa: F401

        return True
    except Exception:
        return False


def warmup_ocr() -> bool:
    """静默预热本地 RapidOCR 引擎并提前加载 det/rec 会话；失败时吞掉异常，不影响界面启动。"""
    try:
        import numpy as np

        engine = create_ocr()
        blank = np.full((32, 64, 3), 255, np.uint8)
        with OCR_LOCK:
            engine.ocr(blank, cls=False, det=True)
            engine.ocr(blank, cls=False, det=False)
        return True
    except Exception:
        return False
