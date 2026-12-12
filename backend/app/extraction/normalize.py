"""Normalisation helpers: amounts, dates, currencies, invoice numbers, names."""
from __future__ import annotations

import re
from datetime import date, datetime

ISO_CURRENCIES = {
    "USD", "EUR", "GBP", "JPY", "CNY", "INR", "AUD", "CAD", "CHF", "SEK", "NOK", "DKK", "PLN",
    "CZK", "HUF", "RON", "BGN", "TRY", "RUB", "BRL", "MXN", "ZAR", "SGD", "HKD", "NZD", "KRW",
    "AED", "SAR", "QAR", "KWD", "BHD", "OMR", "EGP", "PKR", "BDT", "LKR", "NPR", "THB", "MYR",
    "IDR", "PHP", "VND", "NGN", "KES", "ILS", "ARS", "CLP", "COP", "PEN", "TWD",
}
SYMBOL_TO_CCY = {
    "$": "USD", "US$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY", "₹": "INR", "৳": "BDT",
    "A$": "AUD", "C$": "CAD", "S$": "SGD", "HK$": "HKD", "R$": "BRL", "₩": "KRW", "₺": "TRY",
    "Rs": "INR", "Rs.": "INR", "Tk": "BDT", "CHF": "CHF", "zł": "PLN", "₱": "PHP", "₦": "NGN",
}
WORD_TO_CCY = {"dollar": "USD", "dollars": "USD", "euro": "EUR", "euros": "EUR", "pound": "GBP",
               "pounds": "GBP", "rupee": "INR", "rupees": "INR", "taka": "BDT", "yen": "JPY"}

_AMOUNT_RE = re.compile(r"[-(]?\s*\d[\d.,'  ]*\d|[-(]?\d")


def parse_amount(value) -> float | None:
    """Parse '1,234.56', '1.234,56', '(1 234.00)', '$ 99', 'USD 1,000' ... into a float.

    Returns None when no unambiguous number is present (never guesses).
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if value != value:  # NaN
            return None
        return round(float(value), 4)
    s = str(value).strip()
    if not s:
        return None
    negative = s.startswith("(") and s.endswith(")") or s.startswith("-") or s.endswith("-")
    s = re.sub(r"[A-Za-z$€£¥₹৳₩₺₱₦]", "", s).strip().strip("()").strip("-").strip()
    s = s.replace(" ", " ").replace("'", "").replace(" ", "")
    if not s or not re.fullmatch(r"[\d.,]+", s):
        return None
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):  # 1.234,56 (EU)
            s = s.replace(".", "").replace(",", ".")
        else:  # 1,234.56
            s = s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        if len(parts) == 2 and len(parts[1]) in (1, 2):  # 12,5 / 1234,56 -> decimal comma
            s = s.replace(",", ".")
        elif all(len(p) == 3 for p in parts[1:]):  # 1,234,567 thousands
            s = s.replace(",", "")
        else:
            return None
    elif s.count(".") > 1:
        parts = s.split(".")
        if all(len(p) == 3 for p in parts[1:]):  # 1.234.567
            s = s.replace(".", "")
        else:
            return None
    try:
        v = float(s)
    except ValueError:
        return None
    return round(-v if negative else v, 4)


MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}

_DATE_PATTERNS = [
    (re.compile(r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b"), "ymd"),
    (re.compile(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})\b"), "dmy_or_mdy"),
    (re.compile(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{2})\b"), "dmy_or_mdy_short"),
    (re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?[\s\-.]+([A-Za-z]{3,9})\.?[\s\-.,]+(\d{4})\b"), "d_mon_y"),
    (re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b"), "mon_d_y"),
]


def _mk(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def parse_date(value, prefer_dayfirst: bool = True) -> str | None:
    """Return ISO yyyy-mm-dd or None. Ambiguous numeric dates use `prefer_dayfirst`."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    s = str(value).strip()
    if not s:
        return None
    for rx, kind in _DATE_PATTERNS:
        m = rx.search(s)
        if not m:
            continue
        a, b, c = m.groups()
        d = None
        if kind == "ymd":
            d = _mk(int(a), int(b), int(c))
        elif kind.startswith("dmy_or_mdy"):
            y = int(c)
            if kind.endswith("short"):
                y += 2000 if y < 70 else 1900
            x, z = int(a), int(b)
            if x > 12:
                d = _mk(y, z, x)
            elif z > 12:
                d = _mk(y, x, z)
            else:
                d = _mk(y, z, x) if prefer_dayfirst else _mk(y, x, z)
        elif kind == "d_mon_y":
            mon = MONTHS.get(b[:3].lower())
            d = _mk(int(c), mon, int(a)) if mon else None
        elif kind == "mon_d_y":
            mon = MONTHS.get(a[:3].lower())
            d = _mk(int(c), mon, int(b)) if mon else None
        if d:
            return d.isoformat()
    return None


def detect_currency(text: str | None) -> str | None:
    if not text:
        return None
    for code in re.findall(r"\b([A-Z]{3})\b", text):
        if code in ISO_CURRENCIES:
            return code
    for sym in sorted(SYMBOL_TO_CCY, key=len, reverse=True):
        if sym in ("Rs", "Tk", "CHF"):
            if re.search(rf"\b{re.escape(sym)}\b", text):
                return SYMBOL_TO_CCY[sym]
        elif sym in text:
            return SYMBOL_TO_CCY[sym]
    low = text.lower()
    for w, c in WORD_TO_CCY.items():
        if re.search(rf"\b{w}\b", low):
            return c
    return None


def normalize_currency(value) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    if s.upper() in ISO_CURRENCIES:
        return s.upper()
    return detect_currency(s)


def normalize_invoice_number(value: str | None) -> str | None:
    if not value:
        return None
    s = re.sub(r"[^A-Za-z0-9]", "", str(value)).upper()
    s = s.lstrip("0") or s
    return s or None


def normalize_name(value: str | None) -> str | None:
    if not value:
        return None
    s = str(value).lower()
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = re.sub(r"\b(inc|ltd|llc|limited|gmbh|co|corp|corporation|company|plc|pvt|private|sa|ag|bv)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip() or None


def clean_text_value(value) -> str | None:
    if value is None:
        return None
    s = re.sub(r"\s+", " ", str(value)).strip(" :-\t")
    return s or None


def amounts_close(a: float | None, b: float | None, abs_tol: float = 0.011, rel_tol: float = 0.0) -> bool:
    if a is None or b is None:
        return False
    return abs(a - b) <= max(abs_tol, rel_tol * max(abs(a), abs(b)))
