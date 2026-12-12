"""OCR engines + image preprocessing for poor-quality scans.

Two engines are supported behind one interface:
* RapidOCR (PP-OCR models on ONNX Runtime) - pure pip install, works on Windows/Linux, no system binary.
* Tesseract (via pytesseract) - used when the binary is present (installed in the Docker image).
"""
from __future__ import annotations

import logging
import shutil
import threading
from dataclasses import dataclass

import cv2
import numpy as np

from ..config import get_settings

log = logging.getLogger(__name__)


@dataclass
class OcrResult:
    text: str
    confidence: float | None  # mean confidence 0..1, None if engine produced nothing
    engine: str
    warnings: list[str]


# ---------------------------------------------------------------- preprocessing
def preprocess(img: np.ndarray) -> tuple[np.ndarray, list[str]]:
    """Grayscale, upscale small images, denoise, boost contrast and deskew."""
    warnings: list[str] = []
    if img.ndim == 3:
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    else:
        gray = img
    h, w = gray.shape[:2]
    if max(h, w) < 1400:  # low resolution scan / phone thumbnail -> upscale
        scale = 1400 / max(h, w)
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        warnings.append(f"low_resolution_upscaled_x{scale:.1f}")
    elif max(h, w) > 5000:  # huge scans slow OCR down without improving accuracy
        scale = 5000 / max(h, w)
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)

    # light denoise (salt & pepper / jpeg artefacts)
    gray = cv2.medianBlur(gray, 3)

    # low contrast -> CLAHE
    p5, p95 = np.percentile(gray, (5, 95)) if gray.size else (0, 255)
    dark = np.percentile(gray, 1) if gray.size else 0
    if (p95 - p5) < 90 and (p95 - dark) < 140:  # washed-out scan: ink is not much darker than paper
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        gray = clahe.apply(gray)
        warnings.append("low_contrast_enhanced")

    angle = estimate_skew(gray)
    if abs(angle) > 0.3:
        gray = rotate(gray, angle)
        warnings.append(f"deskewed_{angle:.1f}deg")
    return gray, warnings


def estimate_skew(gray: np.ndarray) -> float:
    """Estimate text skew angle (degrees) from the min-area rectangle of dark pixels."""
    try:
        small = gray
        if max(gray.shape) > 1600:
            f = 1600 / max(gray.shape)
            small = cv2.resize(gray, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
        thr = cv2.threshold(small, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
        # join characters into text lines so the rectangle follows line direction
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (25, 3))
        dil = cv2.dilate(thr, kernel, iterations=1)
        contours, _ = cv2.findContours(dil, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        angles, weights = [], []
        for c in contours:
            x, y, w, h = cv2.boundingRect(c)
            if w < 60 or w < 3 * h:
                continue
            (_, _), (rw, rh), ang = cv2.minAreaRect(c)
            if rw < rh:
                ang = ang - 90
            if ang < -45:
                ang += 90
            if ang > 45:
                ang -= 90
            angles.append(ang)
            weights.append(w)
        if not angles:
            return 0.0
        a = float(np.average(angles, weights=weights))
        return a if abs(a) <= 15 else 0.0
    except Exception:  # pragma: no cover - defensive
        return 0.0


def rotate(gray: np.ndarray, angle: float) -> np.ndarray:
    h, w = gray.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    return cv2.warpAffine(gray, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


# ---------------------------------------------------------------- engines
class _RapidEngine:
    name = "rapidocr"

    def __init__(self):
        from rapidocr import RapidOCR

        import os

        st = get_settings()
        threads = st.ocr_threads_per_engine or max(1, (os.cpu_count() or 4) // max(1, st.ocr_workers))
        self._engine = RapidOCR(params={
            "Global.log_level": "warning",
            "Global.use_cls": st.ocr_angle_cls,
            "EngineConfig.onnxruntime.intra_op_num_threads": threads,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        })
        self._lock = threading.Lock()

    def run(self, gray: np.ndarray) -> tuple[str, float | None]:
        img = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR) if gray.ndim == 2 else gray
        # ONNX Runtime releases the GIL; the engine object itself is not documented as
        # re-entrant so calls are serialised per engine instance (pool below).
        with self._lock:
            out = self._engine(img)
        boxes = getattr(out, "boxes", None)
        txts = getattr(out, "txts", None)
        scores = getattr(out, "scores", None)
        if boxes is None or txts is None or len(txts) == 0:
            return "", None
        return layout_lines(boxes, txts), float(np.mean(scores)) if scores is not None else None


class _TesseractEngine:
    name = "tesseract"

    def __init__(self):
        import pytesseract  # noqa: F401

        if not shutil.which("tesseract"):
            raise RuntimeError("tesseract binary not found")

    def run(self, gray: np.ndarray) -> tuple[str, float | None]:
        import pytesseract

        data = pytesseract.image_to_data(gray, config="--psm 6", output_type=pytesseract.Output.DICT)
        confs = [float(c) for c, t in zip(data["conf"], data["text"]) if t.strip() and float(c) >= 0]
        text = pytesseract.image_to_string(gray, config="--psm 6")
        return text, (float(np.mean(confs)) / 100.0 if confs else None)


def layout_lines(boxes, txts) -> str:
    """Rebuild reading-order lines from OCR boxes; big horizontal gaps become column breaks."""
    items = []
    for box, txt in zip(boxes, txts):
        pts = np.asarray(box, dtype=float)
        x0, y0 = pts[:, 0].min(), pts[:, 1].min()
        x1, y1 = pts[:, 0].max(), pts[:, 1].max()
        items.append((y0, y1, x0, x1, str(txt)))
    if not items:
        return ""
    heights = [b[1] - b[0] for b in items]
    med_h = float(np.median(heights)) or 10.0
    items.sort(key=lambda b: ((b[0] + b[1]) / 2, b[2]))
    lines: list[list[tuple]] = []
    for it in items:
        yc = (it[0] + it[1]) / 2
        if lines:
            last = lines[-1]
            lyc = np.mean([(b[0] + b[1]) / 2 for b in last])
            if abs(yc - lyc) < med_h * 0.55:
                last.append(it)
                continue
        lines.append([it])
    out = []
    for ln in lines:
        ln.sort(key=lambda b: b[2])
        parts = [ln[0][4]]
        for prev, cur in zip(ln, ln[1:]):
            gap = cur[2] - prev[3]
            parts.append("    " if gap > med_h * 1.5 else " ")
            parts.append(cur[4])
        out.append("".join(parts))
    return "\n".join(out)


class OcrService:
    """Lazily-created pool of OCR engines shared by the worker threads of a process."""

    _instance: "OcrService | None" = None
    _init_lock = threading.Lock()

    def __init__(self):
        self.settings = get_settings()
        self._engines: list = []
        self._free: list = []
        self._cv = threading.Condition()
        self.engine_name = self._choose_engine()

    @classmethod
    def get(cls) -> "OcrService":
        with cls._init_lock:
            if cls._instance is None:
                cls._instance = OcrService()
            return cls._instance

    def _choose_engine(self) -> str:
        pref = self.settings.ocr_engine
        if pref == "none":
            return "none"
        if pref in ("auto", "rapidocr"):
            try:
                import rapidocr  # noqa: F401

                return "rapidocr"
            except Exception:
                if pref == "rapidocr":
                    raise
        try:
            _TesseractEngine()
            return "tesseract"
        except Exception:
            log.warning("No OCR engine available - scanned documents will fail OCR")
            return "none"

    def _new_engine(self):
        return _RapidEngine() if self.engine_name == "rapidocr" else _TesseractEngine()

    def _acquire(self):
        with self._cv:
            while True:
                if self._free:
                    return self._free.pop()
                if len(self._engines) < max(1, self.settings.ocr_workers):
                    eng = self._new_engine()
                    self._engines.append(eng)
                    return eng
                self._cv.wait()

    def _release(self, eng):
        with self._cv:
            self._free.append(eng)
            self._cv.notify()

    def ocr_array(self, img: np.ndarray) -> OcrResult:
        if self.engine_name == "none":
            return OcrResult("", None, "none", ["ocr_engine_unavailable"])
        gray, warnings = preprocess(img)
        eng = self._acquire()
        try:
            text, conf = eng.run(gray)
        finally:
            self._release(eng)
        if conf is not None and conf < 0.75:
            warnings.append("low_ocr_confidence")
        if not text.strip():
            warnings.append("no_text_detected")
        return OcrResult(text=text, confidence=conf, engine=self.engine_name, warnings=warnings)

    def ocr_bytes(self, data: bytes) -> OcrResult:
        arr = np.frombuffer(data, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError("Image could not be decoded (corrupted?)")
        return self.ocr_array(img)
