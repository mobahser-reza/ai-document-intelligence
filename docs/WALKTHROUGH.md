# Walkthrough recording script (~8 minutes)

A shot list for the recorded demo. Generate sample files first:

```bash
cd backend
python -m evaluation.make_samples ../samples      # writes demo files into ./samples
```

| # | Show | Say |
|---|---|---|
| 1 | README architecture diagram | Components: React UI → FastAPI → Redis/RQ workers → PostgreSQL + pgvector; Claude for extraction. |
| 2 | `docker compose up` (or the two local commands) + `http://localhost:8000/docs` | Every endpoint is documented in OpenAPI; API key auth. |
| 3 | UI → Documents → drag in **all sample files at once** (PDF, scanned PDF, PNG/JPG/TIFF, XLSX, XLS, CSV, corrupted file) | Multi-file upload; a file with a bad type or bad content is rejected at upload with the reason. |
| 4 | Progress bars moving; status badges | Background jobs; the UI polls the status endpoint; stage text shows OCR page counts. |
| 5 | Open the **batch PDF** | It was split into N invoices with page ranges; each has fields, confidence and evidence quotes. |
| 6 | Open the **scanned image** → "Extracted text" tab | OCR text, OCR confidence, preprocessing warnings (deskew etc.). |
| 7 | Open an invoice with a red `total_mismatch` | Validation rules; invoice is in the review queue. Correct the total → save → issue disappears; show correction history. Approve. |
| 8 | Review queue page; filter by `duplicate_invoice` | Duplicate detection when the same invoice is uploaded twice. |
| 9 | Corrupted file row (failed) → "Retry failed" | Failed-job reprocessing; history shows each attempt. |
| 10 | Search: keyword (`INV-…`), semantic ("office furniture"), filters (supplier, amount range) | Hybrid search = keyword + vectors fused with RRF. |
| 11 | Cross-verify: batch PDF vs. the accounting CSV | Matched / mismatched / missing per invoice, with field-level differences (PDF–Excel cross-verification). |
| 12 | Terminal: `pytest -q` and `docs/EVALUATION.md` | 90+ automated tests; measured accuracy, timing, success/failure rates, 1000-page throughput. |
