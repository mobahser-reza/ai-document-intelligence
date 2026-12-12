"""Search, cross-verification and dashboard stats endpoints."""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..extraction.llm import ClaudeExtractor
from ..models import Document, Invoice, Job, Reconciliation, ValidationIssue
from ..reconcile import reconcile
from ..schemas import ReconcileRequest, SearchResponse
from ..search.index import SearchFilters, search
from ..security import require_api_key

router = APIRouter(prefix="/api", tags=["search"], dependencies=[Depends(require_api_key)])


@router.get("/search", response_model=SearchResponse,
            summary="Keyword, semantic or hybrid search over processed documents")
def search_documents(
    q: str = Query("", max_length=500),
    mode: str = Query("hybrid", pattern="^(keyword|semantic|hybrid)$"),
    supplier: str | None = None, customer: str | None = None, invoice_number: str | None = None,
    date_from: str | None = None, date_to: str | None = None,
    min_total: float | None = None, max_total: float | None = None,
    currency: str | None = None, file_type: str | None = None, status: str | None = None,
    needs_review: bool | None = None,
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    t0 = time.perf_counter()
    f = SearchFilters(supplier=supplier, customer=customer, invoice_number=invoice_number, date_from=date_from,
                      date_to=date_to, min_total=min_total, max_total=max_total, currency=currency,
                      file_type=file_type, status=status, needs_review=needs_review)
    hits = search(db, q, mode, f, limit)
    return SearchResponse(query=q, mode=mode, count=len(hits), took_ms=int((time.perf_counter() - t0) * 1000),
                          results=hits)


@router.post("/reconciliations", summary="Cross-verify two documents (PDF-PDF, PDF-Excel, ...)")
def create_reconciliation(body: ReconcileRequest, db: Session = Depends(get_db)):
    left = db.get(Document, body.left_document_id)
    right = db.get(Document, body.right_document_id)
    if not left or not right:
        raise HTTPException(404, "Document not found")
    if body.left_document_id == body.right_document_id:
        raise HTTPException(422, "Choose two different documents")
    for d in (left, right):
        if d.status not in ("completed", "needs_review"):
            raise HTTPException(409, f"Document '{d.filename}' is not processed yet (status={d.status})")
    summary, results = reconcile(list(left.invoices), list(right.invoices))
    summary["left_filename"], summary["right_filename"] = left.filename, right.filename
    rec = Reconciliation(left_document_id=left.id, right_document_id=right.id, summary=summary, results=results)
    db.add(rec)
    db.commit()
    return {"id": rec.id, "created_at": rec.created_at, "summary": summary, "results": results}


@router.get("/reconciliations/{rec_id}")
def get_reconciliation(rec_id: str, db: Session = Depends(get_db)):
    rec = db.get(Reconciliation, rec_id)
    if not rec:
        raise HTTPException(404, "Reconciliation not found")
    return {"id": rec.id, "created_at": rec.created_at, "summary": rec.summary, "results": rec.results}


@router.get("/reconciliations")
def list_reconciliations(limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db)):
    rows = db.scalars(select(Reconciliation).order_by(Reconciliation.created_at.desc()).limit(limit)).all()
    return [{"id": r.id, "created_at": r.created_at, "summary": r.summary} for r in rows]


@router.get("/stats", summary="Dashboard metrics")
def stats(db: Session = Depends(get_db)):
    settings = get_settings()
    by_status = dict(db.execute(select(Document.status, func.count()).group_by(Document.status)).all())
    by_type = dict(db.execute(select(Document.file_type, func.count()).group_by(Document.file_type)).all())
    issues = dict(db.execute(select(ValidationIssue.code, func.count()).group_by(ValidationIssue.code)).all())
    n_docs = sum(by_status.values())
    finished = by_status.get("completed", 0) + by_status.get("needs_review", 0)
    failed = by_status.get("failed", 0)
    avg_ms = db.scalar(select(func.avg(Document.processing_ms)).where(Document.processing_ms.is_not(None)))
    pages = db.scalar(select(func.sum(Document.page_count))) or 0
    return {
        "documents": n_docs,
        "by_status": by_status,
        "by_file_type": by_type,
        "invoices": db.scalar(select(func.count()).select_from(Invoice)) or 0,
        "needs_review": db.scalar(select(func.count()).select_from(Invoice).where(Invoice.needs_review.is_(True))) or 0,
        "issues_by_code": issues,
        "pages_processed": int(pages),
        "avg_processing_ms": int(avg_ms) if avg_ms else None,
        "success_rate": round(finished / (finished + failed), 4) if finished + failed else None,
        "failure_rate": round(failed / (finished + failed), 4) if finished + failed else None,
        "jobs_running": db.scalar(select(func.count()).select_from(Job).where(Job.status == "running")) or 0,
        "llm_enabled": ClaudeExtractor.enabled(),
        "embedding_model": settings.embedding_model if settings.embedding_provider != "hashing" else "hashing",
    }
