"""Validation rules + cross-verification logic."""
from dataclasses import replace
from datetime import date
from types import SimpleNamespace

from app.reconcile import reconcile
from app.validation.rules import InvoiceView, needs_review, validate_invoice

GOOD = InvoiceView(
    id="1", invoice_number="INV-1", invoice_date="2024-05-01", supplier_name="Bluepeak Ltd",
    customer_name="Maplecrest", subtotal=420.0, tax=63.0, total=483.0, currency="USD",
    line_items=[{"description": "a", "quantity": 10, "unit_price": 25.0, "amount": 250.0},
                {"description": "b", "quantity": 4, "unit_price": 42.5, "amount": 170.0}],
    confidence={"total": 0.95},
)


def codes(inv, **kw):
    return {i.code for i in validate_invoice(inv, today=date(2025, 1, 1), **kw)}


def test_valid_invoice_has_no_issues():
    issues = validate_invoice(GOOD, today=date(2025, 1, 1))
    assert issues == []
    assert not needs_review(issues)


def test_missing_fields():
    inv = replace(GOOD, invoice_number=None, total=None, customer_name=None)
    issues = validate_invoice(inv, today=date(2025, 1, 1))
    errs = {(i.field, i.severity) for i in issues if i.code == "missing_field"}
    assert ("invoice_number", "error") in errs and ("total", "error") in errs
    assert ("customer_name", "warning") in errs
    assert needs_review(issues)


def test_total_mismatch():
    c = codes(replace(GOOD, total=500.0))
    assert "total_mismatch" in c


def test_tolerates_rounding():
    assert "total_mismatch" not in codes(replace(GOOD, total=483.01))


def test_small_error_on_large_invoice_is_caught():
    big = replace(GOOD, subtotal=8568.29, tax=706.88, total=9276.07, line_items=[])
    assert "total_mismatch" in codes(big)  # off by 0.90


def test_line_items_mismatch():
    items = [dict(GOOD.line_items[0]), dict(GOOD.line_items[1], amount=200.0)]
    c = codes(replace(GOOD, line_items=items))
    assert "line_items_mismatch" in c
    assert "line_item_arithmetic" in c  # 4 x 42.5 != 200


def test_numeric_sanity_rules():
    assert "tax_exceeds_subtotal" in codes(replace(GOOD, tax=500.0, total=920.0))
    assert "negative_amount" in codes(replace(GOOD, subtotal=-420.0, tax=-63.0, total=-483.0, line_items=[]))
    assert "unusual_tax_rate" in codes(replace(GOOD, tax=200.0, total=620.0))
    assert "invalid_currency" in codes(replace(GOOD, currency="XYZ"))
    assert "future_date" in codes(replace(GOOD, invoice_date="2030-01-01"))
    assert "tax_missing_for_difference" in codes(replace(GOOD, tax=None))


def test_low_confidence_flags_review():
    issues = validate_invoice(replace(GOOD, confidence={"supplier_name": 0.3}), today=date(2025, 1, 1))
    assert {i.code for i in issues} == {"low_confidence"}
    assert needs_review(issues)


def test_duplicate_detection():
    lookup = lambda v: [{"id": "2", "document_id": "d2", "invoice_number": "INV-1",  # noqa: E731
                         "supplier_name": "BLUEPEAK LIMITED", "filename": "other.pdf"}]
    assert "duplicate_invoice" in codes(GOOD, duplicate_lookup=lookup)
    other_supplier = lambda v: [{"id": "2", "document_id": "d2", "invoice_number": "INV-1",  # noqa: E731
                                 "supplier_name": "Someone Else", "filename": "x.pdf"}]
    assert "duplicate_invoice" not in codes(GOOD, duplicate_lookup=other_supplier)


def _inv(id_, number, total, **kw):
    base = dict(id=id_, invoice_number=number, total=total, invoice_date="2024-01-01", supplier_name="Bluepeak",
                customer_name="Maple", subtotal=None, tax=None, currency="USD", line_items=[],
                page_start=1, source_ref=None)
    base.update(kw)
    return SimpleNamespace(**base)


def test_reconcile_pdf_vs_excel():
    left = [_inv("l1", "INV-1", 100.0), _inv("l2", "INV-2", 200.0), _inv("l3", "INV-3", 300.0)]
    right = [_inv("r1", "inv 1", 100.0), _inv("r2", "INV-2", 250.0), _inv("r4", "INV-4", 50.0)]
    summary, results = reconcile(left, right)
    by = {r["invoice_number"]: r for r in results}
    assert by["INV-1"]["status"] == "matched"
    assert by["INV-2"]["status"] == "mismatch"
    assert by["INV-2"]["differences"][0] == {"field": "total", "left": 200.0, "right": 250.0, "difference": 50.0}
    assert by["INV-3"]["status"] == "missing_in_right"
    assert by["INV-4"]["status"] == "missing_in_left"
    assert summary["matched"] == 1 and summary["mismatched"] == 1 and not summary["fully_reconciled"]


def test_reconcile_fallback_match_on_supplier_date_total():
    left = [_inv("l1", None, 100.0)]
    right = [_inv("r1", "INV-9", 100.0)]
    summary, results = reconcile(left, right)
    assert results[0]["matched_by"] == "supplier_date_total"
    assert results[0]["differences"][0]["field"] == "invoice_number"
