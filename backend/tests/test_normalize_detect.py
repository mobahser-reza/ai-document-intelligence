import pytest

from app.extraction.normalize import (
    amounts_close,
    detect_currency,
    normalize_invoice_number,
    normalize_name,
    parse_amount,
    parse_date,
)
from app.processing.detect import UnsupportedFileError, sniff


@pytest.mark.parametrize("raw,expected", [
    ("1,234.56", 1234.56), ("1.234,56", 1234.56), ("$ 99", 99.0), ("USD 1,000.00", 1000.0),
    ("(250.00)", -250.0), ("-12.5", -12.5), ("1 234,50", 1234.5), ("12,5", 12.5), ("1,234,567", 1234567.0),
    ("€1.234.567", 1234567.0), (42, 42.0), (3.14159, 3.1416),
])
def test_parse_amount(raw, expected):
    assert parse_amount(raw) == expected


@pytest.mark.parametrize("raw", [None, "", "abc", "12,34,5", "1.2.3", float("nan"), True])
def test_parse_amount_rejects_ambiguous(raw):
    assert parse_amount(raw) is None


@pytest.mark.parametrize("raw,expected", [
    ("2024-03-14", "2024-03-14"), ("14/03/2024", "2024-03-14"), ("03/14/2024", "2024-03-14"),
    ("14 March 2024", "2024-03-14"), ("Mar 14, 2024", "2024-03-14"), ("Invoice Date: 5.1.2024", "2024-01-05"),
    ("14-03-24", "2024-03-14"), ("31/02/2024", None), ("no date here", None),
])
def test_parse_date(raw, expected):
    assert parse_date(raw) == expected


def test_parse_date_ambiguous_uses_preference():
    assert parse_date("03/04/2024", prefer_dayfirst=True) == "2024-04-03"
    assert parse_date("03/04/2024", prefer_dayfirst=False) == "2024-03-04"


@pytest.mark.parametrize("text,ccy", [
    ("Total USD 100", "USD"), ("Grand total € 50", "EUR"), ("£12.00", "GBP"), ("Rs. 500", "INR"),
    ("amount in euros", "EUR"), ("no currency", None),
])
def test_detect_currency(text, ccy):
    assert detect_currency(text) == ccy


def test_normalizers():
    assert normalize_invoice_number("INV-000123") == normalize_invoice_number("inv 000123")
    assert normalize_name("Bluepeak Office Supplies Ltd.") == normalize_name("BLUEPEAK OFFICE SUPPLIES LIMITED")
    assert amounts_close(100.0, 100.01)
    assert not amounts_close(100.0, 101.0)


def test_sniff_accepts_matching_types():
    assert sniff(b"%PDF-1.7 ...", ".pdf").file_type == "pdf"
    assert sniff(b"\x89PNG\r\n\x1a\nxxxx", ".png").subtype == "png"
    assert sniff(b"\xff\xd8\xff\xe0xxxx", ".jpeg").file_type == "image"
    assert sniff(b"II*\x00xxxx", ".tif").subtype == "tiff"
    assert sniff(b"PK\x03\x04xxxx", ".xlsx").file_type == "xlsx"
    assert sniff(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", ".xls").file_type == "xls"
    assert sniff(b"a,b,c\n1,2,3", ".csv").file_type == "csv"


@pytest.mark.parametrize("head,ext", [
    (b"MZ\x90\x00", ".exe"),            # extension not allowed
    (b"%PDF-1.4", ".png"),              # content/extension mismatch
    (b"\x00\x01\x02garbage", ".pdf"),   # unknown content
    (b"\x00\x00binary", ".csv"),        # binary data in csv
])
def test_sniff_rejects(head, ext):
    with pytest.raises(UnsupportedFileError):
        sniff(head, ext)
