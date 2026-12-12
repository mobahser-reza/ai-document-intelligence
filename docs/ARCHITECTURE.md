# Architecture

## Overview

```mermaid
flowchart LR
    subgraph Client
        UI["React UI (Vite)<br/>upload · progress · review · search · cross-verify"]
    end

    subgraph API["FastAPI (stateless, N replicas)"]
        R1["/api/documents<br/>upload, status, results, pages, history, reprocess"]
        R2["/api/invoices<br/>filters, corrections, approve, export"]
        R3["/api/search · /api/reconciliations · /api/stats"]
        SEC["API key · rate limit · magic-byte checks · size limits"]
    end

    subgraph Queue["Redis + RQ"]
        Q1[["queue: documents"]]
        Q2[["queue: indexing"]]
    end

    subgraph Workers["Workers (scale horizontally)"]
        P["Pipeline"]
        P1["1. Parse<br/>PyMuPDF text · RapidOCR/Tesseract (parallel pages)<br/>pandas/openpyxl/xlrd"]
        P2["2. Segment<br/>split batch PDFs into invoices"]
        P3["3. Extract<br/>rules + Claude (JSON schema)<br/>grounding check"]
        P4["4. Validate<br/>missing · arithmetic · duplicates · confidence"]
        P5["5. Index<br/>chunks + keyword index"]
        E["Embedding job<br/>fastembed bge-small → vectors"]
    end

    subgraph Storage
        PG[("PostgreSQL + pgvector<br/>metadata · text · results · issues · history · vectors")]
        FS[("File storage<br/>originals (volume / S3)")]
    end

    LLM["Anthropic API<br/>claude-opus-5-5"]

    UI -->|HTTPS + X-API-Key| SEC --> R1 & R2 & R3
    R1 -->|store original| FS
    R1 -->|enqueue job| Q1
    Q1 --> P --> P1 --> P2 --> P3 --> P4 --> P5
    P3 <-->|structured output| LLM
    P5 -->|enqueue| Q2 --> E
    P1 & P3 & P4 & P5 & E --> PG
    R1 & R2 & R3 --> PG
```

## Request / processing flow

1. **Upload** (`POST /api/documents`, many files per request). Each file is streamed to disk under a random
   name while being hashed (SHA-256) and size-checked. The first bytes are sniffed: the content must match an
   allowed type **and** its extension (an `.exe` renamed to `.png` is rejected). A `documents` row and a `jobs`
   row are written, and the job is queued. The response returns immediately (`202`).
2. **Worker** picks the job (`app.tasks.run_job` → `app.processing.pipeline.process_document`):
   * **Parse** – digital PDF pages via PyMuPDF word boxes (re-laid out so table columns are kept);
     pages with too little text are rendered (200 DPI) and OCR'd. OCR runs on a bounded thread pool, so a
     1000-page scan keeps memory flat (at most `2 × OCR_WORKERS` rendered pages in flight). Images are
     pre-processed (upscaling, denoising, contrast enhancement, deskew). Multi-frame TIFFs become pages.
     Spreadsheets: every sheet is read; header rows are located and columns mapped by synonyms.
   * Pages are written to the DB in batches of 25 (progress is updated as they go).
   * **Segment** – a batch PDF is split into invoices whenever a page shows a new invoice number or
     "Page 1 of N". Spreadsheet rows are grouped by invoice number (line-item exports).
   * **Extract** – the rule extractor always runs (free, deterministic). When Claude is enabled the
     segment text is also sent to the model with a strict JSON schema. A **grounding check** discards any
     model value that cannot be found in the source text. The two results are merged; agreement raises
     confidence, disagreement lowers it so the field is flagged for review.
   * **Validate** – see "Validation rules" below; issues are stored per invoice; `needs_review` is set.
   * **Index** – text chunks and an invoice summary chunk are stored (keyword search works at once);
     an `indexing` job then computes embeddings. Semantic search covers a document as soon as that job ends.
3. **Status** – the UI polls `GET /api/documents/{id}/status` (progress %, stage). Every step is written to
   `processing_events` (the processing history).
4. **Review** – reviewers correct fields and line items (`PATCH /api/invoices/{id}`). Each change is stored in
   `corrections`, the field confidence becomes 1.0, and the invoice is re-validated. `approve` closes the review.
5. **Failures** – a damaged or unsupported file is a *permanent* failure (clear message, no retry). Other
   errors keep their stack trace in the history. `POST /api/documents/{id}/reprocess` and
   `POST /api/jobs/reprocess-failed` requeue them; each attempt is a new row in `jobs`. A PDF that PyMuPDF can
   only partially repair is still processed, but every invoice in it gets a `source_document_damaged` error.

## Validation rules

| Code | Severity | Rule |
|---|---|---|
| `missing_field` | error / warning | invoice number, date, supplier, total are required (error); customer, subtotal, tax, currency (warning) |
| `total_mismatch` | error | subtotal + tax ≠ total (tolerance 0.02: amounts are printed to the cent, so no relative slack) |
| `line_items_mismatch` | error | Σ line amounts ≠ subtotal (or total when there is no subtotal); the tolerance grows by one cent per line |
| `line_item_arithmetic` | warning | quantity × unit price ≠ line amount |
| `tax_exceeds_subtotal`, `total_below_subtotal` | error | impossible relations |
| `unusual_tax_rate` | warning | tax / subtotal > 35 % |
| `negative_amount`, `zero_total`, `implausible_amount` | warning / error | numeric sanity |
| `tax_missing_for_difference` | warning | total ≠ subtotal but no tax found |
| `invalid_date`, `future_date`, `old_date` | error / warning | date sanity |
| `invalid_currency` | error | not an ISO-4217 code |
| `low_confidence` | warning (forces review) | field confidence below 0.6 (OCR noise, rules and LLM disagree) |
| `duplicate_invoice` | error | same normalised invoice number (and same supplier) already stored in the same source family (documents vs spreadsheet exports; PDF↔export differences belong to cross-verification) |
| `possible_duplicate` | warning | same supplier + date + total under a different number |
| `source_document_damaged` | error | the file was repaired; its content may be incomplete |

An invoice **needs review** if it has any error or any `low_confidence` warning.

## Design decisions

| Decision | Why |
|---|---|
| **Python/FastAPI** backend (instead of NestJS) | OCR, PDF, pandas and embedding libraries are native to Python; one language for the API and the workers means no cross-runtime glue. FastAPI gives typed schemas and OpenAPI docs at `/docs`. |
| **RQ on Redis** (instead of BullMQ) | It is the Python equivalent of BullMQ: separate `documents` / `indexing` queues and horizontally scaled workers. The `jobs` table is the source of truth, so job state survives a Redis flush. A `local` thread-pool backend lets the app run with no Redis (development, Windows, tests). |
| **PostgreSQL + pgvector** | Relational data (documents, invoices, issues, corrections, history) and vectors live in one transactional store: no second database to keep in sync. HNSW index for ANN search; GIN `to_tsvector` index for keyword search. SQLite (with numpy cosine search) is the zero-setup fallback. |
| **RapidOCR (PP-OCR on ONNX)** default, Tesseract optional | A pip install with no system binary, accurate on invoices, runs on Windows and Linux. Tesseract is in the Docker image (`OCR_ENGINE=tesseract`). |
| **Hybrid extraction: rules + Claude** | Rules are free, fast, deterministic and never invent values; they also give a second opinion. Claude copes with unseen layouts and noisy OCR. Merging the two gives a calibrated confidence. Without credentials the system still works (rules only). |
| **Grounding check** on LLM output | Requirement: *do not invent values*. Every model value must appear in the source text (amounts and dates are compared after normalisation), otherwise it is dropped and noted. The model is also told never to compute missing values. |
| **Structured outputs** (`output_config.format` JSON schema) | Responses always parse; no fragile prompt-only JSON. |
| **Async embedding stage** | On CPU, embeddings cost ~0.2–0.4 s per chunk. Moving them off the critical path makes extracted results available seconds after upload; search is keyword-only for that document until its embedding job finishes. |
| **Segmentation of batch PDFs** | "~1000-page PDFs" are usually many invoices scanned together; each becomes its own invoice record with a page range. |
| **Reciprocal Rank Fusion** for hybrid search | Combines keyword and vector rankings without tuning score scales. |

## Scalability & performance

* API is stateless → run N replicas behind a load balancer; workers scale independently
  (`docker compose up --scale worker=8`). OCR-heavy and embedding work can run on separate worker pools
  because they use different queues.
* Large PDFs are streamed page by page; pages are persisted in batches; OCR concurrency is bounded.
* OCR angle classifier is off by default (3× faster; enable for upside-down scans), and ONNX threads are
  split between engines to avoid oversubscribing the CPU.
* DB indexes on status, file type, invoice number (normalised), supplier, date, total; HNSW + GIN on chunks.
* Measured numbers: see [EVALUATION.md](EVALUATION.md).

## Security

* API keys (`X-API-Key`, compared in constant time); auth disabled only when `API_KEYS` is empty (logged as a warning).
* Uploads: extension allow-list + magic-byte sniffing (content must match the extension), size limit,
  file-count limit, random storage names (no path traversal), decompression-bomb guards (Pillow pixel limit,
  xlsx uncompressed-size check), PDF page limit, formulas never evaluated (openpyxl reads cached values).
* SQL only through SQLAlchemy parameter binding; CSV export neutralises formula injection.
* Prompt-injection resistance: document text is wrapped in `<document>` tags and treated as data; output is
  schema-constrained and grounded, so injected instructions cannot add values that are not in the text.
* Rate limiting per API key / IP, security headers, restrictive CORS, error messages without server paths,
  non-root container user.
* Production checklist: TLS at the load balancer, secrets from a vault, S3 + KMS for originals,
  Redis-backed rate limiting across replicas, a retention policy for uploaded files.
