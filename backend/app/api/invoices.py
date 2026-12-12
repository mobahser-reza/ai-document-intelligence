"""Invoice endpoints: list/filter, detail, manual corrections, approval, CSV export."""
from __future__ import annotations

import csv
import io

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from ..db import get_db
from ..models import Document, Invoice, ValidationIssue
from ..schemas import ApproveRequest, CorrectionRequest, InvoiceDetail, InvoiceOut, IssueOut, Page
from ..security import require_api_key
from ..services import CorrectionError, apply_corrections, log_event, refresh_document_status, revalidate

router = APIRouter(prefix="/api/invoices", tags=["invoices"], dependencies=[Depends(require_api_key)])


def _filtered(supplier, customer, invoice_number, currency, date_from, date_to, min_total, max_total,
              needs_review, q, issue_code):
    stmt = select(Invoice)
    if supplier:
        stmt = stmt.where(Invoice.supplier_name.ilike(f"%{supplier}%"))
    if customer:
        stmt = stmt.where(Invoice.customer_name.ilike(f"%{customer}%"))
    if invoice_number:
        stmt = stmt.where(Invoice.invoice_number.ilike(f"%{invoice_number}%"))
    if currency:
        stmt = stmt.where(Invoice.currency == currency.upper())
    if date_from:
        stmt = stmt.where(Invoice.invoice_date >= date_from)
    if date_to:
        stmt = stmt.where(Invoice.invoice_date <= date_to)
    if min_total is not None:
        stmt = stmt.where(Invoice.total >= min_total)
    if max_total is not None:
        stmt = stmt.where(Invoice.total <= max_total)
    if needs_review is not None:
        stmt = stmt.where(Invoice.needs_review == needs_review)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(Invoice.invoice_number.ilike(like), Invoice.supplier_name.ilike(like),
                              Invoice.customer_name.ilike(like)))
    if issue_code:
        stmt = stmt.where(Invoice.id.in_(select(ValidationIssue.invoice_id).where(ValidationIssue.code == issue_code)))
    return stmt


@router.get("", response_model=Page, summary="List invoices (keyword filters)")
def list_invoices(
    supplier: str | None = None, customer: str | None = None, invoice_number: str | None = None,
    currency: str | None = None, date_from: str | None = None, date_to: str | None = None,
    min_total: float | None = None, max_total: float | None = None, needs_review: bool | None = None,
    q: str | None = None, issue_code: str | None = None,
    page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=200),
    db: Session = Depends(get_db),
):
    stmt = _filtered(supplier, customer, invoice_number, currency, date_from, date_to, min_total, max_total,
                     needs_review, q, issue_code)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.options(selectinload(Invoice.issues)).order_by(Invoice.created_at.desc())
                      .offset((page - 1) * page_size).limit(page_size)).all()
    return Page(total=total or 0, page=page, page_size=page_size, items=[InvoiceOut.model_validate(r) for r in rows])


@router.get("/export.csv", summary="Export filtered invoices as CSV")
def export_invoices(
    supplier: str | None = None, currency: str | None = None, date_from: str | None = None,
    date_to: str | None = None, needs_review: bool | None = None, db: Session = Depends(get_db),
):
    stmt = _filtered(supplier, None, None, currency, date_from, date_to, None, None, needs_review, None, None)
    buf = io.StringIO()
    w = csv.writer(buf)
    cols = ["id", "document_id", "invoice_number", "invoice_date", "supplier_name", "customer_name",
            "subtotal", "tax", "total", "currency", "needs_review", "review_status", "extraction_method"]
    w.writerow(cols)
    for inv in db.scalars(stmt.order_by(Invoice.invoice_date)).all():
        row = []
        for c in cols:
            v = getattr(inv, c)
            # neutralise spreadsheet formula injection in exported text cells
            if isinstance(v, str) and v[:1] in ("=", "+", "-", "@"):
                v = "'" + v
            row.append(v)
        w.writerow(row)
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=invoices.csv"})


@router.get("/{invoice_id}", response_model=InvoiceDetail)
def get_invoice(invoice_id: str, db: Session = Depends(get_db)):
    inv = db.scalar(select(Invoice).where(Invoice.id == invoice_id)
                    .options(selectinload(Invoice.issues), selectinload(Invoice.corrections)))
    if not inv:
        raise HTTPException(404, "Invoice not found")
    out = InvoiceDetail.model_validate(inv)
    out.filename = db.scalar(select(Document.filename).where(Document.id == inv.document_id))
    return out


@router.patch("/{invoice_id}", response_model=InvoiceDetail, summary="Manually correct extracted values")
def correct_invoice(invoice_id: str, body: CorrectionRequest, db: Session = Depends(get_db)):
    inv = db.get(Invoice, invoice_id)
    if not inv:
        raise HTTPException(404, "Invoice not found")
    try:
        apply_corrections(db, inv, body.fields,
                          [li.model_dump() for li in body.line_items] if body.line_items is not None else None,
                          body.corrected_by, body.comment)
    except CorrectionError as exc:
        db.rollback()
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    return get_invoice(invoice_id, db)


@router.post("/{invoice_id}/approve", response_model=InvoiceDetail,
             summary="Approve an invoice after review (clears needs_review)")
def approve_invoice(invoice_id: str, body: ApproveRequest, db: Session = Depends(get_db)):
    inv = db.get(Invoice, invoice_id)
    if not inv:
        raise HTTPException(404, "Invoice not found")
    inv.review_status = "approved"
    revalidate(db, inv)
    inv.needs_review = False
    log_event(db, inv.document_id, "approved", f"Invoice approved by {body.approved_by}",
              {"comment": body.comment, "open_issues": len(inv.issues)}, invoice_id=inv.id)
    refresh_document_status(inv.document)
    db.commit()
    return get_invoice(invoice_id, db)


@router.post("/{invoice_id}/revalidate", response_model=list[IssueOut])
def revalidate_invoice(invoice_id: str, db: Session = Depends(get_db)):
    inv = db.get(Invoice, invoice_id)
    if not inv:
        raise HTTPException(404, "Invoice not found")
    revalidate(db, inv)
    refresh_document_status(inv.document)
    db.commit()
    db.refresh(inv)
    return inv.issues
