"""Text extraction for PDF (digital + scanned), images (JPG/PNG/multi-frame TIFF)."""
from __future__ import annotations

import io
import logging
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator

import numpy as np

from ..config import get_settings
from .ocr import OcrService, layout_lines

log = logging.getLogger(__name__)

ProgressFn = Callable[[int, int, str], None]  # (done, total, stage)


class CorruptedFileError(ValueError):
    """The file could not be read (truncated, damaged, password-protected, ...)."""


@dataclass
class PageText:
    page_number: int
    text: str
    method: str  # digital | ocr | spreadsheet | failed
    confidence: float | None = None
    warnings: list[str] = field(default_factory=list)
    sheet_name: str | None = None


# ------------------------------------------------------------------ PDF
def _words_to_text(words) -> str:
    """PyMuPDF words -> reading-order lines with column gaps preserved."""
    if not words:
        return ""
    boxes = [[(w[0], w[1]), (w[2], w[1]), (w[2], w[3]), (w[0], w[3])] for w in words]
    return layout_lines(boxes, [w[4] for w in words])


def parse_pdf(path: Path, progress: ProgressFn | None = None) -> Iterator[PageText]:
    """Yield pages in order. Digital text first; pages without a text layer are OCR'd in parallel."""
    import fitz  # PyMuPDF

    s = get_settings()
    try:
        doc = fitz.open(path)
    except Exception as exc:
        raise CorruptedFileError(f"PDF cannot be opened ({type(exc).__name__})") from exc
    try:
        if doc.needs_pass and not doc.authenticate(""):
            raise CorruptedFileError("PDF is password protected")
        total = doc.page_count
        if total == 0:
            raise CorruptedFileError("PDF has no pages")
        if total > s.max_pdf_pages:
            raise CorruptedFileError(f"PDF has {total} pages; limit is {s.max_pdf_pages}")

        repaired = bool(getattr(doc, "is_repaired", False))
        ocr = OcrService.get()
        pool = ThreadPoolExecutor(max_workers=max(1, s.ocr_workers), thread_name_prefix="ocr")
        # Bounded window keeps memory flat on 1000+ page scans: at most N rendered pages in flight.
        window: deque[tuple[int, Future | PageText]] = deque()
        max_in_flight = max(2, s.ocr_workers * 2)
        done = 0

        def _ocr_job(i: int, png: bytes) -> PageText:
            try:
                r = ocr.ocr_bytes(png)
                return PageText(i + 1, r.text, "ocr", r.confidence, r.warnings)
            except Exception as exc:  # isolate page failures
                log.exception("OCR failed on page %s", i + 1)
                return PageText(i + 1, "", "failed", None, [f"ocr_error: {exc}"])

        def _drain(force: bool) -> Iterator[PageText]:
            nonlocal done
            while window and (
                force
                or len(window) >= max_in_flight
                or not isinstance(window[0][1], Future)
                or window[0][1].done()
            ):
                _, item = window.popleft()
                page = item.result() if isinstance(item, Future) else item
                if repaired:
                    page.warnings.append("pdf_repaired_partial_content")
                done += 1
                if progress:
                    progress(done, total, "ocr" if page.method == "ocr" else "text")
                yield page

        try:
            for i in range(total):
                try:
                    page = doc.load_page(i)
                    words = page.get_text("words")
                    text = _words_to_text(words)
                except Exception as exc:
                    window.append((i, PageText(i + 1, "", "failed", None, [f"page_error: {exc}"])))
                    yield from _drain(False)
                    continue
                if len(text.strip()) >= s.min_chars_digital_page:
                    window.append((i, PageText(i + 1, text, "digital", 1.0)))
                else:
                    try:
                        pix = page.get_pixmap(dpi=s.ocr_dpi, colorspace=fitz.csGRAY)
                        png = pix.tobytes("png")
                    except Exception as exc:
                        window.append((i, PageText(i + 1, text, "failed", None, [f"render_error: {exc}"])))
                        yield from _drain(False)
                        continue
                    window.append((i, pool.submit(_ocr_job, i, png)))
                yield from _drain(False)
            yield from _drain(True)
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
    finally:
        doc.close()


def pdf_page_count(path: Path) -> int:
    import fitz

    try:
        with fitz.open(path) as d:
            return d.page_count
    except Exception as exc:
        raise CorruptedFileError(f"PDF cannot be opened ({type(exc).__name__})") from exc


# ------------------------------------------------------------------ images
def parse_image(path: Path, progress: ProgressFn | None = None) -> Iterator[PageText]:
    from PIL import Image, ImageSequence, UnidentifiedImageError

    s = get_settings()
    Image.MAX_IMAGE_PIXELS = s.max_image_pixels  # decompression-bomb guard
    try:
        with Image.open(path) as probe:
            probe.verify()  # detects truncated / damaged files
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise CorruptedFileError(f"Image cannot be decoded ({type(exc).__name__})") from exc

    ocr = OcrService.get()
    try:
        img = Image.open(path)
        frames = [f.copy() for f in ImageSequence.Iterator(img)]  # multi-page TIFF
        img.close()
    except Exception as exc:
        raise CorruptedFileError(f"Image cannot be decoded ({type(exc).__name__})") from exc

    total = len(frames)
    for idx, frame in enumerate(frames):
        try:
            rgb = frame.convert("RGB")
            arr = np.asarray(rgb)[:, :, ::-1].copy()  # RGB -> BGR for OpenCV
            r = ocr.ocr_array(arr)
            yield PageText(idx + 1, r.text, "ocr", r.confidence, r.warnings)
        except Exception as exc:
            log.exception("OCR failed on frame %s", idx + 1)
            yield PageText(idx + 1, "", "failed", None, [f"ocr_error: {exc}"])
        if progress:
            progress(idx + 1, total, "ocr")


def image_to_png_bytes(img) -> bytes:  # small helper used by tests / eval
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
