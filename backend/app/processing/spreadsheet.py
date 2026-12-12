"""XLSX / XLS / CSV parsing.

Two layouts are handled:
* Tabular invoice registers: one row per invoice (or one row per line item, grouped by
  invoice number). Columns are mapped by header synonyms -> structured records directly.
* Form-style sheets (an invoice laid out in cells): rendered to text and passed to the
  text extractor by the pipeline.
"""
from __future__ import annotations

import csv
import io
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from ..config import get_settings
from ..extraction.normalize import (
    clean_text_value,
    normalize_currency,
    normalize_invoice_number,
    parse_amount,
    parse_date,
)
from ..extraction.schema import ExtractionResult, LineItem
from .detect import check_zip_bomb
from .parsers import CorruptedFileError, PageText

log = logging.getLogger(__name__)

SYNONYMS: dict[str, list[str]] = {
    "invoice_number": ["invoice number", "invoice no", "invoice #", "inv no", "inv number", "invoice id",
                       "invoice", "bill no", "bill number", "document number", "doc no", "reference", "ref no"],
    "invoice_date": ["invoice date", "inv date", "date", "bill date", "document date", "issue date", "issued"],
    "supplier_name": ["supplier", "supplier name", "vendor", "vendor name", "seller", "from", "issuer", "payee"],
    "customer_name": ["customer", "customer name", "client", "client name", "buyer", "bill to", "billed to",
                      "sold to"],
    "subtotal": ["subtotal", "sub total", "sub-total", "net amount", "net", "net total", "amount before tax",
                 "taxable amount", "amount excl tax"],
    "tax": ["tax", "vat", "gst", "tax amount", "vat amount", "gst amount", "sales tax", "total tax"],
    "total": ["total", "grand total", "total amount", "amount due", "invoice total", "gross amount", "gross",
              "total incl tax", "amount payable", "invoice amount"],
    "currency": ["currency", "ccy", "cur", "curr"],
    "li_description": ["description", "item", "item description", "product", "service", "particulars", "details"],
    "li_quantity": ["quantity", "qty", "units", "hours"],
    "li_unit_price": ["unit price", "price", "rate", "unit cost", "price per unit"],
    "li_amount": ["line total", "line amount", "amount", "line value", "extended price", "ext price"],
}
_INVOICE_LEVEL = ("invoice_number", "invoice_date", "supplier_name", "customer_name",
                  "subtotal", "tax", "total", "currency")


def _canon(s) -> str:
    return re.sub(r"[^a-z0-9#]+", " ", str(s).lower()).strip()


def map_headers(headers: list) -> dict[str, int]:
    """Map canonical field -> column index. Exact synonym match beats partial match."""
    mapping: dict[str, int] = {}
    canon = [_canon(h) for h in headers]
    for exact in (True, False):
        for fld, syns in SYNONYMS.items():
            if fld in mapping:
                continue
            for idx, h in enumerate(canon):
                if not h or idx in mapping.values():
                    continue
                if exact and h in syns:
                    mapping[fld] = idx
                    break
                if not exact and any(re.search(rf"\b{re.escape(s)}\b", h) for s in syns if len(s) > 3):
                    mapping[fld] = idx
                    break
    # "amount" is ambiguous: line amount only when line-item columns exist, otherwise invoice total
    if "li_amount" in mapping and "total" not in mapping and not (
        {"li_quantity", "li_unit_price", "li_description"} & mapping.keys()
    ):
        mapping["total"] = mapping.pop("li_amount")
    return mapping


@dataclass
class SpreadsheetResult:
    pages: list[PageText] = field(default_factory=list)
    records: list[ExtractionResult] = field(default_factory=list)
    form_sheets: list[int] = field(default_factory=list)  # page numbers to run text extraction on


def _read_frames(path: Path, file_type: str) -> dict[str, pd.DataFrame]:
    s = get_settings()
    try:
        if file_type == "xlsx":
            check_zip_bomb(path, s.max_xlsx_uncompressed_mb * 1024 * 1024)
            # openpyxl in read-only + data_only mode: cached values, formulas are never evaluated
            return pd.read_excel(path, sheet_name=None, header=None, dtype=object, engine="openpyxl")
        if file_type == "xls":
            return pd.read_excel(path, sheet_name=None, header=None, dtype=object, engine="xlrd")
        if file_type == "csv":
            raw = path.read_bytes()
            text = None
            for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
                try:
                    text = raw.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            if text is None or not text.strip():
                raise CorruptedFileError("CSV is empty or not decodable")
            sample = text[:20000]
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
                sep = dialect.delimiter
            except csv.Error:
                sep = ","
            df = pd.read_csv(io.StringIO(text), sep=sep, header=None, dtype=object,
                             keep_default_na=False, on_bad_lines="warn", engine="python")
            return {"csv": df}
    except CorruptedFileError:
        raise
    except Exception as exc:
        raise CorruptedFileError(f"Spreadsheet cannot be read ({type(exc).__name__})") from exc
    raise CorruptedFileError(f"Unsupported spreadsheet type {file_type}")


def _clean_df(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df = df.map(lambda v: None if v is None or (isinstance(v, float) and v != v) or (isinstance(v, str) and not v.strip()) else v)
    df = df.dropna(how="all").dropna(axis=1, how="all")
    return df.reset_index(drop=True)


def _find_header_row(df: pd.DataFrame) -> tuple[int, dict[str, int]] | None:
    best = None
    for r in range(min(len(df), 25)):
        row = [v for v in df.iloc[r].tolist()]
        if sum(1 for v in row if isinstance(v, str)) < 2:
            continue
        mp = map_headers(row)
        inv_level = [k for k in mp if k in _INVOICE_LEVEL]
        score = len(mp)
        if len(inv_level) >= 2 and (best is None or score > best[2]):
            best = (r, mp, score)
    return (best[0], best[1]) if best else None


def _sheet_text(name: str, df: pd.DataFrame, max_rows: int = 5000) -> str:
    lines = [f"[Sheet: {name}]"]
    for _, row in df.head(max_rows).iterrows():
        cells = ["" if v is None else str(v).strip() for v in row.tolist()]
        if any(cells):
            lines.append("    ".join(c for c in cells if c))
    if len(df) > max_rows:
        lines.append(f"... {len(df) - max_rows} more rows")
    return "\n".join(lines)


def _records_from_table(sheet: str, df: pd.DataFrame, header_row: int, mp: dict[str, int]) -> list[ExtractionResult]:
    data = df.iloc[header_row + 1:]
    has_items = {"li_description", "li_amount"} & mp.keys() or {"li_quantity", "li_unit_price"} <= mp.keys()
    groups: dict[str, list[tuple[int, list]]] = {}
    order: list[str] = []
    for ridx, row in data.iterrows():
        vals = row.tolist()

        def g(f):
            i = mp.get(f)
            return vals[i] if i is not None and i < len(vals) else None

        inv = clean_text_value(g("invoice_number"))
        # skip totals / footer rows of the register
        first_text = " ".join(str(v) for v in vals if isinstance(v, str)).lower()
        if not inv and re.search(r"\b(total|sum|grand total)\b", first_text) and not has_items:
            continue
        if not inv and not has_items:
            if all(v is None for v in vals):
                continue
            key = f"__row{ridx}"
        else:
            key = normalize_invoice_number(inv) if inv else (order[-1] if order else f"__row{ridx}")
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append((int(ridx), vals))

    out: list[ExtractionResult] = []
    for key in order:
        rows = groups[key]
        res = ExtractionResult(method="spreadsheet")
        excel_row = lambda r: r + 1  # noqa: E731  (1-based for humans; header offsets vary)
        res.source_ref = f"{sheet}!rows {excel_row(rows[0][0])}-{excel_row(rows[-1][0])}"

        def first(f):
            i = mp.get(f)
            if i is None:
                return None
            for _, vals in rows:
                if i < len(vals) and vals[i] is not None:
                    return vals[i]
            return None

        conv = {
            "invoice_number": lambda v: clean_text_value(v),
            "invoice_date": lambda v: parse_date(v),
            "supplier_name": clean_text_value,
            "customer_name": clean_text_value,
            "subtotal": parse_amount,
            "tax": parse_amount,
            "total": parse_amount,
            "currency": normalize_currency,
        }
        for f, fn in conv.items():
            raw = first(f)
            if raw is None:
                continue
            v = fn(raw)
            if isinstance(v, str) and f == "invoice_number" and isinstance(raw, float) and raw.is_integer():
                v = str(int(raw))
            if v is None:
                res.notes.append(f"unparseable_{f}: {raw!r}")
                continue
            res.set(f, v, 0.98, f"{sheet}: {raw}")
        if has_items:
            for _, vals in rows:
                def gi(f):
                    i = mp.get(f)
                    return vals[i] if i is not None and i < len(vals) else None

                li = LineItem(
                    description=clean_text_value(gi("li_description")),
                    quantity=parse_amount(gi("li_quantity")),
                    unit_price=parse_amount(gi("li_unit_price")),
                    amount=parse_amount(gi("li_amount")),
                )
                if li.description or li.amount is not None:
                    res.line_items.append(li)
            if res.line_items:
                res.confidence["line_items"] = 0.98
        if any(v is not None for v in res.values.values()):
            out.append(res)
    return out


def parse_spreadsheet(path: Path, file_type: str) -> SpreadsheetResult:
    frames = _read_frames(path, file_type)
    if not frames:
        raise CorruptedFileError("Workbook contains no sheets")
    result = SpreadsheetResult()
    for page_no, (name, raw_df) in enumerate(frames.items(), start=1):
        df = _clean_df(raw_df)
        text = _sheet_text(str(name), df) if len(df) else f"[Sheet: {name}] (empty)"
        warnings = [] if len(df) else ["empty_sheet"]
        result.pages.append(PageText(page_no, text, "spreadsheet", 1.0, warnings, sheet_name=str(name)))
        if not len(df):
            continue
        hdr = _find_header_row(df)
        if hdr:
            recs = _records_from_table(str(name), df, *hdr)
            for r in recs:
                r.page_start = r.page_end = page_no
            if recs:
                result.records.extend(recs)
                continue
        if re.search(r"\b(invoice|total|amount due|bill to)\b", text, re.I):
            result.form_sheets.append(page_no)
    return result
