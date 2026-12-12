"""Evaluate the full pipeline on a labeled dataset and write a metrics report.

Usage (from backend/):
    python -m evaluation.run_eval                 # rules-only extraction (no API key needed)
    python -m evaluation.run_eval --llm           # hybrid Claude + rules (needs Anthropic credentials)
    python -m evaluation.run_eval --large-pages 1000 --ocr-pages 20

Every number in the report is measured by this script on this machine.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "output"


def _setup_env(llm: bool, embedding: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    db = OUT / "eval.db"
    for suffix in ("", "-wal", "-shm"):
        Path(str(db) + suffix).unlink(missing_ok=True)
    shutil.rmtree(OUT / "uploads", ignore_errors=True)
    os.environ.update({
        "DATABASE_URL": f"sqlite:///{db.as_posix()}",
        "STORAGE_DIR": str(OUT / "uploads"),
        "LLM_MODE": "on" if llm else "off",
        "EMBEDDING_PROVIDER": embedding,
        "QUEUE_BACKEND": "local",
    })


FIELDS = ("invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency")


def field_correct(name: str, got, truth) -> bool:
    from app.extraction.normalize import normalize_invoice_number, normalize_name

    if got is None or truth is None:
        return got is None and truth is None
    if name in ("subtotal", "tax", "total"):
        return abs(float(got) - float(truth)) < 0.011
    if name == "invoice_number":
        return normalize_invoice_number(got) == normalize_invoice_number(truth)
    if name in ("supplier_name", "customer_name"):
        return normalize_name(got) == normalize_name(truth)
    return str(got).strip().upper() == str(truth).strip().upper()


def pct(n: int, d: int) -> float | None:
    return round(100.0 * n / d, 2) if d else None


def percentile(vals: list[float], q: float) -> float | None:
    if not vals:
        return None
    vals = sorted(vals)
    k = (len(vals) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(vals) - 1)
    return round(vals[lo] + (vals[hi] - vals[lo]) * (k - lo), 1)


def ingest(path: Path):
    """Register a file as a Document exactly like the upload endpoint does (minus HTTP)."""
    import hashlib

    from app.config import get_settings
    from app.db import SessionLocal
    from app.models import Document
    from app.processing.detect import sniff

    s = get_settings()
    data = path.read_bytes()
    det = sniff(data[:8192], path.suffix)
    dest = s.storage_dir / path.name
    shutil.copyfile(path, dest)
    with SessionLocal() as db:
        doc = Document(filename=path.name, file_type=det.file_type, mime_type=det.mime, size_bytes=len(data),
                       sha256=hashlib.sha256(data).hexdigest(), storage_path=str(dest))
        db.add(doc)
        db.commit()
        return doc.id


def evaluate_dataset(data_dir: Path, manifest: list[dict]) -> dict:
    from app.db import SessionLocal
    from app.models import Document
    from app.processing.detect import UnsupportedFileError
    from app.processing.pipeline import process_document
    from app.extraction.normalize import normalize_invoice_number

    per_kind: dict[str, dict] = {}
    field_hits = {f: [0, 0] for f in FIELDS}
    wrong_nonnull = {f: 0 for f in FIELDS}
    missing = {f: 0 for f in FIELDS}
    li_count_ok = li_total = li_amount_ok = 0
    inv_exact = inv_total = inv_found = 0
    detect = {"total_mismatch": [0, 0], "line_items_mismatch": [0, 0]}
    clean_flagged = clean_total = 0
    docs_rows = []
    timings: dict[str, list[float]] = {}
    per_page: dict[str, list[float]] = {}

    for entry in manifest:
        path = data_dir / entry["file"]
        kind = entry["kind"]
        k = per_kind.setdefault(kind, {"docs": 0, "ok": 0, "failed": 0, "fields": 0, "fields_ok": 0,
                                       "invoices": 0, "invoices_found": 0})
        k["docs"] += 1
        t0 = time.perf_counter()
        try:
            doc_id = ingest(path)
        except UnsupportedFileError as exc:
            # rejected at upload: graceful handling of a corrupted file
            docs_rows.append({"file": entry["file"], "kind": kind, "status": "rejected", "error": str(exc),
                              "ms": 0, "expect_failure": entry["expect_failure"]})
            k["failed"] += 1
            continue
        status = process_document(doc_id)
        ms = (time.perf_counter() - t0) * 1000
        with SessionLocal() as db:
            doc = db.get(Document, doc_id)
            invoices = list(doc.invoices)
            pages = doc.page_count or 0
            row = {"file": entry["file"], "kind": kind, "status": status, "error": doc.error, "ms": round(ms),
                   "pages": pages, "invoices": len(invoices), "expect_failure": entry["expect_failure"]}
            docs_rows.append(row)
            if status == "failed":
                k["failed"] += 1
            else:
                k["ok"] += 1
                timings.setdefault(kind, []).append(ms)
                if pages:
                    per_page.setdefault(kind, []).append(ms / pages)
            if entry["expect_failure"]:
                if status != "failed":
                    row["graceful"] = any(i.code == "source_document_damaged" for inv in invoices for i in inv.issues)
                continue

            by_no = {normalize_invoice_number(i.invoice_number): i for i in invoices if i.invoice_number}
            for idx, truth in enumerate(entry["invoices"]):
                inv_total += 1
                k["invoices"] += 1
                got = by_no.get(normalize_invoice_number(truth["invoice_number"]))
                if got is None and len(invoices) == len(entry["invoices"]):
                    got = invoices[idx]  # positional fallback when the number itself was misread
                if got is not None:
                    inv_found += 1
                    k["invoices_found"] += 1
                all_ok = got is not None
                for f in FIELDS:
                    gv = getattr(got, f) if got is not None else None
                    ok = got is not None and field_correct(f, gv, truth[f])
                    field_hits[f][0] += ok
                    field_hits[f][1] += 1
                    k["fields"] += 1
                    k["fields_ok"] += ok
                    if not ok:
                        all_ok = False
                        if gv is None:
                            missing[f] += 1
                        else:
                            wrong_nonnull[f] += 1
                inv_exact += all_ok
                if truth["line_items"]:
                    li_total += 1
                    gl = got.line_items if got is not None else []
                    if len(gl) == len(truth["line_items"]):
                        li_count_ok += 1
                        if all(g.get("amount") is not None and abs(g["amount"] - t["amount"]) < 0.011
                               for g, t in zip(gl, truth["line_items"])):
                            li_amount_ok += 1
                err = truth.get("injected_error")
                if got is not None:
                    codes = {i.code for i in got.issues}
                    if err in detect:
                        detect[err][1] += 1
                        detect[err][0] += err in codes
                    elif err is None and kind.startswith(("pdf_digital", "pdf_batch", "xlsx", "xls", "csv")):
                        clean_total += 1
                        clean_flagged += bool(got.needs_review)

    non_corrupt = [r for r in docs_rows if not r["expect_failure"]]
    corrupt = [r for r in docs_rows if r["expect_failure"]]
    succeeded = sum(1 for r in non_corrupt if r["status"] in ("completed", "needs_review"))
    total_fields = sum(v[1] for v in field_hits.values())
    total_ok = sum(v[0] for v in field_hits.values())
    all_ms = [r["ms"] for r in non_corrupt if r["status"] != "failed"]
    return {
        "documents": len(docs_rows),
        "labeled_documents": len(non_corrupt),
        "corrupted_documents": len(corrupt),
        "document_success_rate_pct": pct(succeeded, len(non_corrupt)),
        "document_failure_rate_pct": pct(len(non_corrupt) - succeeded, len(non_corrupt)),
        "corrupted_handled_gracefully_pct": pct(
            sum(1 for r in corrupt if r["status"] in ("failed", "rejected") or r.get("graceful")), len(corrupt)),
        "invoices_expected": inv_total,
        "invoices_found_pct": pct(inv_found, inv_total),
        "field_accuracy_pct": pct(total_ok, total_fields),
        "invoice_exact_match_pct": pct(inv_exact, inv_total),
        "per_field_accuracy_pct": {f: pct(*v) for f, v in field_hits.items()},
        "per_field_missing": missing,
        "per_field_wrong_value": wrong_nonnull,
        "line_items_count_match_pct": pct(li_count_ok, li_total),
        "line_items_exact_amounts_pct": pct(li_amount_ok, li_total),
        "validation_detection_recall_pct": {k2: pct(*v) for k2, v in detect.items()},
        "validation_detection_counts": detect,
        "clean_invoices_flagged_for_review_pct": pct(clean_flagged, clean_total),
        "per_kind": {kk: {**v, "field_accuracy_pct": pct(v["fields_ok"], v["fields"]),
                          "success_rate_pct": pct(v["ok"], v["docs"]),
                          "p50_ms": percentile(timings.get(kk, []), 0.5),
                          "p95_ms": percentile(timings.get(kk, []), 0.95),
                          "ms_per_page_p50": percentile(per_page.get(kk, []), 0.5)}
                     for kk, v in per_kind.items()},
        "processing_ms": {"mean": round(statistics.mean(all_ms)) if all_ms else None,
                          "p50": percentile(all_ms, 0.5), "p95": percentile(all_ms, 0.95),
                          "max": max(all_ms) if all_ms else None},
        "documents_detail": docs_rows,
    }


def throughput(large_pages: int, ocr_pages: int, embed_large: bool = True) -> dict:
    import random

    from app.db import SessionLocal
    from app.models import Document
    from app.processing.pipeline import process_document

    from evaluation import synth

    out = {}
    tmp = OUT / "throughput"
    tmp.mkdir(exist_ok=True)
    if large_pages:
        p = tmp / f"large_{large_pages}p.pdf"
        synth.write_large_pdf(p, large_pages)
        doc_id = ingest(p)
        t0 = time.perf_counter()
        status = process_document(doc_id)
        el = time.perf_counter() - t0
        import app.tasks as tasks

        t1 = time.perf_counter()
        n_chunks = tasks.run_embedding(doc_id) if embed_large else 0
        emb = time.perf_counter() - t1
        with SessionLocal() as db:
            d = db.get(Document, doc_id)
            out["digital_pdf"] = {"pages": d.page_count, "invoices_extracted": len(d.invoices), "status": status,
                                  "seconds": round(el, 1), "pages_per_second": round(d.page_count / el, 1),
                                  "file_mb": round(p.stat().st_size / 1e6, 1),
                                  "invoices_needing_review": sum(1 for i in d.invoices if i.needs_review),
                                  "semantic_index_chunks": n_chunks,
                                  "semantic_index_seconds": round(emb, 1) if embed_large else None}
    if ocr_pages:
        rng = random.Random(3)
        p = tmp / f"scanned_{ocr_pages}p.pdf"
        synth.write_scanned_pdf(p, [synth.make_invoice(rng) for _ in range(ocr_pages)], rng, "medium")
        doc_id = ingest(p)
        t0 = time.perf_counter()
        status = process_document(doc_id)
        el = time.perf_counter() - t0
        with SessionLocal() as db:
            d = db.get(Document, doc_id)
            spp = el / max(d.page_count, 1)
            out["scanned_pdf_ocr"] = {"pages": d.page_count, "invoices_extracted": len(d.invoices),
                                      "status": status, "seconds": round(el, 1),
                                      "seconds_per_page": round(spp, 2),
                                      "extrapolated_1000_pages_minutes_single_worker": round(spp * 1000 / 60, 1)}
    return out


def write_markdown(m: dict, path: Path) -> None:
    from app.config import get_settings

    s = get_settings()
    L = []
    a = L.append
    a("# Evaluation Report\n")
    a(f"_Generated {m['generated_at']} by `python -m evaluation.run_eval` - all numbers measured, not estimated._\n")
    a("## Setup\n")
    a(f"- Extraction mode: **{m['mode']}**")
    a(f"- OCR engine: {m['ocr_engine']} (DPI {s.ocr_dpi}, {s.ocr_workers} OCR threads); embeddings: {m['embedding']}")
    a(f"- Machine: {m['machine']}")
    a(f"- Dataset: {m['dataset']['documents']} files generated by `evaluation/synth.py` (seed {m['seed']}), "
      f"{m['dataset']['invoices_expected']} labeled invoices, {m['dataset']['corrupted_documents']} deliberately corrupted files.")
    a("- Dataset mix: digital PDFs (3 layouts), multi-invoice batch PDFs, scanned PDFs, PNG/JPG/TIFF images at "
      "clean/medium/poor quality (skew, blur, noise, low resolution), XLSX (2 sheets: register + line items), "
      "XLS, CSV (comma and semicolon), ~25% of invoices with injected arithmetic errors.\n")
    d = m["dataset"]
    a("## Headline metrics\n")
    a("| Metric | Value |\n|---|---|")
    a(f"| Field-level extraction accuracy (8 fields) | **{d['field_accuracy_pct']}%** |")
    a(f"| Invoices with all 8 fields correct | {d['invoice_exact_match_pct']}% |")
    a(f"| Invoices located (segmentation / row grouping) | {d['invoices_found_pct']}% |")
    a(f"| Line items: correct count | {d['line_items_count_match_pct']}% |")
    a(f"| Line items: count and every amount correct | {d['line_items_exact_amounts_pct']}% |")
    a(f"| Document success rate (labeled files) | {d['document_success_rate_pct']}% |")
    a(f"| Document failure rate (labeled files) | {d['document_failure_rate_pct']}% |")
    a(f"| Corrupted files handled gracefully | {d['corrupted_handled_gracefully_pct']}% |")
    rec = d["validation_detection_recall_pct"]
    a(f"| Injected total mismatch detected | {rec['total_mismatch']}% |")
    a(f"| Injected line-item mismatch detected | {rec['line_items_mismatch']}% |")
    a(f"| Clean digital/spreadsheet invoices flagged for review | {d['clean_invoices_flagged_for_review_pct']}% |")
    a(f"| Processing time per document p50 / p95 | {d['processing_ms']['p50']} ms / {d['processing_ms']['p95']} ms |\n")
    a("## Accuracy per field\n")
    a("| Field | Accuracy | Missing (null) | Wrong value |\n|---|---|---|---|")
    for f, v in d["per_field_accuracy_pct"].items():
        a(f"| {f} | {v}% | {d['per_field_missing'][f]} | {d['per_field_wrong_value'][f]} |")
    a("\n'Wrong value' counts non-null values that differ from ground truth; 'missing' counts values the system "
      "left empty (it prefers null over guessing).\n")
    a("## Per document type\n")
    a("| Type | Docs | Success | Field accuracy | p50 ms | p95 ms | ms/page p50 |\n|---|---|---|---|---|---|---|")
    for kk, v in sorted(d["per_kind"].items()):
        if kk == "corrupted":
            continue
        a(f"| {kk} | {v['docs']} | {v['success_rate_pct']}% | {v['field_accuracy_pct']}% | {v['p50_ms']} | "
          f"{v['p95_ms']} | {v['ms_per_page_p50']} |")
    if m.get("throughput"):
        a("\n## Throughput (large documents)\n")
        t = m["throughput"]
        if "digital_pdf" in t:
            x = t["digital_pdf"]
            a(f"- **{x['pages']}-page digital PDF** ({x['file_mb']} MB, one invoice per page): {x['seconds']} s end-to-end "
              f"(text, segmentation into {x['invoices_extracted']} invoices, validation, keyword index) "
              f"= {x['pages_per_second']} pages/s; {x.get('invoices_needing_review')} invoices flagged for review "
              "(the generator injects no errors here, so these are false positives).")
            if x.get("semantic_index_seconds") is not None:
                a(f"- Semantic indexing of that document ({x['semantic_index_chunks']} chunks, CPU embeddings) ran as the "
                  f"separate background stage: {x['semantic_index_seconds']} s. Results and keyword search are available "
                  "before it finishes; on a GPU or with more indexing workers it is proportionally faster.")
        if "scanned_pdf_ocr" in t:
            x = t["scanned_pdf_ocr"]
            a(f"- **{x['pages']}-page scanned PDF (OCR)**: {x['seconds']} s = {x['seconds_per_page']} s/page with "
              f"{s.ocr_workers} OCR threads; a 1000-page scan would take ~{x['extrapolated_1000_pages_minutes_single_worker']} "
              "min on one worker. Workers scale horizontally (RQ), so N workers process N documents in parallel.")
    si = d.get("semantic_indexing")
    if si:
        a(f"- Semantic indexing of the labeled dataset: {si['chunks']} chunks in {si['seconds']} s "
          f"({si['ms_per_chunk']} ms/chunk on this CPU).")
    a("\n## Failures and corrupted files\n")
    a("| File | Status | Detail |\n|---|---|---|")
    for r in d["documents_detail"]:
        if r["expect_failure"] or r["status"] == "failed":
            det = (r.get("error") or ("recovered; flagged source_document_damaged" if r.get("graceful") else ""))
            a(f"| {r['file']} | {r['status']} | {str(det)[:120]} |")
    a("\n## Caveats\n")
    a("- The dataset is synthetic (fictitious companies), generated by code in this repository. It exercises varied "
      "layouts, label vocabularies, number/date formats and scan degradations, but real-world invoices are more "
      "diverse. Rule-based accuracy on unseen real layouts will be lower than on this set; the hybrid LLM mode "
      "is the intended production configuration for that reason.")
    hk = d["per_kind"]
    if "holdout_pdf" in hk:
        a(f"- **Held-out layout** (labels such as 'Reference', 'Account holder', 'Amount payable' that the rules were "
          f"not written for): {hk['holdout_pdf']['field_accuracy_pct']}% field accuracy on digital PDFs vs "
          f"{hk['pdf_digital']['field_accuracy_pct']}% on known layouts. The rule extractor leaves the unknown "
          "fields empty (invoice number, customer) instead of guessing, and those invoices go to review. This "
          "gap is what the Claude extractor is for.")
    a("- 'poor' images are deliberately harsh (about 90 DPI effective, blur, heavy noise) to show degradation "
      "behaviour; values the system cannot read are left null and the invoice is flagged for review.")
    a(f"- LLM mode was {'ON' if m['mode'] != 'rules' else 'OFF'} for this run. Re-run with `--llm` and Anthropic credentials "
      "to measure the hybrid configuration.")
    path.write_text("\n".join(L) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", action="store_true", help="enable Claude extraction (needs credentials)")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--scale", type=int, default=1, help="dataset size multiplier")
    ap.add_argument("--large-pages", type=int, default=1000)
    ap.add_argument("--ocr-pages", type=int, default=20)
    ap.add_argument("--embedding", default="auto", choices=["auto", "fastembed", "hashing"])
    ap.add_argument("--report", default=str(HERE.parent.parent / "docs" / "EVALUATION.md"))
    args = ap.parse_args()

    _setup_env(args.llm, args.embedding)
    sys.path.insert(0, str(HERE.parent))
    from app.db import init_db
    from app.processing.ocr import OcrService
    from app.search.embeddings import get_embedder

    from evaluation import synth

    init_db()
    data_dir = OUT / "dataset"
    shutil.rmtree(data_dir, ignore_errors=True)
    print("Generating dataset ...", flush=True)
    manifest = synth.build_dataset(data_dir, seed=args.seed, scale=args.scale)
    print("Warming up OCR + embedding models ...", flush=True)
    OcrService.get().ocr_bytes((data_dir / next(e["file"] for e in manifest if e["file"].endswith(".png")))
                               .read_bytes())
    get_embedder().embed(["warm up"])

    # Semantic embedding is a separate background stage in the product; here it is deferred and
    # timed on its own so extraction timings are not distorted by concurrent embedding work.
    import app.tasks as tasks

    pending: list[str] = []
    tasks.enqueue_embedding = pending.append

    print(f"Evaluating {len(manifest)} files ...", flush=True)
    t0 = time.perf_counter()
    ds = evaluate_dataset(data_dir, manifest)
    print(f"  done in {time.perf_counter() - t0:.1f}s", flush=True)
    t1 = time.perf_counter()
    chunks = sum(tasks.run_embedding(d) for d in pending)
    emb_s = time.perf_counter() - t1
    ds["semantic_indexing"] = {"documents": len(pending), "chunks": chunks, "seconds": round(emb_s, 1),
                               "ms_per_chunk": round(1000 * emb_s / max(chunks, 1), 1)}
    pending.clear()
    print("Throughput runs ...", flush=True)
    tp = throughput(args.large_pages, args.ocr_pages)

    import multiprocessing

    metrics = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "mode": "hybrid (Claude + rules)" if args.llm else "rules",
        "seed": args.seed,
        "ocr_engine": OcrService.get().engine_name,
        "embedding": getattr(get_embedder(), "name", "?"),
        "machine": f"{platform.system()} {platform.release()}, {platform.processor() or platform.machine()}, "
                   f"{multiprocessing.cpu_count()} logical CPUs, Python {platform.python_version()}",
        "dataset": ds,
        "throughput": tp,
    }
    (OUT / "metrics.json").write_text(json.dumps(metrics, indent=1, default=str), encoding="utf-8")
    write_markdown(metrics, Path(args.report))
    print(json.dumps({k: v for k, v in ds.items() if k not in ("documents_detail", "per_kind")}, indent=1))
    print(json.dumps(tp, indent=1))
    print(f"Report written to {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
