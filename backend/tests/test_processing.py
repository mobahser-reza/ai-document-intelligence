"""Document processing: digital PDF, OCR (scanned PDF / images / TIFF), spreadsheets, failures."""
import pytest

from app.extraction.extractor import segment_pages
from app.extraction.normalize import normalize_name
from app.processing.ocr import estimate_skew, layout_lines, preprocess
from app.processing.parsers import CorruptedFileError, parse_image, parse_pdf
from app.processing.spreadsheet import map_headers, parse_spreadsheet


def test_digital_pdf_text(fixtures):
    path, inv = fixtures["digital_pdf"]
    pages = list(parse_pdf(path))
    assert len(pages) == 1 and pages[0].method == "digital"
    assert inv.invoice_number in pages[0].text
    assert inv.supplier_name in pages[0].text


def test_multi_page_pdf_segmentation(fixtures):
    path, invs = fixtures["batch_pdf"]
    pages = list(parse_pdf(path))
    segs = segment_pages([(p.page_number, p.text) for p in pages])
    assert len(segs) == len(invs)
    for seg, inv in zip(segs, invs):
        assert inv.invoice_number in seg.text


def test_scanned_pdf_uses_ocr(fixtures):
    path, inv = fixtures["scanned_pdf"]
    pages = list(parse_pdf(path))
    assert pages[0].method == "ocr"
    assert pages[0].confidence and pages[0].confidence > 0.8
    assert inv.invoice_number.replace("/", "") in pages[0].text.replace("/", "")


def test_image_ocr_png(fixtures):
    path, inv = fixtures["png"]
    pages = list(parse_image(path))
    assert len(pages) == 1 and pages[0].method == "ocr"
    assert inv.invoice_number.replace("/", "") in pages[0].text.replace("/", "")
    assert pages[0].confidence > 0.8


def test_multi_frame_tiff(fixtures):
    path, invs = fixtures["tiff"]
    pages = list(parse_image(path))
    assert len(pages) == 2
    for p, inv in zip(pages, invs):
        assert normalize_name(inv.customer_name).split()[0] in p.text.lower()


def test_ocr_preprocess_deskews():
    import cv2
    import numpy as np

    img = np.full((800, 1200), 255, np.uint8)
    for k in range(8):
        cv2.putText(img, "INVOICE TOTAL 1234.56 USD", (60, 100 + 80 * k), cv2.FONT_HERSHEY_SIMPLEX, 1.2, 0, 3)
    m = cv2.getRotationMatrix2D((600, 400), 5, 1.0)
    rotated = cv2.warpAffine(img, m, (1200, 800), borderValue=255)
    assert abs(estimate_skew(rotated)) > 3
    out, warnings = preprocess(rotated)
    assert any(w.startswith("deskewed") for w in warnings)
    assert abs(estimate_skew(out)) < 1.5


def test_layout_lines_preserves_columns():
    boxes = [[(0, 0), (50, 0), (50, 10), (0, 10)], [(200, 1), (250, 1), (250, 11), (200, 11)],
             [(0, 30), (40, 30), (40, 40), (0, 40)]]
    assert layout_lines(boxes, ["Subtotal", "100.00", "Tax"]) == "Subtotal    100.00\nTax"


def test_xlsx_multiple_sheets(fixtures):
    path, invs = fixtures["xlsx"]
    res = parse_spreadsheet(path, "xlsx")
    assert len(res.pages) == 2
    assert len(res.records) == len(invs)
    by_no = {r.values["invoice_number"]: r for r in res.records}
    for inv in invs:
        r = by_no[inv.invoice_number]
        assert r.values["total"] == inv.total
        assert r.values["invoice_date"] == inv.invoice_date
    # line-item sheet groups rows per invoice
    grouped = [r for r in res.records if r.line_items]
    assert grouped and all(len(r.line_items) >= 1 for r in grouped)


def test_xls_and_csv(fixtures):
    for key, ftype in (("xls", "xls"), ("csv", "csv")):
        path, invs = fixtures[key]
        res = parse_spreadsheet(path, ftype)
        assert [r.values["invoice_number"] for r in res.records] == [i.invoice_number for i in invs]
        assert [r.values["subtotal"] for r in res.records] == [i.subtotal for i in invs]


def test_header_mapping_synonyms():
    mp = map_headers(["Inv No", "Bill Date", "Vendor Name", "Client", "Net Amount", "VAT Amount", "Grand Total", "CCY"])
    assert set(mp) == {"invoice_number", "invoice_date", "supplier_name", "customer_name",
                       "subtotal", "tax", "total", "currency"}
    assert map_headers(["Invoice", "Amount"]) == {"invoice_number": 0, "total": 1}


def test_truncated_pdf_is_repaired_and_flagged(fixtures):
    pages = list(parse_pdf(fixtures["corrupt"]["truncated.pdf"]))
    assert pages and all("pdf_repaired_partial_content" in p.warnings for p in pages)


def test_unrecoverable_pdf(tmp_path):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"%PDF-1.4\n" + b"\x00garbage" * 50)
    with pytest.raises(CorruptedFileError):
        list(parse_pdf(bad))


@pytest.mark.parametrize("name,fn", [
    ("garbage.png", lambda p: list(parse_image(p))),
    ("fake.xlsx", lambda p: parse_spreadsheet(p, "xlsx")),
    ("empty.csv", lambda p: parse_spreadsheet(p, "csv")),
])
def test_corrupted_files_raise_clean_error(fixtures, name, fn):
    with pytest.raises(CorruptedFileError):
        fn(fixtures["corrupt"][name])
