"""Cross-verification between two processed documents (PDF-PDF, PDF-Excel, Excel-CSV ...).

Typical use: an invoice PDF batch vs the accounting export in Excel. Invoices are matched by
normalised invoice number (fallback: supplier + date + total), then every field is compared.
"""
from __future__ import annotations

from typing import Any

from .extraction.normalize import amounts_close, normalize_invoice_number, normalize_name
from .models import Invoice

COMPARE_FIELDS = ("invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency")


def _eq(field: str, a, b) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    if field in ("subtotal", "tax", "total"):
        return amounts_close(a, b)
    if field in ("supplier_name", "customer_name"):
        na, nb = normalize_name(a) or "", normalize_name(b) or ""
        return na == nb or (len(na) > 3 and (na in nb or nb in na))
    return str(a).strip().upper() == str(b).strip().upper()


def _key(inv: Invoice) -> str | None:
    return normalize_invoice_number(inv.invoice_number)


def _fallback_key(inv: Invoice) -> tuple | None:
    if inv.supplier_name and inv.total is not None and inv.invoice_date:
        return normalize_name(inv.supplier_name), round(inv.total, 2), inv.invoice_date
    return None


def _brief(inv: Invoice) -> dict[str, Any]:
    return {"id": inv.id, "invoice_number": inv.invoice_number, "total": inv.total,
            "supplier_name": inv.supplier_name, "invoice_date": inv.invoice_date, "currency": inv.currency,
            "page_start": inv.page_start, "source_ref": inv.source_ref}


def reconcile(left: list[Invoice], right: list[Invoice]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    right_by_key: dict[str, list[Invoice]] = {}
    right_by_fb: dict[tuple, list[Invoice]] = {}
    for r in right:
        if (k := _key(r)):
            right_by_key.setdefault(k, []).append(r)
        if (fb := _fallback_key(r)):
            right_by_fb.setdefault(fb, []).append(r)
    used: set[str] = set()
    results: list[dict[str, Any]] = []

    for l in left:
        match, how = None, None
        k = _key(l)
        for cand in right_by_key.get(k, []) if k else []:
            if cand.id not in used:
                match, how = cand, "invoice_number"
                break
        if match is None and (fb := _fallback_key(l)):
            for cand in right_by_fb.get(fb, []):
                if cand.id not in used:
                    match, how = cand, "supplier_date_total"
                    break
        if match is None:
            results.append({"status": "missing_in_right", "invoice_number": l.invoice_number,
                            "left": _brief(l), "right": None, "differences": []})
            continue
        used.add(match.id)
        diffs = []
        for f in COMPARE_FIELDS:
            a, b = getattr(l, f), getattr(match, f)
            if not _eq(f, a, b):
                d = {"field": f, "left": a, "right": b}
                if f in ("subtotal", "tax", "total") and a is not None and b is not None:
                    d["difference"] = round(b - a, 2)
                diffs.append(d)
        if l.line_items and match.line_items:
            la = sum(li.get("amount") or 0 for li in l.line_items)
            ra = sum(li.get("amount") or 0 for li in match.line_items)
            if len(l.line_items) != len(match.line_items):
                diffs.append({"field": "line_item_count", "left": len(l.line_items), "right": len(match.line_items)})
            if not amounts_close(la, ra):
                diffs.append({"field": "line_items_sum", "left": round(la, 2), "right": round(ra, 2),
                              "difference": round(ra - la, 2)})
        if how == "supplier_date_total" and _key(l) != _key(match):
            diffs.insert(0, {"field": "invoice_number", "left": l.invoice_number, "right": match.invoice_number})
        results.append({"status": "matched" if not diffs else "mismatch", "matched_by": how,
                        "invoice_number": l.invoice_number or match.invoice_number,
                        "left": _brief(l), "right": _brief(match), "differences": diffs})

    for r in right:
        if r.id not in used:
            results.append({"status": "missing_in_left", "invoice_number": r.invoice_number,
                            "left": None, "right": _brief(r), "differences": []})

    summary = {
        "left_invoices": len(left),
        "right_invoices": len(right),
        "matched": sum(1 for r in results if r["status"] == "matched"),
        "mismatched": sum(1 for r in results if r["status"] == "mismatch"),
        "missing_in_right": sum(1 for r in results if r["status"] == "missing_in_right"),
        "missing_in_left": sum(1 for r in results if r["status"] == "missing_in_left"),
        "left_total": round(sum(i.total or 0 for i in left), 2),
        "right_total": round(sum(i.total or 0 for i in right), 2),
    }
    summary["total_difference"] = round(summary["right_total"] - summary["left_total"], 2)
    summary["fully_reconciled"] = summary["matched"] == len(results) and len(results) > 0
    return summary, results
