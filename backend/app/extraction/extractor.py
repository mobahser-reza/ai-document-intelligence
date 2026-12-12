"""Hybrid extraction: rule-based + Claude, merged with agreement-based confidence."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from .llm import ClaudeExtractor, LLMUnavailable
from .normalize import amounts_close, normalize_invoice_number, normalize_name
from .rules import INV_NO_RE, INV_NO_RE2, RuleBasedExtractor
from .schema import HEADER_FIELDS, ExtractionResult

log = logging.getLogger(__name__)


def _agree(name: str, a, b) -> bool:
    if a is None or b is None:
        return False
    if name in ("subtotal", "tax", "total"):
        return amounts_close(a, b)
    if name == "invoice_number":
        return normalize_invoice_number(a) == normalize_invoice_number(b)
    if name in ("supplier_name", "customer_name"):
        na, nb = normalize_name(a) or "", normalize_name(b) or ""
        return na == nb or (len(na) > 3 and (na in nb or nb in na))
    return str(a).strip().lower() == str(b).strip().lower()


def merge(rules: ExtractionResult, llm: ExtractionResult) -> ExtractionResult:
    out = ExtractionResult(method="hybrid")
    out.notes = [*llm.notes, *[f"rules:{n}" for n in rules.notes]]
    for f in HEADER_FIELDS:
        rv, lv = rules.values.get(f), llm.values.get(f)
        rc, lc = rules.confidence.get(f, 0.0), llm.confidence.get(f, 0.0)
        if lv is not None and rv is not None:
            if _agree(f, rv, lv):
                out.set(f, lv, min(0.99, max(rc, lc) + 0.05), llm.evidence.get(f) or rules.evidence.get(f))
            else:
                # disagreement -> keep the LLM reading but force human review via low confidence
                out.set(f, lv, min(lc, 0.55), llm.evidence.get(f))
                out.notes.append(f"conflict_{f}: rules={rv!r} llm={lv!r}")
        elif lv is not None:
            out.set(f, lv, lc, llm.evidence.get(f))
        elif rv is not None:
            out.set(f, rv, min(rc, 0.8), rules.evidence.get(f))
    out.line_items = llm.line_items or rules.line_items
    if out.line_items:
        out.confidence["line_items"] = (
            llm.confidence.get("line_items", 0.8) if llm.line_items else rules.confidence.get("line_items", 0.6)
        )
    return out


class HybridExtractor:
    def __init__(self, llm: ClaudeExtractor | None = None, use_llm: bool | None = None):
        self.rules = RuleBasedExtractor()
        self.llm = llm or ClaudeExtractor()
        self.use_llm = use_llm

    def extract(self, text: str) -> ExtractionResult:
        rules_res = self.rules.extract(text)
        use_llm = self.use_llm if self.use_llm is not None else ClaudeExtractor.enabled()
        if not use_llm or not text.strip():
            return rules_res
        try:
            llm_res = self.llm.extract(text)
        except LLMUnavailable as exc:
            log.warning("LLM extraction unavailable, using rules: %s", exc)
            rules_res.notes.append(f"llm_unavailable: {exc}")
            return rules_res
        except Exception as exc:  # never let the LLM path crash processing
            log.exception("LLM extraction failed")
            rules_res.notes.append(f"llm_error: {type(exc).__name__}")
            return rules_res
        return merge(rules_res, llm_res)


# ------------------------------------------------------------------ segmentation
PAGE_ONE = re.compile(r"\bpage\s*1\s*(?:of|/)\s*\d+\b", re.I)


@dataclass
class Segment:
    page_start: int
    page_end: int
    text: str


def _page_invoice_number(text: str) -> str | None:
    head = "\n".join(text.splitlines()[:40])
    for rx in (INV_NO_RE, INV_NO_RE2):
        m = rx.search(head)
        if m and re.search(r"\d", m.group("val")):
            return normalize_invoice_number(m.group("val"))
    return None


def segment_pages(pages: list[tuple[int, str]]) -> list[Segment]:
    """Split a multi-page document into invoices.

    A new invoice starts on a page that shows a *different* invoice number than the current
    segment, or that says "Page 1 of N". Pages without markers belong to the current invoice.
    """
    segments: list[Segment] = []
    cur_no: str | None = None
    cur_pages: list[tuple[int, str]] = []
    for num, text in pages:
        inv = _page_invoice_number(text)
        starts_new = bool(cur_pages) and (
            (inv is not None and cur_no is not None and inv != cur_no) or (PAGE_ONE.search(text) is not None)
        )
        if starts_new:
            segments.append(Segment(cur_pages[0][0], cur_pages[-1][0], "\n".join(t for _, t in cur_pages)))
            cur_pages, cur_no = [], None
        cur_pages.append((num, text))
        if inv and cur_no is None:
            cur_no = inv
    if cur_pages:
        segments.append(Segment(cur_pages[0][0], cur_pages[-1][0], "\n".join(t for _, t in cur_pages)))
    return segments
