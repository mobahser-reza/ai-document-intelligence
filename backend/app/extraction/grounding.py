"""Anti-hallucination guard: a value is kept only if it can be found in the source text."""
from __future__ import annotations

import re

from .normalize import parse_amount, parse_date

_WS = re.compile(r"\s+")


def _norm(s: str) -> str:
    return _WS.sub(" ", s).strip().lower()


def _squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


class Grounder:
    def __init__(self, text: str):
        self.text = text or ""
        self.norm = _norm(self.text)
        self.squashed = _squash(self.text)
        self._amounts: set[float] | None = None
        self._dates: set[str] | None = None

    @property
    def amounts(self) -> set[float]:
        if self._amounts is None:
            vals = set()
            for tok in re.findall(r"\(?-?\d[\d.,'  ]*\d\)?|\d", self.text):
                v = parse_amount(tok)
                if v is not None:
                    vals.add(round(abs(v), 2))
                # tokens such as "1 250.00 15.00" glued by spaces: also try each piece
                for piece in tok.split():
                    pv = parse_amount(piece)
                    if pv is not None:
                        vals.add(round(abs(pv), 2))
            self._amounts = vals
        return self._amounts

    @property
    def dates(self) -> set[str]:
        if self._dates is None:
            found = set()
            pats = [
                r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}",
                r"\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}",
                r"\d{1,2}(?:st|nd|rd|th)?[\s\-.]+[A-Za-z]{3,9}\.?[\s\-.,]+\d{4}",
                r"[A-Za-z]{3,9}\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}",
            ]
            for p in pats:
                for m in re.findall(p, self.text):
                    for dayfirst in (True, False):
                        d = parse_date(m, prefer_dayfirst=dayfirst)
                        if d:
                            found.add(d)
            self._dates = found
        return self._dates

    def has_text(self, value: str | None, min_ratio: float = 1.0) -> bool:
        if not value:
            return False
        v = _norm(value)
        if v in self.norm:
            return True
        sq = _squash(value)
        if sq and sq in self.squashed:
            return True
        if min_ratio < 1.0:
            # tolerate OCR noise: most tokens of the value appear in the text
            toks = [t for t in re.findall(r"[a-z0-9]+", v) if len(t) > 1]
            if toks:
                hit = sum(1 for t in toks if t in self.norm)
                return hit / len(toks) >= min_ratio
        return False

    def has_amount(self, value: float | None) -> bool:
        if value is None:
            return False
        return round(abs(value), 2) in self.amounts

    def has_date(self, iso: str | None) -> bool:
        return bool(iso) and iso in self.dates
