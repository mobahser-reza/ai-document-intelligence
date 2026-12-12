"""Synthetic labeled invoice generator (fictitious companies) for tests and evaluation.

Every generated file comes with ground truth. Layout/label vocabulary varies across templates
so the extractors are not evaluated on a single fixed format.
"""
from __future__ import annotations

import io
import json
import random
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path

import fitz  # PyMuPDF
import numpy as np
from PIL import Image, ImageFilter

SUPPLIERS = [
    "Bluepeak Office Supplies Ltd", "Orchid Lane Trading LLC", "Granite Ridge Logistics Inc",
    "Silverfern Consulting Group", "Northgate Industrial Supplies", "Copperleaf Catering Services",
    "Harborview Printing Co.", "Quillstone Software Solutions", "Redwood Facility Services Ltd",
    "Amberline Electrical Systems", "Kestrel Freight Partners", "Lumen Grove Technologies",
]
CUSTOMERS = [
    "Maplecrest Holdings", "Tidewater Manufacturing Inc", "Brightwell Retail Group",
    "Pinehurst Medical Centre", "Oakfield Engineering Ltd", "Starling Hospitality LLC",
    "Westbrook Analytics", "Cobalt Bay Construction", "Ivory Coast Foods Ltd", "Summit Ridge Academy",
]
ITEMS = [
    ("A4 Copy Paper (box)", 18, 45), ("Toner Cartridge Black", 55, 140), ("Desk Chair Ergonomic", 120, 380),
    ("Consulting hours", 60, 180), ("Freight charge", 25, 400), ("Network switch 24-port", 150, 520),
    ("Catering - lunch buffet", 8, 22), ("Printing brochures", 0.3, 1.2), ("Maintenance visit", 75, 250),
    ("Software license (annual)", 200, 1500), ("LED panel light", 18, 60), ("Cleaning service", 90, 300),
    ("USB-C docking station", 85, 210), ("Safety helmets", 12, 35), ("Cloud storage 1TB", 6, 15),
]
CURRENCIES = ["USD", "EUR", "GBP", "USD", "USD", "INR", "AUD"]


@dataclass
class TruthInvoice:
    invoice_number: str
    invoice_date: str
    supplier_name: str
    customer_name: str
    subtotal: float
    tax: float
    total: float
    currency: str
    line_items: list[dict] = field(default_factory=list)
    injected_error: str | None = None

    def to_dict(self):
        return asdict(self)


def make_invoice(rng: random.Random, inject_error: str | None = None) -> TruthInvoice:
    n_items = rng.randint(1, 6)
    items = []
    for desc, lo, hi in rng.sample(ITEMS, n_items):
        qty = rng.choice([1, 1, 2, 3, 4, 5, 10, 12, 20])
        price = round(rng.uniform(lo, hi), 2)
        items.append({"description": desc, "quantity": float(qty), "unit_price": price,
                      "amount": round(qty * price, 2)})
    subtotal = round(sum(i["amount"] for i in items), 2)
    rate = rng.choice([0.05, 0.07, 0.1, 0.15, 0.2, 0.0825])
    tax = round(subtotal * rate, 2)
    total = round(subtotal + tax, 2)
    if inject_error == "total_mismatch":
        total = round(total + rng.choice([10, 25.5, 100, 0.9]), 2)
    elif inject_error == "line_items_mismatch":
        items[0]["amount"] = round(items[0]["amount"] + 50, 2)
        items[0]["quantity"] = None
        items[0]["unit_price"] = None
    d = date(2024, 1, 1) + timedelta(days=rng.randint(0, 700))
    prefix = rng.choice(["INV-", "INV", "BL-", "", "SI/", "2024-"])
    num = f"{prefix}{rng.randint(1000, 999999)}"
    return TruthInvoice(num, d.isoformat(), rng.choice(SUPPLIERS), rng.choice(CUSTOMERS), subtotal, tax, total,
                        rng.choice(CURRENCIES), items, inject_error)


def _fmt_amount(v: float, style: str) -> str:
    if style == "eu":
        s = f"{v:,.2f}"
        return s.replace(",", "X").replace(".", ",").replace("X", ".")
    if style == "plain":
        return f"{v:.2f}"
    return f"{v:,.2f}"


def _fmt_date(iso: str, style: str) -> str:
    d = date.fromisoformat(iso)
    if style == "dmy":
        return d.strftime("%d/%m/%Y")
    if style == "long":
        return d.strftime("%d %B %Y")
    if style == "mon":
        return d.strftime("%b %d, %Y")
    return iso


TEMPLATES = ["classic", "modern", "compact"]


def draw_invoice(page: fitz.Page, inv: TruthInvoice, template: str, rng: random.Random,
                 page_label: str | None = None) -> None:
    """Draw an invoice on a PyMuPDF page (A4)."""
    amount_style = "eu" if (inv.currency == "EUR" and rng.random() < 0.5) else rng.choice(["us", "plain"])
    date_style = "long" if template == "modern" else rng.choice(["dmy", "iso", "mon"])
    if amount_style == "eu":
        date_style = "dmy" if date_style == "mon" else date_style
    fa = lambda v: _fmt_amount(v, amount_style)  # noqa: E731
    y = 60

    def t(x, yy, s, size=10, bold=False):
        page.insert_text((x, yy), s, fontsize=size, fontname="hebo" if bold else "helv")

    if template == "classic":
        t(50, y, inv.supplier_name, 16, True)
        t(50, y + 16, f"{rng.randint(1, 99)} Market Street, Springfield", 9)
        t(400, y, "INVOICE", 18, True)
        y += 60
        t(50, y, f"Invoice No: {inv.invoice_number}")
        t(330, y, f"Invoice Date: {_fmt_date(inv.invoice_date, date_style)}")
        y += 18
        t(50, y, f"Bill To: {inv.customer_name}")
        due = (date.fromisoformat(inv.invoice_date) + timedelta(days=30)).isoformat()
        t(330, y, f"Due Date: {_fmt_date(due, date_style)}")
        y += 18
        t(50, y, f"Currency: {inv.currency}")
        labels = ("Description", "Qty", "Unit Price", "Amount")
        tot_labels = ("Subtotal", rng.choice(["VAT", "Tax", "Sales Tax"]), "Grand Total")
    elif template == "modern":
        t(50, y, "TAX INVOICE", 20, True)
        y += 34
        t(50, y, "From:", 9, True)
        t(300, y, "Billed To:", 9, True)
        y += 14
        t(50, y, inv.supplier_name, 11)
        t(300, y, inv.customer_name, 11)
        y += 30
        t(50, y, f"Invoice # {inv.invoice_number}")
        t(300, y, f"Date of issue: {_fmt_date(inv.invoice_date, date_style)}")
        labels = ("Item", "Quantity", "Rate", "Line Total")
        tot_labels = ("Net Amount", rng.choice(["GST", "VAT 15%", "Tax"]), "Amount Due")
    elif template == "holdout":
        # Held-out layout: label vocabulary NOT used while developing the rule-based extractor.
        t(50, y, inv.supplier_name, 14, True)
        t(50, y + 14, "Statement of charges", 9)
        y += 46
        t(300, y, f"Reference:  {inv.invoice_number}")
        t(300, y + 15, f"Issued:  {_fmt_date(inv.invoice_date, 'mon')}")
        t(300, y + 30, f"Account holder:  {inv.customer_name}")
        t(300, y + 45, f"Settlement currency:  {inv.currency}")
        y += 50
        labels = ("Service", "Hours", "Rate", "Value")
        tot_labels = ("Total before tax", "Sales tax", "Amount payable")
    else:  # compact receipt-like
        t(50, y, inv.supplier_name.upper(), 13, True)
        y += 22
        t(50, y, f"Bill No. {inv.invoice_number}")
        y += 15
        t(50, y, f"Date: {_fmt_date(inv.invoice_date, date_style)}")
        y += 15
        t(50, y, f"Customer: {inv.customer_name}")
        labels = ("Description", "Qty", "Price", "Total")
        tot_labels = ("Sub-total", "Tax", "Total Amount")

    y += 36
    cols = (50, 300, 380, 480)
    for x, lab in zip(cols, labels):
        t(x, y, lab, 10, True)
    y += 6
    page.draw_line((50, y), (545, y), width=0.6)
    y += 16
    for li in inv.line_items:
        t(cols[0], y, li["description"])
        if li["quantity"] is not None:
            t(cols[1], y, f"{li['quantity']:g}")
        if li["unit_price"] is not None:
            t(cols[2], y, fa(li["unit_price"]))
        t(cols[3], y, fa(li["amount"]))
        y += 17
    page.draw_line((50, y - 8), (545, y - 8), width=0.6)
    y += 10
    cur = inv.currency if template != "compact" else ""
    for lab, val in zip(tot_labels, (inv.subtotal, inv.tax, inv.total)):
        is_total = lab == tot_labels[2]
        t(330, y, lab, 10, is_total)
        t(480, y, f"{cur} {fa(val)}".strip() if is_total and cur else fa(val), 10, is_total)
        y += 17
    if template == "compact":
        t(50, y + 10, f"All amounts in {inv.currency}", 8)
    t(50, 800, "Thank you for your business. Payment terms: 30 days.", 8)
    if page_label:
        t(480, 820, page_label, 8)


def write_pdf(path: Path, invoices: list[TruthInvoice], rng: random.Random, template: str | None = None,
              two_page_some: bool = False) -> None:
    doc = fitz.open()
    for inv in invoices:
        tpl = template or rng.choice(TEMPLATES)
        pages = 2 if (two_page_some and rng.random() < 0.3) else 1
        p = doc.new_page(width=595, height=842)
        draw_invoice(p, inv, tpl, rng, page_label=f"Page 1 of {pages}")
        if pages == 2:
            p2 = doc.new_page(width=595, height=842)
            p2.insert_text((50, 60), "Terms and conditions", fontsize=12, fontname="hebo")
            for k in range(10):
                p2.insert_text((50, 90 + 14 * k), f"{k + 1}. Goods remain property of the supplier until paid.",
                               fontsize=9)
            p2.insert_text((480, 820), "Page 2 of 2", fontsize=8)
    doc.save(path)
    doc.close()


def render_image(inv: TruthInvoice, rng: random.Random, quality: str = "medium", dpi: int = 150,
                 template: str | None = None) -> Image.Image:
    doc = fitz.open()
    p = doc.new_page(width=595, height=842)
    draw_invoice(p, inv, template or rng.choice(TEMPLATES), rng)
    pix = p.get_pixmap(dpi=dpi)
    img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("L")
    doc.close()
    return degrade(img, rng, quality)


def degrade(img: Image.Image, rng: random.Random, quality: str) -> Image.Image:
    """Simulate scanning artefacts: skew, blur, noise, low contrast, low resolution."""
    if quality == "clean":
        return img
    angle = rng.uniform(-1.5, 1.5) if quality == "medium" else rng.uniform(-4, 4)
    img = img.rotate(angle, expand=True, fillcolor=255, resample=Image.BICUBIC)
    if quality == "poor":
        w, h = img.size
        img = img.resize((int(w * 0.6), int(h * 0.6)), Image.BILINEAR)
        img = img.filter(ImageFilter.GaussianBlur(0.8))
    else:
        img = img.filter(ImageFilter.GaussianBlur(0.4))
    arr = np.asarray(img).astype(np.float32)
    sigma = 8 if quality == "medium" else 18
    arr += np.random.default_rng(rng.randint(0, 10**6)).normal(0, sigma, arr.shape)
    if quality == "poor":  # low contrast greyish paper
        arr = 70 + arr * 0.7
    arr = np.clip(arr, 0, 255).astype(np.uint8)
    return Image.fromarray(arr)


def write_scanned_pdf(path: Path, invoices: list[TruthInvoice], rng: random.Random, quality="medium") -> None:
    doc = fitz.open()
    for inv in invoices:
        img = render_image(inv, rng, quality)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=80)
        p = doc.new_page(width=595, height=842)
        p.insert_image(p.rect, stream=buf.getvalue())
    doc.save(path)
    doc.close()


REGISTER_HEADERS = [
    ["Invoice Number", "Invoice Date", "Supplier", "Customer", "Subtotal", "Tax", "Total", "Currency"],
    ["Inv No", "Date", "Vendor Name", "Client", "Net Amount", "VAT Amount", "Grand Total", "CCY"],
    ["Invoice #", "Bill Date", "Seller", "Buyer", "Sub Total", "GST", "Invoice Total", "Currency"],
]


def register_rows(invoices: list[TruthInvoice], header_variant: int) -> list[list]:
    rows = [REGISTER_HEADERS[header_variant]]
    for inv in invoices:
        rows.append([inv.invoice_number, inv.invoice_date, inv.supplier_name, inv.customer_name,
                     inv.subtotal, inv.tax, inv.total, inv.currency])
    return rows


def line_item_rows(invoices: list[TruthInvoice]) -> list[list]:
    rows = [["Invoice No", "Invoice Date", "Supplier", "Customer", "Description", "Qty", "Unit Price",
             "Amount", "Subtotal", "Tax", "Total", "Currency"]]
    for inv in invoices:
        for k, li in enumerate(inv.line_items):
            rows.append([inv.invoice_number, inv.invoice_date, inv.supplier_name, inv.customer_name,
                         li["description"], li["quantity"], li["unit_price"], li["amount"],
                         inv.subtotal if k == 0 else None, inv.tax if k == 0 else None,
                         inv.total if k == 0 else None, inv.currency])
    return rows


def write_xlsx(path: Path, sheets: dict[str, list[list]]) -> None:
    from openpyxl import Workbook

    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        ws.append(["Exported from accounting system"])  # title row above the header
        ws.append([])
        for r in rows:
            ws.append(r)
    wb.save(path)


def write_xls(path: Path, sheets: dict[str, list[list]]) -> None:
    import xlwt

    wb = xlwt.Workbook()
    for name, rows in sheets.items():
        ws = wb.add_sheet(name[:31])
        for r_i, r in enumerate(rows):
            for c_i, v in enumerate(r):
                if v is not None:
                    ws.write(r_i, c_i, v)
    wb.save(str(path))


def write_csv(path: Path, rows: list[list], sep: str = ",") -> None:
    import csv

    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=sep)
        for r in rows:
            w.writerow(["" if v is None else v for v in r])


def _no_items(invs: list[TruthInvoice]) -> list[TruthInvoice]:
    """Register-style sheets carry no line items, so ground truth must not expect any."""
    return [TruthInvoice(**{**i.to_dict(), "line_items": []}) for i in invs]


def build_dataset(out_dir: Path, seed: int = 42, scale: int = 1) -> list[dict]:
    """Generate a labeled dataset. Returns manifest entries: {file, type, invoices, expect_failure}."""
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    manifest: list[dict] = []
    errors = [None] * 6 + ["total_mismatch", "line_items_mismatch"]

    def add(name, kind, invs, expect_failure=False, notes=""):
        manifest.append({"file": name, "kind": kind, "invoices": [i.to_dict() for i in invs],
                         "expect_failure": expect_failure, "notes": notes})

    for i in range(12 * scale):  # digital PDFs, one invoice each
        inv = make_invoice(rng, rng.choice(errors))
        tpl = TEMPLATES[i % 3]
        name = f"digital_{i:03d}_{tpl}.pdf"
        write_pdf(out_dir / name, [inv], rng, template=tpl)
        add(name, "pdf_digital", [inv])
    for i in range(2 * scale):  # multi-invoice batch PDFs
        invs = [make_invoice(rng, rng.choice(errors)) for _ in range(rng.randint(4, 8))]
        name = f"batch_{i:03d}.pdf"
        write_pdf(out_dir / name, invs, rng, two_page_some=True)
        add(name, "pdf_batch", invs)
    for i in range(4 * scale):  # scanned PDFs
        inv = make_invoice(rng)
        name = f"scanned_{i:03d}.pdf"
        write_scanned_pdf(out_dir / name, [inv], rng, quality="medium")
        add(name, "pdf_scanned", [inv])
    for i in range(9 * scale):  # images with varying quality
        inv = make_invoice(rng, rng.choice(errors))
        quality = ["clean", "medium", "poor"][i % 3]
        ext = ["png", "jpg", "tiff"][(i // 3) % 3]
        img = render_image(inv, rng, quality)
        name = f"image_{i:03d}_{quality}.{ext}"
        if ext == "jpg":
            img.save(out_dir / name, quality=70 if quality == "poor" else 88)
        else:
            img.save(out_dir / name)
        add(name, f"image_{quality}", [inv])
    for i in range(3 * scale):  # xlsx registers (2 sheets: summary + line items)
        invs1 = [make_invoice(rng) for _ in range(rng.randint(3, 6))]
        invs2 = [make_invoice(rng) for _ in range(rng.randint(2, 4))]
        name = f"register_{i:03d}.xlsx"
        write_xlsx(out_dir / name, {"Invoices": register_rows(invs1, i % 3), "Line Items": line_item_rows(invs2)})
        add(name, "xlsx", _no_items(invs1) + invs2)
    for i in range(2 * scale):
        invs = [make_invoice(rng) for _ in range(rng.randint(3, 6))]
        name = f"register_{i:03d}.xls"
        write_xls(out_dir / name, {"Sheet1": register_rows(invs, (i + 1) % 3)})
        add(name, "xls", _no_items(invs))
    for i in range(3 * scale):
        invs = [make_invoice(rng) for _ in range(rng.randint(3, 6))]
        name = f"export_{i:03d}.csv"
        if i % 2:
            write_csv(out_dir / name, line_item_rows(invs), sep=";")
            add(name, "csv", invs)
        else:
            write_csv(out_dir / name, register_rows(invs, i % 3))
            add(name, "csv", _no_items(invs))

    for i in range(3 * scale):  # held-out layout (generalisation check), digital + scanned image
        inv = make_invoice(rng, rng.choice(errors))
        name = f"holdout_{i:03d}.pdf"
        write_pdf(out_dir / name, [inv], rng, template="holdout")
        add(name, "holdout_pdf", [inv])
        inv2 = make_invoice(rng)
        name2 = f"holdout_{i:03d}.png"
        render_image(inv2, rng, "medium", template="holdout").save(out_dir / name2)
        add(name2, "holdout_image", [inv2])

    # corrupted / invalid files -> must fail gracefully
    good_pdf = (out_dir / manifest[0]["file"]).read_bytes()
    (out_dir / "corrupt_truncated.pdf").write_bytes(good_pdf[: len(good_pdf) // 3])
    add("corrupt_truncated.pdf", "corrupted", [], expect_failure=True)
    (out_dir / "corrupt_random.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(rng.getrandbits(8) for _ in range(3000)))
    add("corrupt_random.png", "corrupted", [], expect_failure=True)
    (out_dir / "corrupt_fake.xlsx").write_bytes(b"PK\x03\x04" + b"not really a zip" * 50)
    add("corrupt_fake.xlsx", "corrupted", [], expect_failure=True)

    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return manifest


def write_large_pdf(path: Path, pages: int, seed: int = 7) -> int:
    """Large batch PDF (one invoice per page) for throughput measurement. Returns invoice count."""
    rng = random.Random(seed)
    doc = fitz.open()
    for _ in range(pages):
        p = doc.new_page(width=595, height=842)
        draw_invoice(p, make_invoice(rng), rng.choice(TEMPLATES), rng)
    doc.save(path, garbage=3, deflate=True)
    doc.close()
    return pages
