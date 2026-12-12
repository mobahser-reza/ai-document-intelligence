"""Pydantic API schemas."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class IssueOut(ORM):
    id: int
    code: str
    field: str | None
    severity: str
    message: str
    details: dict[str, Any] = {}


class CorrectionOut(ORM):
    id: int
    field: str
    old_value: Any = None
    new_value: Any = None
    corrected_by: str
    comment: str | None
    created_at: datetime


class LineItemIn(BaseModel):
    description: str | None = None
    quantity: float | str | None = None
    unit_price: float | str | None = None
    amount: float | str | None = None


class InvoiceOut(ORM):
    id: str
    document_id: str
    segment_index: int
    page_start: int | None
    page_end: int | None
    source_ref: str | None
    invoice_number: str | None
    invoice_date: str | None
    supplier_name: str | None
    customer_name: str | None
    subtotal: float | None
    tax: float | None
    total: float | None
    currency: str | None
    line_items: list[dict[str, Any]]
    field_confidence: dict[str, Any]
    field_evidence: dict[str, Any]
    extraction_method: str
    needs_review: bool
    review_status: str
    issues: list[IssueOut] = []
    created_at: datetime
    updated_at: datetime


class InvoiceDetail(InvoiceOut):
    corrections: list[CorrectionOut] = []
    filename: str | None = None


class DocumentOut(ORM):
    id: str
    filename: str
    file_type: str
    mime_type: str
    size_bytes: int
    status: str
    progress: int
    stage: str | None
    page_count: int | None
    ocr_pages: int
    error: str | None
    attempts: int
    duplicate_of: str | None
    processing_ms: int | None
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    semantic_index: str | None = None
    invoice_count: int = 0
    issue_count: int = 0
    needs_review_count: int = 0


class DocumentDetail(DocumentOut):
    invoices: list[InvoiceOut] = []


class DocumentStatusOut(BaseModel):
    id: str
    status: str
    progress: int
    stage: str | None
    error: str | None
    attempts: int
    page_count: int | None


class UploadRejected(BaseModel):
    filename: str
    reason: str


class UploadResponse(BaseModel):
    accepted: list[DocumentOut]
    rejected: list[UploadRejected]


class PageOut(ORM):
    page_number: int
    sheet_name: str | None
    method: str
    text: str
    ocr_confidence: float | None
    warnings: list[Any]


class EventOut(ORM):
    id: int
    invoice_id: str | None
    event_type: str
    message: str
    data: dict[str, Any]
    created_at: datetime


class JobOut(ORM):
    id: str
    document_id: str
    kind: str
    status: str
    attempt: int
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    duration_ms: int | None


class CorrectionRequest(BaseModel):
    fields: dict[str, Any] = Field(default_factory=dict, description="field -> corrected value (null clears)")
    line_items: list[LineItemIn] | None = None
    comment: str | None = Field(default=None, max_length=2000)
    corrected_by: str = Field(default="reviewer", max_length=100)


class ApproveRequest(BaseModel):
    comment: str | None = Field(default=None, max_length=2000)
    approved_by: str = Field(default="reviewer", max_length=100)


class SearchHit(BaseModel):
    document_id: str
    filename: str
    file_type: str
    document_status: str
    invoice_id: str | None
    invoice_number: str | None
    supplier_name: str | None
    customer_name: str | None
    invoice_date: str | None
    total: float | None
    currency: str | None
    needs_review: bool | None
    page_number: int | None
    snippet: str
    score: float
    keyword_score: float | None
    semantic_score: float | None


class SearchResponse(BaseModel):
    query: str
    mode: str
    count: int
    took_ms: int
    results: list[SearchHit]


class Page(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[Any]


class ReconcileRequest(BaseModel):
    left_document_id: str
    right_document_id: str


class ReprocessResult(BaseModel):
    requeued: list[str]
    skipped: list[dict[str, str]] = []
