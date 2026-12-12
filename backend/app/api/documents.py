"""Document endpoints: upload, list, status, results, text, history, file, reprocess, delete."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, selectinload

from ..config import get_settings
from ..db import get_db
from ..models import Document, DocumentPage, DocumentStatus, Invoice, Job, ProcessingEvent, ValidationIssue
from ..processing.detect import UnsupportedFileError
from ..schemas import (
    DocumentDetail,
    DocumentOut,
    DocumentStatusOut,
    EventOut,
    InvoiceOut,
    JobOut,
    Page,
    PageOut,
    ReprocessResult,
    UploadRejected,
    UploadResponse,
)
from ..security import require_api_key
from ..services import log_event
from ..storage import UploadTooLarge, store_upload
from ..tasks import enqueue

router = APIRouter(prefix="/api", tags=["documents"], dependencies=[Depends(require_api_key)])


def _get_doc(db: Session, doc_id: str) -> Document:
    doc = db.get(Document, doc_id)
    if not doc:
        raise HTTPException(404, "Document not found")
    return doc


def doc_out(db: Session, doc: Document, counts: dict | None = None) -> DocumentOut:
    out = DocumentOut.model_validate(doc)
    out.semantic_index = (doc.meta or {}).get("semantic_index")
    if counts is None:
        counts = _counts(db, [doc.id]).get(doc.id, {})
    out.invoice_count = counts.get("invoices", 0)
    out.needs_review_count = counts.get("review", 0)
    out.issue_count = counts.get("issues", 0)
    return out


def _counts(db: Session, ids: list[str]) -> dict[str, dict]:
    if not ids:
        return {}
    res: dict[str, dict] = {i: {} for i in ids}
    for did, n, r in db.execute(
        select(Invoice.document_id, func.count(Invoice.id), func.sum(case((Invoice.needs_review.is_(True), 1), else_=0)))
        .where(Invoice.document_id.in_(ids)).group_by(Invoice.document_id)
    ).all():
        res[did]["invoices"] = n
        res[did]["review"] = int(r or 0)
    for did, n in db.execute(
        select(ValidationIssue.document_id, func.count(ValidationIssue.id))
        .where(ValidationIssue.document_id.in_(ids)).group_by(ValidationIssue.document_id)
    ).all():
        res[did]["issues"] = n
    return res


@router.post("/documents", response_model=UploadResponse, status_code=202,
             summary="Upload one or more documents (PDF, JPG, PNG, TIFF, XLSX, XLS, CSV)")
async def upload_documents(files: list[UploadFile] = File(...), db: Session = Depends(get_db)):
    s = get_settings()
    if len(files) > s.max_files_per_request:
        raise HTTPException(413, f"At most {s.max_files_per_request} files per request")
    accepted, rejected = [], []
    for f in files:
        try:
            stored = await store_upload(f)
        except (UnsupportedFileError, UploadTooLarge) as exc:
            rejected.append(UploadRejected(filename=f.filename or "?", reason=str(exc)))
            continue
        finally:
            await f.close()
        dup = db.scalar(select(Document.id).where(Document.sha256 == stored.sha256).limit(1))
        doc = Document(filename=stored.filename, file_type=stored.file_type, mime_type=stored.mime,
                       size_bytes=stored.size, sha256=stored.sha256, storage_path=str(stored.path),
                       duplicate_of=dup)
        db.add(doc)
        db.flush()
        log_event(db, doc.id, "uploaded", f"Uploaded {stored.filename} ({stored.size} bytes)",
                  {"sha256": stored.sha256, "duplicate_of": dup})
        if dup:
            log_event(db, doc.id, "warning", "Identical file was uploaded before", {"duplicate_of": dup})
        db.commit()
        enqueue(db, doc, "process")
        db.refresh(doc)
        accepted.append(doc_out(db, doc, {}))
    return UploadResponse(accepted=accepted, rejected=rejected)


@router.get("/documents", response_model=Page, summary="List documents with filters")
def list_documents(
    status: str | None = Query(None, description="queued|processing|completed|needs_review|failed"),
    file_type: str | None = None,
    q: str | None = Query(None, description="filename contains"),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
    db: Session = Depends(get_db),
):
    stmt = select(Document)
    if status:
        stmt = stmt.where(Document.status == status)
    if file_type:
        stmt = stmt.where(Document.file_type == file_type)
    if q:
        stmt = stmt.where(Document.filename.ilike(f"%{q}%"))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    docs = db.scalars(stmt.order_by(Document.created_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    counts = _counts(db, [d.id for d in docs])
    return Page(total=total or 0, page=page, page_size=page_size,
                items=[doc_out(db, d, counts.get(d.id, {})) for d in docs])


@router.get("/documents/{doc_id}", response_model=DocumentDetail)
def get_document(doc_id: str, db: Session = Depends(get_db)):
    doc = db.scalar(select(Document).where(Document.id == doc_id)
                    .options(selectinload(Document.invoices).selectinload(Invoice.issues)))
    if not doc:
        raise HTTPException(404, "Document not found")
    base = doc_out(db, doc)
    return DocumentDetail(**base.model_dump(), invoices=[InvoiceOut.model_validate(i) for i in doc.invoices])


@router.get("/documents/{doc_id}/status", response_model=DocumentStatusOut)
def document_status(doc_id: str, db: Session = Depends(get_db)):
    d = _get_doc(db, doc_id)
    return DocumentStatusOut(id=d.id, status=d.status, progress=d.progress, stage=d.stage, error=d.error,
                             attempts=d.attempts, page_count=d.page_count)


@router.get("/documents/{doc_id}/results", response_model=list[InvoiceOut],
            summary="Extracted structured invoices with validation issues")
def document_results(doc_id: str, db: Session = Depends(get_db)):
    _get_doc(db, doc_id)
    return db.scalars(select(Invoice).where(Invoice.document_id == doc_id)
                      .options(selectinload(Invoice.issues)).order_by(Invoice.segment_index)).all()


@router.get("/documents/{doc_id}/pages", response_model=Page, summary="Extracted text per page/sheet")
def document_pages(doc_id: str, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=200),
                   db: Session = Depends(get_db)):
    _get_doc(db, doc_id)
    base = select(DocumentPage).where(DocumentPage.document_id == doc_id)
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    rows = db.scalars(base.order_by(DocumentPage.page_number).offset((page - 1) * page_size).limit(page_size)).all()
    return Page(total=total or 0, page=page, page_size=page_size, items=[PageOut.model_validate(r) for r in rows])


@router.get("/documents/{doc_id}/history", response_model=list[EventOut])
def document_history(doc_id: str, db: Session = Depends(get_db)):
    _get_doc(db, doc_id)
    return db.scalars(select(ProcessingEvent).where(ProcessingEvent.document_id == doc_id)
                      .order_by(ProcessingEvent.created_at, ProcessingEvent.id)).all()


@router.get("/documents/{doc_id}/jobs", response_model=list[JobOut])
def document_jobs(doc_id: str, db: Session = Depends(get_db)):
    _get_doc(db, doc_id)
    return db.scalars(select(Job).where(Job.document_id == doc_id).order_by(Job.created_at)).all()


@router.get("/documents/{doc_id}/file", summary="Download the original file")
def document_file(doc_id: str, db: Session = Depends(get_db)):
    d = _get_doc(db, doc_id)
    p = Path(d.storage_path).resolve()
    if not p.is_relative_to(get_settings().storage_dir.resolve()) or not p.exists():
        raise HTTPException(404, "File not available")
    return FileResponse(p, media_type=d.mime_type, filename=d.filename,
                        content_disposition_type="inline" if d.file_type in ("pdf", "image") else "attachment")


@router.post("/documents/{doc_id}/reprocess", response_model=DocumentOut, status_code=202,
             summary="Re-run processing (e.g. a failed job)")
def reprocess_document(doc_id: str, db: Session = Depends(get_db)):
    d = _get_doc(db, doc_id)
    if d.status in (DocumentStatus.QUEUED, DocumentStatus.PROCESSING):
        raise HTTPException(409, "Document is already queued or processing")
    enqueue(db, d, "reprocess")
    db.refresh(d)
    return doc_out(db, d)


@router.post("/jobs/reprocess-failed", response_model=ReprocessResult, status_code=202,
             summary="Requeue every failed document")
def reprocess_failed(limit: int = Query(100, ge=1, le=1000), db: Session = Depends(get_db)):
    docs = db.scalars(select(Document).where(Document.status == DocumentStatus.FAILED).limit(limit)).all()
    ids = []
    for d in docs:
        enqueue(db, d, "reprocess")
        ids.append(d.id)
    return ReprocessResult(requeued=ids)


@router.get("/jobs", response_model=Page, summary="List background jobs")
def list_jobs(status: str | None = None, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200),
              db: Session = Depends(get_db)):
    stmt = select(Job)
    if status:
        stmt = stmt.where(Job.status == status)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(Job.created_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return Page(total=total or 0, page=page, page_size=page_size, items=[JobOut.model_validate(r) for r in rows])


@router.delete("/documents/{doc_id}", status_code=204)
def delete_document(doc_id: str, db: Session = Depends(get_db)):
    d = _get_doc(db, doc_id)
    if d.status == DocumentStatus.PROCESSING:
        raise HTTPException(409, "Document is processing")
    path = Path(d.storage_path)
    db.delete(d)
    db.commit()
    if not db.scalar(select(func.count()).select_from(Document).where(Document.storage_path == str(path))):
        path.unlink(missing_ok=True)
