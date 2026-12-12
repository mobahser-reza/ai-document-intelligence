"""Extraction data model shared by the rule-based, LLM and spreadsheet extractors."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

HEADER_FIELDS = (
    "invoice_number",
    "invoice_date",
    "supplier_name",
    "customer_name",
    "subtotal",
    "tax",
    "total",
    "currency",
)
AMOUNT_FIELDS = ("subtotal", "tax", "total")


@dataclass
class LineItem:
    description: str | None = None
    quantity: float | None = None
    unit_price: float | None = None
    amount: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "description": self.description,
            "quantity": self.quantity,
            "unit_price": self.unit_price,
            "amount": self.amount,
        }


@dataclass
class ExtractionResult:
    """Values are None when absent or not verifiable - extractors never invent values."""

    values: dict[str, Any] = field(default_factory=lambda: {f: None for f in HEADER_FIELDS})
    confidence: dict[str, float] = field(default_factory=dict)
    evidence: dict[str, str] = field(default_factory=dict)
    line_items: list[LineItem] = field(default_factory=list)
    method: str = "rules"
    notes: list[str] = field(default_factory=list)
    page_start: int | None = None
    page_end: int | None = None
    source_ref: str | None = None

    def set(self, name: str, value: Any, confidence: float, evidence: str | None = None) -> None:
        self.values[name] = value
        self.confidence[name] = round(float(confidence), 3)
        if evidence:
            self.evidence[name] = evidence[:300]

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.values,
            "line_items": [li.to_dict() for li in self.line_items],
            "confidence": self.confidence,
            "evidence": self.evidence,
            "method": self.method,
            "notes": self.notes,
        }
