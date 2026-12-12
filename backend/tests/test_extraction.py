"""AI / rule-based extraction, grounding (anti-hallucination) and hybrid merge."""
import json
from types import SimpleNamespace

import pytest

from app.extraction.extractor import HybridExtractor, merge
from app.extraction.llm import ClaudeExtractor, LLMUnavailable, ground_llm_output
from app.extraction.normalize import normalize_name
from app.extraction.rules import RuleBasedExtractor
from app.processing.parsers import parse_pdf

TEXT = """Northwind Office Supplies Ltd
12 Harbor Road, Springfield
TAX INVOICE
Invoice No: NW-2024-0042        Invoice Date: 14/03/2024
Bill To:    Contoso Fabrication Inc
Due Date: 13/04/2024
Description          Qty    Unit Price     Amount
A4 Paper Box          10       25.00       250.00
Ink Cartridge Black    4       42.50       170.00
Subtotal                                   420.00
VAT (15%)                                   63.00
Grand Total                         USD    483.00
"""


def test_rules_extract_all_fields():
    r = RuleBasedExtractor().extract(TEXT)
    v = r.values
    assert v["invoice_number"] == "NW-2024-0042"
    assert v["invoice_date"] == "2024-03-14"  # not the due date
    assert v["supplier_name"] == "Northwind Office Supplies Ltd"
    assert v["customer_name"] == "Contoso Fabrication Inc"
    assert (v["subtotal"], v["tax"], v["total"]) == (420.0, 63.0, 483.0)
    assert v["currency"] == "USD"
    assert [li.amount for li in r.line_items] == [250.0, 170.0]
    assert r.line_items[0].quantity == 10 and r.line_items[0].unit_price == 25.0
    assert all(f in r.evidence for f in ("invoice_number", "total"))


def test_rules_missing_values_are_none_not_invented():
    r = RuleBasedExtractor().extract("ACME Widgets\nSubtotal 100.00\nTax 10.00\n")
    assert r.values["total"] is None          # never computed from subtotal + tax
    assert r.values["invoice_number"] is None
    assert r.values["invoice_date"] is None
    assert r.values["currency"] is None


def test_rules_on_generated_pdfs(fixtures):
    path, inv = fixtures["digital_pdf"]
    text = "\n".join(p.text for p in parse_pdf(path))
    r = RuleBasedExtractor().extract(text)
    assert r.values["invoice_number"] == inv.invoice_number
    assert r.values["invoice_date"] == inv.invoice_date
    assert normalize_name(r.values["supplier_name"]) == normalize_name(inv.supplier_name)
    assert r.values["total"] == inv.total
    assert len(r.line_items) == len(inv.line_items)


def _llm_payload(**over):
    f = lambda v, e=None, c=0.95: {"value": v, "evidence": e or v, "confidence": c}  # noqa: E731
    data = {
        "invoice_number": f("NW-2024-0042", "Invoice No: NW-2024-0042"),
        "invoice_date": {"value": "14/03/2024", "iso": "2024-03-14", "evidence": "Invoice Date: 14/03/2024",
                         "confidence": 0.9},
        "supplier_name": f("Northwind Office Supplies Ltd"),
        "customer_name": f("Contoso Fabrication Inc"),
        "subtotal": f("420.00"), "tax": f("63.00"), "total": f("483.00"), "currency": f("USD"),
        "line_items": [{"description": "A4 Paper Box", "quantity": "10", "unit_price": "25.00", "amount": "250.00"},
                       {"description": "Ink Cartridge Black", "quantity": "4", "unit_price": "42.50", "amount": "170.00"}],
        "notes": [],
    }
    data.update(over)
    return data


def test_grounding_discards_hallucinated_values():
    data = _llm_payload(
        total={"value": "999.99", "evidence": "Total 999.99", "confidence": 0.9},          # not in text
        customer_name={"value": "Imaginary Buyer GmbH", "evidence": None, "confidence": 0.8},
        invoice_number={"value": "INV-77", "evidence": "Invoice INV-77", "confidence": 0.99},
    )
    r = ground_llm_output(data, TEXT)
    assert r.values["total"] is None
    assert r.values["customer_name"] is None
    assert r.values["invoice_number"] is None
    assert "discarded_ungrounded_total" in r.notes
    assert r.values["subtotal"] == 420.0  # grounded values kept


class _FakeMessages:
    def __init__(self, payload=None, exc=None, stop_reason="end_turn"):
        self.payload, self.exc, self.stop_reason, self.calls = payload, exc, stop_reason, []

    def create(self, **kw):
        self.calls.append(kw)
        if self.exc:
            raise self.exc
        return SimpleNamespace(stop_reason=self.stop_reason,
                               content=[SimpleNamespace(type="text", text=json.dumps(self.payload))])


def _fake_client(**kw):
    msgs = _FakeMessages(**kw)
    return SimpleNamespace(beta=SimpleNamespace(messages=msgs)), msgs


def test_claude_extractor_request_shape_and_parsing():
    client, msgs = _fake_client(payload=_llm_payload())
    r = ClaudeExtractor(client=client).extract(TEXT)
    call = msgs.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert call["thinking"] == {"type": "adaptive"}
    assert "<document>" in call["messages"][0]["content"]
    assert r.values["total"] == 483.0 and r.values["invoice_date"] == "2024-03-14"
    assert len(r.line_items) == 2


def test_claude_refusal_raises_unavailable():
    client, _ = _fake_client(payload=_llm_payload(), stop_reason="refusal")
    with pytest.raises(LLMUnavailable):
        ClaudeExtractor(client=client).extract(TEXT)


def test_hybrid_falls_back_to_rules_when_llm_fails():
    client, _ = _fake_client(exc=LLMUnavailable("down"))
    r = HybridExtractor(llm=ClaudeExtractor(client=client), use_llm=True).extract(TEXT)
    assert r.method == "rules"
    assert r.values["total"] == 483.0
    assert any("llm_unavailable" in n for n in r.notes)


def test_hybrid_agreement_and_conflict():
    client, _ = _fake_client(payload=_llm_payload(tax={"value": "62.00", "evidence": "62.00", "confidence": 0.9}))
    text = TEXT + "\nNote: freight 62.00 included\n"
    r = HybridExtractor(llm=ClaudeExtractor(client=client), use_llm=True).extract(text)
    assert r.method == "hybrid"
    assert r.confidence["total"] >= 0.95            # both agree -> boosted
    assert r.values["tax"] == 62.0 and r.confidence["tax"] <= 0.55  # disagree -> flagged for review
    assert any(n.startswith("conflict_tax") for n in r.notes)


def test_merge_keeps_rules_value_when_llm_missing():
    rules = RuleBasedExtractor().extract(TEXT)
    llm = ground_llm_output(_llm_payload(currency={"value": None, "evidence": None, "confidence": 0.0}), TEXT)
    m = merge(rules, llm)
    assert m.values["currency"] == "USD"
    assert m.confidence["currency"] <= 0.8


def test_supplier_with_co_suffix_gets_company_confidence():
    r = RuleBasedExtractor().extract("HARBORVIEW PRINTING CO.\nBill No. 12345\nTotal Amount 10.00\n")
    assert r.values["supplier_name"] == "HARBORVIEW PRINTING CO."
    assert r.confidence["supplier_name"] >= 0.7
