"""Business validation rules for extracted invoices.

Each rule returns issues with a severity:
* error   -> data is missing/wrong; the invoice needs manual review
* warning -> suspicious; needs review when confidence is also low
* info    -> informational only
"""
from __future__ import annotations

from dataclasses import dataclass, field as dc_field
from datetime import date, timedelta
from typing import Any, Callable, Iterable

from ..config import get_settings
from ..extraction.normalize import ISO_CURRENCIES, amounts_close, normalize_invoice_number, normalize_name

REQUIRED_ERROR = ("invoice_number", "invoice_date", "supplier_name", "total")
REQUIRED_WARNING = ("customer_name", "subtotal", "tax", "currency")


@dataclass
class Issue:
    code: str
    severity: str
    message: str
    field: str | None = None
    details: dict[str, Any] = dc_field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "severity": self.severity, "message": self.message,
                "field": self.field, "details": self.details}


@dataclass
class InvoiceView:
    """Plain view of an invoice used by the validator (decoupled from the ORM)."""

    id: str | None
    invoice_number: str | None
    invoice_date: str | None
    supplier_name: str | None
    customer_name: str | None
    subtotal: float | None
    tax: float | None
    total: float | None
    currency: str | None
    line_items: list[dict]
    confidence: dict[str, float]


DuplicateLookup = Callable[[InvoiceView], Iterable[dict]]


def _close(a, b, n_terms: int = 1) -> bool:
    s = get_settings()
    # rounding error grows with the number of summed terms (one cent per term)
    return amounts_close(a, b, abs_tol=max(s.amount_tolerance_abs, 0.01 * n_terms), rel_tol=s.amount_tolerance_rel)


def validate_invoice(inv: InvoiceView, duplicate_lookup: DuplicateLookup | None = None,
                     today: date | None = None) -> list[Issue]:
    s = get_settings()
    today = today or date.today()
    issues: list[Issue] = []

    # --- 1. missing fields
    for f in REQUIRED_ERROR:
        if getattr(inv, f) in (None, ""):
            issues.append(Issue("missing_field", "error", f"Required field '{f}' is missing", f))
    for f in REQUIRED_WARNING:
        if getattr(inv, f) in (None, ""):
            issues.append(Issue("missing_field", "warning", f"Field '{f}' is missing", f))

    # --- 2. numeric sanity
    for f in ("subtotal", "tax", "total"):
        v = getattr(inv, f)
        if v is None:
            continue
        if not isinstance(v, (int, float)):
            issues.append(Issue("invalid_number", "error", f"'{f}' is not a number: {v!r}", f))
            continue
        if v < 0:
            issues.append(Issue("negative_amount", "warning",
                                f"'{f}' is negative ({v}); verify if this is a credit note", f))
        if abs(v) > 1e10:
            issues.append(Issue("implausible_amount", "error", f"'{f}' is implausibly large ({v})", f))
    if inv.total == 0:
        issues.append(Issue("zero_total", "warning", "Invoice total is zero", "total"))

    st, tx, tt = inv.subtotal, inv.tax, inv.total
    if isinstance(tx, (int, float)) and isinstance(st, (int, float)) and st > 0:
        rate = tx / st
        if tx > st:
            issues.append(Issue("tax_exceeds_subtotal", "error", f"Tax ({tx}) exceeds subtotal ({st})", "tax"))
        elif rate > 0.35:
            issues.append(Issue("unusual_tax_rate", "warning", f"Tax rate {rate:.1%} is unusually high", "tax",
                                {"rate": round(rate, 4)}))
    if isinstance(tt, (int, float)) and isinstance(st, (int, float)) and tt + 0.005 < st and (tx or 0) >= 0:
        issues.append(Issue("total_below_subtotal", "error", f"Total ({tt}) is lower than subtotal ({st})", "total"))

    # --- 3. arithmetic consistency
    if all(isinstance(x, (int, float)) for x in (st, tx, tt)):
        if not _close(st + tx, tt):
            issues.append(Issue("total_mismatch", "error",
                                f"Subtotal + tax ({st + tx:.2f}) does not equal total ({tt:.2f})", "total",
                                {"expected": round(st + tx, 2), "actual": tt, "difference": round(tt - st - tx, 2)}))
    elif isinstance(st, (int, float)) and isinstance(tt, (int, float)) and tx is None and not _close(st, tt):
        issues.append(Issue("tax_missing_for_difference", "warning",
                            f"Total differs from subtotal by {tt - st:.2f} but no tax amount was found", "tax"))

    items = inv.line_items or []
    amounts = [li.get("amount") for li in items if isinstance(li.get("amount"), (int, float))]
    if items and len(amounts) == len(items):
        s_items = round(sum(amounts), 4)
        target_name, target = ("subtotal", st) if isinstance(st, (int, float)) else ("total", tt)
        if isinstance(target, (int, float)) and not _close(s_items, target, len(amounts)):
            # some invoices list gross line amounts: accept if lines sum to the total instead
            if not (target_name == "subtotal" and isinstance(tt, (int, float)) and _close(s_items, tt, len(amounts))):
                issues.append(Issue("line_items_mismatch", "error",
                                    f"Line items sum ({s_items:.2f}) does not equal {target_name} ({target:.2f})",
                                    "line_items",
                                    {"line_items_sum": s_items, target_name: target,
                                     "difference": round(target - s_items, 2)}))
    elif items and len(amounts) < len(items):
        issues.append(Issue("line_item_amount_missing", "warning",
                            f"{len(items) - len(amounts)} line item(s) have no amount", "line_items"))
    for idx, li in enumerate(items):
        q, p, a = li.get("quantity"), li.get("unit_price"), li.get("amount")
        if all(isinstance(x, (int, float)) for x in (q, p, a)) and not _close(q * p, a):
            issues.append(Issue("line_item_arithmetic", "warning",
                                f"Line {idx + 1}: quantity x unit price ({q * p:.2f}) != amount ({a:.2f})",
                                "line_items", {"line": idx + 1}))

    # --- 4. dates and currency
    if inv.invoice_date:
        try:
            d = date.fromisoformat(inv.invoice_date)
            if d > today + timedelta(days=1):
                issues.append(Issue("future_date", "warning", f"Invoice date {d} is in the future", "invoice_date"))
            if d.year < 2000:
                issues.append(Issue("old_date", "warning", f"Invoice date {d} is implausibly old", "invoice_date"))
        except ValueError:
            issues.append(Issue("invalid_date", "error", f"Invalid date '{inv.invoice_date}'", "invoice_date"))
    if inv.currency and inv.currency not in ISO_CURRENCIES:
        issues.append(Issue("invalid_currency", "error", f"Unknown currency code '{inv.currency}'", "currency"))

    # --- 5. low-confidence (uncertain) fields
    for f, c in (inv.confidence or {}).items():
        if f == "line_items":
            continue
        if getattr(inv, f, None) is not None and c < s.low_confidence_threshold:
            issues.append(Issue("low_confidence", "warning",
                                f"Low extraction confidence for '{f}' ({c:.2f})", f, {"confidence": c}))

    # --- 6. duplicates
    if duplicate_lookup and inv.invoice_number:
        for dup in duplicate_lookup(inv):
            same_supplier = (not inv.supplier_name or not dup.get("supplier_name")
                             or normalize_name(inv.supplier_name) == normalize_name(dup.get("supplier_name")))
            if same_supplier:
                issues.append(Issue("duplicate_invoice", "error",
                                    f"Duplicate of invoice {dup.get('invoice_number')} in document "
                                    f"'{dup.get('filename')}'", "invoice_number",
                                    {"other_invoice_id": dup.get("id"), "other_document_id": dup.get("document_id")}))
                break
    return issues


def needs_review(issues: list[Issue]) -> bool:
    return any(i.severity == "error" or i.code == "low_confidence" for i in issues)


def normalized_number(value: str | None) -> str | None:
    return normalize_invoice_number(value)
