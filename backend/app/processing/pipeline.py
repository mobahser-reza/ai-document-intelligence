"""End-to-end processing of one document (runs inside a background worker)."""
from __future__ import annotations

import logging
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, select, update

from ..config import get_settings
from ..db import SessionLocal
from ..extraction.extractor import HybridExtractor, segment_pages
from ..models import (
    Document,
    DocumentPage,
    DocumentStatus,
    Invoice,
    Job,
    TextChunk,
    ValidationIssue,
)
from ..search.index import index_document
from ..services import log_event, refresh_document_status, save_extraction
from .parsers import CorruptedFileError, PageText, parse_image, parse_pdf
from .spreadsheet import parse_spreadsheet

log = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


class _Progress:
    """Throttled progress writer using its own short transactions."""

    def __init__(self, document_id: str, lo: int, hi: int):
        self.document_id, self.lo, self.hi = document_id, lo, hi
        self._last = 0.0

    def __call__(self, done: int, total: int, stage: str) -> None:
        now = time.monotonic()
        if now - self._last < 0.75 and done < total:
            return
        self._last = now
        pct = self.lo + int((self.hi - self.lo) * done / max(total, 1))
        set_progress(self.document_id, pct, f"{stage} {done}/{total}")


def set_progress(document_id: str, pct: int, stage: str) -> None:
    with SessionLocal() as db:
        db.execute(update(Document).where(Document.id == document_id).values(progress=pct, stage=stage))
        db.commit()


def _clear_previous(db, doc_id: str) -> None:
    db.execute(delete(TextChunk).where(TextChunk.document_id == doc_id))
    db.execute(delete(ValidationIssue).where(ValidationIssue.document_id == doc_id))
    db.execute(delete(Invoice).where(Invoice.document_id == doc_id))
    db.execute(delete(DocumentPage).where(DocumentPage.document_id == doc_id))
    db.commit()


def _persist_pages(doc_id: str, pages_iter, batch: int = 25, flags: set | None = None) -> tuple[int, int, int]:
    """Stream pages into the DB in batches (keeps memory flat for 1000+ page PDFs)."""
    buf: list[PageText] = []
    total = ocr = failed = 0

    def flush():
        if not buf:
            return
        with SessionLocal() as db:
            db.add_all([
                DocumentPage(document_id=doc_id, page_number=p.page_number, sheet_name=p.sheet_name,
                             method=p.method, text=p.text, ocr_confidence=p.confidence, warnings=p.warnings)
                for p in buf
            ])
            db.commit()
        buf.clear()

    for p in pages_iter:
        buf.append(p)
        total += 1
        ocr += p.method == "ocr"
        failed += p.method == "failed"
        if flags is not None:
            flags.update(w for w in p.warnings if w == "pdf_repaired_partial_content")
        if len(buf) >= batch:
            flush()
    flush()
    return total, ocr, failed


def process_document(document_id: str, job_id: str | None = None, extractor: HybridExtractor | None = None) -> str:
    """Process a document; returns the final status. Never raises (errors are recorded)."""
    t0 = time.perf_counter()
    with SessionLocal() as db:
        doc = db.get(Document, document_id)
        if doc is None:
            log.error("Document %s not found", document_id)
            return "missing"
        doc.status = DocumentStatus.PROCESSING
        doc.progress, doc.stage, doc.error = 1, "starting", None
        doc.started_at, doc.finished_at = _now(), None
        doc.attempts = (doc.attempts or 0) + 1
        job = db.get(Job, job_id) if job_id else None
        if job:
            job.status, job.started_at = "running", _now()
        log_event(db, doc.id, "started", f"Processing started (attempt {doc.attempts})")
        db.commit()
        path, ftype, filename = Path(doc.storage_path), doc.file_type, doc.filename

    with SessionLocal() as db:
        _clear_previous(db, document_id)
    extractor = extractor or HybridExtractor()
    try:
        # ---------------------------------------------------------------- 1. text
        sheet_result = None
        flags: set[str] = set()
        if ftype == "pdf":
            total, ocr_pages, failed_pages = _persist_pages(document_id, parse_pdf(path, _Progress(document_id, 2, 70)),
                                                           flags=flags)
        elif ftype == "image":
            total, ocr_pages, failed_pages = _persist_pages(document_id, parse_image(path, _Progress(document_id, 2, 70)))
        elif ftype in ("xlsx", "xls", "csv"):
            set_progress(document_id, 10, "parsing spreadsheet")
            sheet_result = parse_spreadsheet(path, ftype)
            total, ocr_pages, failed_pages = _persist_pages(document_id, iter(sheet_result.pages))
        else:
            raise CorruptedFileError(f"Unsupported file type {ftype}")

        if total and failed_pages == total:
            raise CorruptedFileError("No page could be read")

        # ---------------------------------------------------------------- 2. extraction
        set_progress(document_id, 72, "extracting fields")
        with SessionLocal() as db:
            doc = db.get(Document, document_id)
            doc.page_count, doc.ocr_pages = total, ocr_pages
            if flags:
                doc.meta = {**(doc.meta or {}), "damaged": True}
                log_event(db, doc.id, "warning", "File was damaged and repaired; content may be incomplete")
            pages = db.execute(
                select(DocumentPage.page_number, DocumentPage.text).where(DocumentPage.document_id == document_id)
                .order_by(DocumentPage.page_number)
            ).all()
            results = []
            if sheet_result is not None:
                results.extend(sheet_result.records)
                for pno in sheet_result.form_sheets:
                    txt = next((t for n, t in pages if n == pno), "")
                    r = extractor.extract(txt)
                    r.page_start = r.page_end = pno
                    r.source_ref = f"sheet {pno}"
                    results.append(r)
            else:
                page_list = [(n, t or "") for n, t in pages]
                if not any(t.strip() for _, t in page_list):
                    raise CorruptedFileError("No text could be extracted (blank or unreadable document)")
                segments = segment_pages(page_list)
                for seg in segments:
                    if not seg.text.strip():
                        continue
                    r = extractor.extract(seg.text)
                    r.page_start, r.page_end = seg.page_start, seg.page_end
                    results.append(r)
                if len(segments) > 1:
                    log_event(db, doc.id, "segmented", f"Document split into {len(segments)} invoices",
                              {"segments": [[s.page_start, s.page_end] for s in segments]})

            for idx, r in enumerate(results):
                save_extraction(db, doc, r, idx)
            db.commit()

            # ------------------------------------------------------------ 3. search index
            doc.progress, doc.stage = 90, "indexing"
            db.commit()
            async_embed = get_settings().async_embeddings
            n_chunks = index_document(db, doc, embed=not async_embed)
            doc.meta = {**(doc.meta or {}), "semantic_index": "pending" if async_embed else "done"}

            # ------------------------------------------------------------ 4. finish
            elapsed = int((time.perf_counter() - t0) * 1000)
            doc.status = DocumentStatus.COMPLETED
            refresh_document_status(doc)
            doc.progress, doc.stage, doc.processing_ms, doc.finished_at = 100, "done", elapsed, _now()
            review = sum(1 for i in doc.invoices if i.needs_review)
            log_event(db, doc.id, "completed",
                      f"Processed {total} page(s) ({ocr_pages} OCR), {len(doc.invoices)} invoice(s), "
                      f"{review} need review, in {elapsed} ms",
                      {"pages": total, "ocr_pages": ocr_pages, "failed_pages": failed_pages,
                       "invoices": len(doc.invoices), "needs_review": review, "chunks": n_chunks,
                       "duration_ms": elapsed, "methods": sorted({i.extraction_method for i in doc.invoices})})
            if job_id and (job := db.get(Job, job_id)):
                job.status, job.finished_at, job.duration_ms = "succeeded", _now(), elapsed
            db.commit()
            final = doc.status
        if async_embed and n_chunks:
            from ..tasks import enqueue_embedding

            enqueue_embedding(document_id)
        return final
    except Exception as exc:
        permanent = isinstance(exc, CorruptedFileError)
        msg = str(exc) if permanent else f"{type(exc).__name__}: {exc}"
        if not permanent:
            log.exception("Processing failed for %s (%s)", document_id, filename)
        with SessionLocal() as db:
            doc = db.get(Document, document_id)
            doc.status, doc.error, doc.stage = DocumentStatus.FAILED, msg[:2000], "failed"
            doc.finished_at = _now()
            doc.processing_ms = int((time.perf_counter() - t0) * 1000)
            log_event(db, doc.id, "failed", msg[:2000],
                      {"permanent": permanent, "trace": "" if permanent else traceback.format_exc()[-4000:]})
            if job_id and (job := db.get(Job, job_id)):
                job.status, job.error, job.finished_at = "failed", msg[:2000], _now()
                job.duration_ms = doc.processing_ms
            db.commit()
        return DocumentStatus.FAILED
