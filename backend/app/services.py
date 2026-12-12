"""Domain services shared by the pipeline and the API: persist, validate, correct."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .extraction.normalize import (
    clean_text_value,
    normalize_currency,
    normalize_invoice_number,
    normalize_name,
    parse_amount,
    parse_date,
)
from .extraction.schema import ExtractionResult
from .models import Correction, Document, DocumentStatus, Invoice, ProcessingEvent, ValidationIssue
from .validation.rules import InvoiceView, Issue, needs_review, validate_invoice


def log_event(db: Session, document_id: str, event_type: str, message: str,
              data: dict | None = None, invoice_id: str | None = None) -> None:
    db.add(ProcessingEvent(document_id=document_id, invoice_id=invoice_id, event_type=event_type,
                           message=message, data=data or {}))


def invoice_view(inv: Invoice) -> InvoiceView:
    return InvoiceView(
        id=inv.id, invoice_number=inv.invoice_number, invoice_date=inv.invoice_date,
        supplier_name=inv.supplier_name, customer_name=inv.customer_name, subtotal=inv.subtotal,
        tax=inv.tax, total=inv.total, currency=inv.currency, line_items=inv.line_items or [],
        confidence=inv.field_confidence or {},
    )


SPREADSHEET_TYPES = ("xlsx", "xls", "csv")


def duplicate_lookup_factory(db: Session, file_type: str | None = None):
    """Find other invoices with the same normalised number.

    Duplicates are only searched within the same source family: an accounting export (spreadsheet)
    listing an invoice is a *record of* that invoice, not a duplicate of the PDF. PDF vs export
    differences are the job of cross-verification (reconciliations).
    """
    def lookup(view: InvoiceView):
        norm = normalize_invoice_number(view.invoice_number)
        if not norm:
            return []
        q = (select(Invoice, Document.filename)
             .join(Document, Document.id == Invoice.document_id)
             .where(Invoice.invoice_number_norm == norm, Invoice.id != view.id))
        if file_type is not None:
            if file_type in SPREADSHEET_TYPES:
                q = q.where(Document.file_type.in_(SPREADSHEET_TYPES))
            else:
                q = q.where(Document.file_type.not_in(SPREADSHEET_TYPES))
        rows = db.execute(q.order_by(Invoice.created_at)).all()
        return [{"id": i.id, "document_id": i.document_id, "invoice_number": i.invoice_number,
                 "supplier_name": i.supplier_name, "filename": fn} for i, fn in rows]
    return lookup


def possible_duplicates(db: Session, inv: Invoice) -> list[Issue]:
    """Same supplier + date + total but a different number (re-numbered resubmission)."""
    if not (inv.supplier_name and inv.invoice_date and inv.total is not None):
        return []
    rows = db.scalars(
        select(Invoice).where(Invoice.invoice_date == inv.invoice_date, Invoice.total == inv.total,
                              Invoice.id != inv.id)
    ).all()
    out = []
    for o in rows:
        if normalize_name(o.supplier_name) == normalize_name(inv.supplier_name) and \
                normalize_invoice_number(o.invoice_number) != normalize_invoice_number(inv.invoice_number):
            out.append(Issue("possible_duplicate", "warning",
                             f"Same supplier, date and total as invoice {o.invoice_number}", "invoice_number",
                             {"other_invoice_id": o.id, "other_document_id": o.document_id}))
            break
    return out


def revalidate(db: Session, inv: Invoice) -> list[Issue]:
    db.flush()
    for old in list(inv.issues):
        db.delete(old)
    inv.issues = []
    doc = inv.document or db.get(Document, inv.document_id)
    issues = validate_invoice(invoice_view(inv), duplicate_lookup_factory(db, doc.file_type if doc else None))
    issues += possible_duplicates(db, inv)
    if doc is not None and (doc.meta or {}).get("damaged"):
        issues.append(Issue("source_document_damaged", "error",
                            "Source file was damaged and only partially recovered; verify all values"))
    for i in issues:
        inv.issues.append(ValidationIssue(document_id=inv.document_id, code=i.code, field=i.field,
                                          severity=i.severity, message=i.message, details=i.details))
    inv.needs_review = needs_review(issues) and inv.review_status != "approved"
    return issues


def save_extraction(db: Session, doc: Document, res: ExtractionResult, segment_index: int) -> Invoice:
    v = res.values
    inv = Invoice(
        document_id=doc.id,
        segment_index=segment_index,
        page_start=res.page_start,
        page_end=res.page_end,
        source_ref=res.source_ref,
        invoice_number=v.get("invoice_number"),
        invoice_number_norm=normalize_invoice_number(v.get("invoice_number")),
        invoice_date=v.get("invoice_date"),
        supplier_name=v.get("supplier_name"),
        customer_name=v.get("customer_name"),
        subtotal=v.get("subtotal"),
        tax=v.get("tax"),
        total=v.get("total"),
        currency=v.get("currency"),
        line_items=[li.to_dict() for li in res.line_items],
        field_confidence=res.confidence,
        field_evidence={**res.evidence, **({"_notes": "; ".join(res.notes)} if res.notes else {})},
        extraction_method=res.method,
    )
    db.add(inv)
    doc.invoices.append(inv)
    db.flush()
    revalidate(db, inv)
    return inv


def refresh_document_status(doc: Document) -> None:
    if doc.status in (DocumentStatus.FAILED, DocumentStatus.QUEUED, DocumentStatus.PROCESSING):
        return
    if not doc.invoices or any(i.needs_review for i in doc.invoices):
        doc.status = DocumentStatus.NEEDS_REVIEW
    else:
        doc.status = DocumentStatus.COMPLETED


# ------------------------------------------------------------------ corrections
EDITABLE = {
    "invoice_number": clean_text_value,
    "invoice_date": parse_date,
    "supplier_name": clean_text_value,
    "customer_name": clean_text_value,
    "subtotal": parse_amount,
    "tax": parse_amount,
    "total": parse_amount,
    "currency": normalize_currency,
}


class CorrectionError(ValueError):
    pass


def apply_corrections(db: Session, inv: Invoice, fields: dict[str, Any], line_items: list[dict] | None,
                      user: str, comment: str | None) -> list[Correction]:
    made: list[Correction] = []
    for name, raw in fields.items():
        if name not in EDITABLE:
            raise CorrectionError(f"Field '{name}' cannot be edited")
        new = None if raw in (None, "") else EDITABLE[name](raw)
        if raw not in (None, "") and new is None:
            raise CorrectionError(f"Invalid value for '{name}': {raw!r}")
        old = getattr(inv, name)
        if old == new:
            continue
        setattr(inv, name, new)
        if name == "invoice_number":
            inv.invoice_number_norm = normalize_invoice_number(new)
        conf = dict(inv.field_confidence or {})
        conf[name] = 1.0  # human-verified
        inv.field_confidence = conf
        c = Correction(invoice_id=inv.id, field=name, old_value=old, new_value=new, corrected_by=user, comment=comment)
        inv.corrections.append(c)
        made.append(c)
    if line_items is not None:
        cleaned = []
        for li in line_items:
            cleaned.append({
                "description": clean_text_value(li.get("description")),
                "quantity": parse_amount(li.get("quantity")),
                "unit_price": parse_amount(li.get("unit_price")),
                "amount": parse_amount(li.get("amount")),
            })
        if cleaned != (inv.line_items or []):
            c = Correction(invoice_id=inv.id, field="line_items", old_value=inv.line_items, new_value=cleaned,
                           corrected_by=user, comment=comment)
            inv.line_items = cleaned
            conf = dict(inv.field_confidence or {})
            conf["line_items"] = 1.0
            inv.field_confidence = conf
            inv.corrections.append(c)
            made.append(c)
    if made:
        inv.review_status = "corrected"
        log_event(db, inv.document_id, "corrected",
                  f"{len(made)} field(s) corrected by {user}: " + ", ".join(c.field for c in made),
                  {"fields": [c.field for c in made]}, invoice_id=inv.id)
    revalidate(db, inv)
    refresh_document_status(inv.document)
    return made
