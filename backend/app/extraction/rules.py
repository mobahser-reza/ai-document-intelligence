"""Deterministic, label-driven invoice extractor.

Runs on every document (free, fast, offline). It is also the fallback when the LLM is
unavailable, and a second opinion that the hybrid extractor uses to calibrate confidence.
It only returns values it can point to in the text (evidence); otherwise None.
"""
from __future__ import annotations

import re

from .normalize import (
    clean_text_value,
    detect_currency,
    ISO_CURRENCIES,
    parse_amount,
    parse_date,
    amounts_close,
)
from .schema import ExtractionResult, LineItem

COL_SPLIT = re.compile(r"\s{3,}|\t+|\s*\|\s*")
AMOUNT_TOKEN = re.compile(
    r"(?<![\w.%])\(?-?(?:[A-Z]{3}\s?|[$€£¥₹৳]\s?)?\d{1,3}(?:[,.'  ]\d{3})*(?:[.,]\d{1,2})?\)?(?![\d%])"
    r"|(?<![\w.%])\(?-?(?:[A-Z]{3}\s?|[$€£¥₹৳]\s?)?\d+(?:[.,]\d{1,2})?\)?(?![\d%])"
)

INV_NO_RE = re.compile(
    r"\b(?:tax\s+)?(?:invoice|inv|bill|receipt)\s*(?:no|number|num|nr|#|id|ref(?:erence)?)\b\.?\s*[:#.\-]?\s*"
    r"(?P<val>[A-Za-z0-9][A-Za-z0-9\-/_.]{0,30}[A-Za-z0-9]|[0-9])",
    re.I,
)
INV_NO_RE2 = re.compile(r"\binvoice\s*[:#]\s*(?P<val>[A-Za-z0-9][A-Za-z0-9\-/_.]{1,30})", re.I)
INV_LABEL_ONLY = re.compile(
    r"\b(?:tax\s+)?(?:invoice|inv|bill|receipt)\s*(?:no|number|num|nr|#|id)\b\.?\s*[:#.]?\s*$", re.I
)

DATE_LABEL = re.compile(
    r"\b(?:invoice\s+date|inv\.?\s+date|date\s+of\s+issue|issue\s+date|issued(?:\s+on)?|billing\s+date|"
    r"bill\s+date|document\s+date|date)\b\s*[:.\-]?",
    re.I,
)
NOT_INVOICE_DATE = re.compile(r"\b(due|delivery|ship|shipping|order|payment|period|service|expiry|valid)\b", re.I)

SUPPLIER_LABEL = re.compile(
    r"^(?:from|supplier|vendor|seller|sold\s+by|bill\s+from|issued\s+by|company|merchant|payee)\b\s*(?:name)?\s*[:\-]?\s*",
    re.I,
)
CUSTOMER_LABEL = re.compile(
    r"^(?:bill(?:ed)?\s+to|invoice\s+to|sold\s+to|customer|client|buyer|to|purchaser|recipient)\b\s*(?:name)?\s*[:\-]?\s*",
    re.I,
)
COMPANY_HINT = re.compile(
    r"\b(?:(?:ltd|limited|inc|llc|llp|gmbh|corp|corporation|company|plc|pvt|solutions|services|trading|"
    r"industries|enterprises|group|holdings|supplies|systems|technologies|partners|associates|ag|bv)\b|co\.|s\.a\.)",
    re.I,
)
SKIP_TOP = re.compile(
    r"^(tax\s+)?invoice\b|^receipt\b|^bill\b|^page\s+\d|^original|^copy|^date|^invoice\s+(no|number|#)|"
    r"^(tel|phone|fax|email|e-mail|www\.|http|vat|gst|tin|reg|abn)\b|@|^\d",
    re.I,
)

SUBTOTAL_LBL = re.compile(
    r"\b(sub[\s\-]?total|net\s+(amount|total|value)|total\s+(before|excl\.?|excluding|ex\.?)\s*(tax|vat|gst)?|"
    r"taxable\s+(amount|value)|amount\s+before\s+tax)\b",
    re.I,
)
TAX_LBL = re.compile(r"\b(tax|vat|gst|hst|pst|sales\s+tax|tax\s+amount|total\s+tax|iva|mwst)\b", re.I)
TOTAL_STRONG = re.compile(
    r"\b(grand\s+total|total\s+due|amount\s+due|balance\s+due|total\s+amount(\s+due)?|invoice\s+total|"
    r"total\s+payable|amount\s+payable|total\s+(incl\.?|including)\s*(tax|vat|gst)?|total\s+\(?incl)",
    re.I,
)
TOTAL_WEAK = re.compile(r"\btotal\b", re.I)
TAX_EXCLUDE = re.compile(r"\b(excl|excluding|before|incl|including|reg|registration|number|no\.|id)\b", re.I)

ITEM_HEADER = re.compile(r"\b(description|[il1]tems?|product|service|particulars|details)\b", re.I)
ITEM_HEADER_NUM = re.compile(r"\b(qty|quantity|units?|hrs|hours|amount|price|rate|total|unit\s+price)\b", re.I)
ITEMS_END = re.compile(r"\b(sub[\s\-]?total|total|tax|vat|gst|amount\s+due|balance|notes?|terms|payment)\b", re.I)


def _amounts_in(s: str) -> list[tuple[str, float]]:
    out = []
    for m in AMOUNT_TOKEN.finditer(s):
        raw = m.group(0).strip()
        v = parse_amount(raw)
        if v is not None:
            out.append((raw, v))
    return out


def _columns(line: str) -> list[str]:
    return [c.strip() for c in COL_SPLIT.split(line) if c and c.strip()]


class RuleBasedExtractor:
    method = "rules"

    def extract(self, text: str) -> ExtractionResult:
        res = ExtractionResult(method=self.method)
        lines = [ln.rstrip() for ln in (text or "").splitlines()]
        lines = [ln for ln in lines if ln.strip()]
        if not lines:
            res.notes.append("no_text")
            return res
        self._invoice_number(lines, res)
        self._invoice_date(lines, res)
        self._parties(lines, res)
        self._amounts(lines, res)
        self._currency(text, lines, res)
        self._line_items(lines, res)
        self._consistency_boost(res)
        return res

    # ------------------------------------------------------------- invoice number
    def _invoice_number(self, lines: list[str], res: ExtractionResult) -> None:
        for i, ln in enumerate(lines):
            for col in _columns(ln) or [ln]:
                m = INV_NO_RE.search(col) or INV_NO_RE2.search(col)
                if m and re.search(r"\d", m.group("val")):
                    res.set("invoice_number", m.group("val").strip(".-/"), 0.9, col)
                    return
            if INV_LABEL_ONLY.search(ln) and i + 1 < len(lines):
                cand = _columns(lines[i + 1])[:1]
                if cand and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9\-/_.]{0,30}", cand[0]) and re.search(r"\d", cand[0]):
                    res.set("invoice_number", cand[0], 0.75, f"{ln} / {lines[i + 1]}")
                    return
        # column header layout: "Invoice No    Date" / "INV-1    2024-01-01"
        for i, ln in enumerate(lines[:-1]):
            cols = _columns(ln)
            for j, c in enumerate(cols):
                if INV_LABEL_ONLY.search(c):
                    nxt = _columns(lines[i + 1])
                    if len(nxt) == len(cols) and re.search(r"\d", nxt[j]):
                        res.set("invoice_number", nxt[j], 0.7, f"{ln} / {lines[i + 1]}")
                        return

    # ------------------------------------------------------------- date
    def _invoice_date(self, lines: list[str], res: ExtractionResult) -> None:
        candidates: list[tuple[float, str, str]] = []
        for i, ln in enumerate(lines):
            for col in _columns(ln) or [ln]:
                m = DATE_LABEL.search(col)
                if not m:
                    continue
                prefix = col[: m.end()]
                if NOT_INVOICE_DATE.search(prefix):
                    continue
                d = parse_date(col[m.end():])
                if d:
                    strong = "date" != m.group(0).strip(" :.-").lower()
                    candidates.append((0.92 if strong else 0.85, d, col))
                elif i + 1 < len(lines) and not col[m.end():].strip():
                    d2 = parse_date(lines[i + 1])
                    if d2:
                        candidates.append((0.7, d2, f"{col} / {lines[i + 1]}"))
        if candidates:
            conf, d, ev = max(candidates, key=lambda c: c[0])
            res.set("invoice_date", d, conf, ev)
            return
        for ln in lines[:40]:  # unlabeled: first date near the top that is not a due date
            if NOT_INVOICE_DATE.search(ln):
                continue
            d = parse_date(ln)
            if d:
                res.set("invoice_date", d, 0.5, ln)
                return

    # ------------------------------------------------------------- supplier / customer
    def _label_value(self, lines: list[str], i: int, col_idx: int, cols: list[str], rx: re.Pattern) -> str | None:
        rest = rx.sub("", cols[col_idx], count=1).strip()
        if rest and re.search(r"[A-Za-z]", rest):
            return rest
        # "Bill To:    Contoso Inc" -> value is the next column on the same line
        if col_idx + 1 < len(cols):
            nxt_col = cols[col_idx + 1]
            if not (SUPPLIER_LABEL.match(nxt_col) or CUSTOMER_LABEL.match(nxt_col) or DATE_LABEL.match(nxt_col)
                    or INV_NO_RE.search(nxt_col)) and re.search(r"[A-Za-z]{2}", nxt_col):
                return nxt_col
        if i + 1 < len(lines):
            nxt = _columns(lines[i + 1])
            if len(nxt) == len(cols) and len(cols) > 1:
                return nxt[col_idx]
            if nxt:
                return nxt[0] if col_idx == 0 or len(nxt) == 1 else nxt[min(col_idx, len(nxt) - 1)]
        return None

    def _parties(self, lines: list[str], res: ExtractionResult) -> None:
        for i, ln in enumerate(lines[:80]):
            cols = _columns(ln) or [ln]
            for j, col in enumerate(cols):
                if res.values["supplier_name"] is None and SUPPLIER_LABEL.match(col) and not re.match(r"^from\s+\d", col, re.I):
                    v = self._label_value(lines, i, j, cols, SUPPLIER_LABEL)
                    if v and not re.search(r"\d{3,}", v):
                        res.set("supplier_name", clean_text_value(v), 0.85, col if v in col else f"{col} / {v}")
                if res.values["customer_name"] is None and CUSTOMER_LABEL.match(col):
                    if re.match(r"^to\b", col, re.I) and not re.match(r"^to\s*:", col, re.I):
                        continue  # avoid sentences starting with "to"
                    if re.match(r"^total", col, re.I):
                        continue
                    v = self._label_value(lines, i, j, cols, CUSTOMER_LABEL)
                    if v and re.search(r"[A-Za-z]{2}", v) and not re.search(r"\d{3,}", v):
                        res.set("customer_name", clean_text_value(v), 0.85, col if v in col else f"{col} / {v}")
        if res.values["supplier_name"] is None:
            customer = (res.values.get("customer_name") or "").lower()
            best: tuple[float, str] | None = None
            for ln in lines[:12]:
                first = _columns(ln)[0] if _columns(ln) else ln.strip()
                if len(first) < 3 or SKIP_TOP.search(first) or not re.search(r"[A-Za-z]{3}", first):
                    continue
                if CUSTOMER_LABEL.match(first) or first.lower() == customer:
                    continue
                if parse_date(first) or _amounts_in(first) and len(re.sub(r"[^A-Za-z]", "", first)) < 4:
                    continue
                score = 0.7 if COMPANY_HINT.search(first) else 0.5
                if best is None or score > best[0]:
                    best = (score, first)
                if score >= 0.7:
                    break
            if best:
                res.set("supplier_name", clean_text_value(best[1]), best[0], best[1])

    # ------------------------------------------------------------- amounts
    def _amounts(self, lines: list[str], res: ExtractionResult) -> None:
        found: dict[str, list[tuple[float, float, str]]] = {"subtotal": [], "tax": [], "total": []}
        for i, ln in enumerate(lines):
            cols = _columns(ln)
            segments = [ln]
            # "Subtotal 100.00    Tax 15.00" on one line -> evaluate label/value pairs separately
            if len(cols) >= 4 and len(cols) % 2 == 0:
                segments = [f"{cols[k]} {cols[k + 1]}" for k in range(0, len(cols), 2)]
            for seg in segments:
                amts = _amounts_in(seg)
                label_part = seg
                if amts:
                    label_part = seg[: seg.rfind(amts[-1][0])]
                elif i + 1 < len(lines):
                    nxt = _amounts_in(lines[i + 1])
                    if nxt and len(re.sub(r"[\d\s.,$€£¥₹৳()A-Z-]", "", lines[i + 1])) == 0:
                        amts = nxt
                if not amts or not re.search(r"[A-Za-z]", label_part):
                    continue
                raw, val = amts[-1]
                lbl = label_part.lower()
                if SUBTOTAL_LBL.search(lbl):
                    found["subtotal"].append((0.9, val, seg.strip()))
                elif TAX_LBL.search(lbl) and not TAX_EXCLUDE.search(lbl) and "total" not in lbl.replace("total tax", ""):
                    found["tax"].append((0.88, val, seg.strip()))
                elif TAX_LBL.search(lbl) and re.search(r"total\s+tax|tax\s+total", lbl):
                    found["tax"].append((0.88, val, seg.strip()))
                elif TOTAL_STRONG.search(lbl):
                    found["total"].append((0.92, val, seg.strip()))
                elif TOTAL_WEAK.search(lbl) and not re.search(r"\b(qty|quantity|items?|pages?|hours?)\b", lbl):
                    found["total"].append((0.75, val, seg.strip()))
        for name, cands in found.items():
            if not cands:
                continue
            if name == "total":
                strong = [c for c in cands if c[0] >= 0.9]
                pick = (strong or cands)[-1]  # last strong total = grand total at bottom
            else:
                pick = cands[-1] if name == "tax" else cands[0]
            res.set(name, pick[1], pick[0], pick[2])

    # ------------------------------------------------------------- currency
    def _currency(self, text: str, lines: list[str], res: ExtractionResult) -> None:
        m = re.search(r"\bcurrency\s*[:\-]?\s*([A-Z]{3})\b", text, re.I)
        if m and m.group(1).upper() in ISO_CURRENCIES:
            res.set("currency", m.group(1).upper(), 0.95, m.group(0))
            return
        ev = res.evidence.get("total", "")
        c = detect_currency(ev)
        if c:
            res.set("currency", c, 0.85, ev)
            return
        codes = re.findall(r"\b([A-Z]{3})\b", text)
        codes = [c for c in codes if c in ISO_CURRENCIES]
        if codes:
            best = max(set(codes), key=codes.count)
            res.set("currency", best, 0.75, best)
            return
        c = detect_currency(text)
        if c:
            res.set("currency", c, 0.6, c)

    # ------------------------------------------------------------- line items
    def _line_items(self, lines: list[str], res: ExtractionResult) -> None:
        start = None
        for i, ln in enumerate(lines):
            if ITEM_HEADER.search(ln) and ITEM_HEADER_NUM.search(ln) and not _amounts_in(ln):
                start = i + 1
                break
        if start is None:
            return
        items: list[LineItem] = []
        for ln in lines[start:]:
            low = ln.lower().strip()
            cols = _columns(ln)
            first = cols[0] if cols else low
            fl = first.lower()
            if (ITEMS_END.match(fl) or SUBTOTAL_LBL.match(fl) or TOTAL_STRONG.match(fl)
                    or re.match(r"^(sub[\s\-]?total|total|tax|vat|gst|amount due|net\s)", low)):
                break
            amts = _amounts_in(ln)
            text_part = ln
            if amts:
                # description = text before the first numeric column
                first_raw = amts[0][0]
                pos = ln.find(first_raw)
                text_part = ln[:pos]
            desc = clean_text_value(re.sub(r"^\s*\d{1,3}[.)]\s+", "", text_part))
            if not amts:
                if desc and items and len(desc) < 120:
                    items[-1].description = f"{items[-1].description or ''} {desc}".strip()
                continue
            nums = [v for _, v in amts]
            li = LineItem(description=desc)
            if len(nums) >= 3:
                li.quantity, li.unit_price, li.amount = nums[-3], nums[-2], nums[-1]
            elif len(nums) == 2:
                li.unit_price, li.amount = nums[-2], nums[-1]
                if li.unit_price and li.amount and li.unit_price > 0:
                    q = li.amount / li.unit_price
                    if abs(q - round(q)) < 1e-6 and round(q) >= 1:
                        li.quantity = float(round(q))
                        if li.quantity == 1:
                            pass
            else:
                li.amount = nums[-1]
            if li.description is None and li.amount is None:
                continue
            items.append(li)
            if len(items) > 500:
                break
        res.line_items = items
        if items:
            res.confidence["line_items"] = 0.75

    # ------------------------------------------------------------- consistency
    def _consistency_boost(self, res: ExtractionResult) -> None:
        v = res.values
        if v["subtotal"] is not None and v["tax"] is not None and v["total"] is not None:
            if amounts_close(v["subtotal"] + v["tax"], v["total"]):
                for f in ("subtotal", "tax", "total"):
                    res.confidence[f] = round(min(0.99, res.confidence.get(f, 0.5) + 0.05), 3)
        if res.line_items and v["subtotal"] is not None:
            s = sum(li.amount or 0 for li in res.line_items)
            if amounts_close(s, v["subtotal"]):
                res.confidence["line_items"] = 0.9
