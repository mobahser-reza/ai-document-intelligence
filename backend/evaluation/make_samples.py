"""Write a small demo set covering every supported type and feature.

    python -m evaluation.make_samples ../samples
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

from evaluation import synth


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(2026)
    batch = [synth.make_invoice(rng, e) for e in (None, "total_mismatch", None, None, "line_items_mismatch", None)]
    synth.write_pdf(out / "01_invoice_batch.pdf", batch, rng, two_page_some=True)

    # accounting export of the same batch: one amount differs, one invoice missing -> cross-verification demo
    export = [synth.TruthInvoice(**i.to_dict()) for i in batch[:5]]
    export[2].total = round(export[2].total + 125.0, 2)
    synth.write_xlsx(out / "02_accounting_export.xlsx", {"Invoices": synth.register_rows(export, 0)})
    synth.write_csv(out / "03_vendor_register.csv", synth.register_rows([synth.make_invoice(rng) for _ in range(4)], 1))

    single = synth.make_invoice(rng)
    synth.write_pdf(out / "04_single_invoice.pdf", [single], rng, template="classic")
    synth.write_pdf(out / "05_single_invoice_copy.pdf", [single], rng, template="modern")  # duplicate invoice

    synth.write_scanned_pdf(out / "06_scanned_invoice.pdf", [synth.make_invoice(rng)], rng, "medium")
    synth.render_image(synth.make_invoice(rng), rng, "clean").save(out / "07_photo_clean.png")
    synth.render_image(synth.make_invoice(rng), rng, "medium").save(out / "08_scan_medium.jpg", quality=85)
    synth.render_image(synth.make_invoice(rng), rng, "poor").save(out / "09_scan_poor.jpg", quality=70)
    f1 = synth.render_image(synth.make_invoice(rng), rng, "clean")
    f2 = synth.render_image(synth.make_invoice(rng), rng, "medium")
    f1.save(out / "10_multipage.tiff", save_all=True, append_images=[f2])

    items = [synth.make_invoice(rng) for _ in range(3)]
    synth.write_xls(out / "11_legacy_register.xls", {"Sheet1": synth.line_item_rows(items)})

    good = (out / "04_single_invoice.pdf").read_bytes()
    (out / "12_corrupted_truncated.pdf").write_bytes(good[: len(good) // 3])
    (out / "13_not_an_image.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(rng.getrandbits(8) for _ in range(2000)))
    (out / "14_wrong_type.png").write_bytes(good)  # a PDF renamed to .png -> rejected at upload
    print(f"Wrote {len(list(out.iterdir()))} sample files to {out.resolve()}")


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "../samples"))
