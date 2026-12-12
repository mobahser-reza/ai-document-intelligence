# AI-Powered Document Intelligence System

Upload invoices, receipts, scanned PDFs, images and spreadsheets → extract structured invoice data
(OCR + rules + Claude) → validate it → review and correct it → search it (keyword + semantic) →
cross-verify documents against each other (PDF↔PDF, PDF↔Excel).

**🎬 Video overview:** [watch AI_Document_Intelligence.mp4](docs/media/AI_Document_Intelligence.mp4) (18 MB, opens in GitHub's player; use *Download raw file* if it doesn't play inline)

| | |
|---|---|
| **Backend** | Python 3.12, FastAPI, SQLAlchemy 2, RQ (Redis) workers |
| **Processing** | PyMuPDF (digital PDF), RapidOCR / Tesseract (OCR) + OpenCV preprocessing, pandas + openpyxl + xlrd |
| **AI** | Anthropic Claude (`claude-opus-5-5`, structured outputs) + rule-based extractor, with a grounding check; fastembed `bge-small-en-v1.5` embeddings |
| **Storage / search** | PostgreSQL + pgvector (HNSW) + full-text GIN; SQLite fallback for local development |
| **Frontend** | React 19 + TypeScript (Vite) |
| **Docs** | [Architecture](docs/ARCHITECTURE.md) · [Database schema](docs/DATABASE_SCHEMA.md) · [API](docs/API.md) · [Evaluation report](docs/EVALUATION.md) · [Test results](docs/TEST_RESULTS.md) · [AI disclosure & prompts](docs/AI_DISCLOSURE.md) · [Walkthrough script](docs/WALKTHROUGH.md) |

```mermaid
flowchart LR
    UI[React UI] -->|X-API-Key| API[FastAPI]
    API -->|originals| FS[(File storage)]
    API -->|enqueue| R[[Redis / RQ]]
    R --> W[Workers: parse → OCR → segment → extract → validate → index]
    W <-->|JSON schema| C[Claude API]
    W --> PG[(PostgreSQL + pgvector)]
    API --> PG
```

## Features → requirements

| Task | Where |
|---|---|
| 1. Multi-file upload: PDF, JPG, PNG, TIFF, XLSX, XLS, CSV. Digital text, OCR for scans/images, multi-page PDFs, multi-sheet workbooks, multi-frame TIFF, poor-quality images (deskew/denoise/contrast/upscale), damaged files (graceful failure or partial recovery) | `app/processing/` |
| 2. Invoice number, date, supplier, customer, subtotal, tax, total, currency, line items → JSON, with per-field confidence + evidence; missing values stay `null`, model values are checked against the source text | `app/extraction/` |
| 3. Validation: missing fields, bad numbers, duplicates, subtotal/tax/total/line-item inconsistencies; review flag | `app/validation/rules.py` |
| 4. REST API: upload, status, results, search, corrections, reprocess (single + all failed); background jobs | `app/api/`, `app/tasks.py` · OpenAPI at `/docs` |
| 5. Database for metadata, text, results, issues, history (+ corrections, jobs, vectors); keyword filters + semantic + hybrid search | `app/models.py`, `app/search/` |
| 6. UI: upload many files, live progress, inspect data + evidence, validation errors, edit values/line items, approve, search, cross-verify | `frontend/src/` |
| 7. 93 automated tests; evaluation on a labeled dataset with measured accuracy, time, success/failure rate | `backend/tests/`, `backend/evaluation/` |
| Scenario extras: segmentation of ~1000-page batch PDFs into invoices, PDF↔PDF and PDF↔Excel cross-verification, CSV export | `extraction/extractor.py`, `reconcile.py` |

## Quick start A — Docker (production-like)

```bash
cp .env.example .env            # set API_KEYS, POSTGRES_PASSWORD, optionally ANTHROPIC_API_KEY
docker compose up --build
```

* UI: http://localhost:8080 (enter the API key from `.env` in the top-right box)
* API docs: http://localhost:8000/docs
* Scale workers: `docker compose up --scale worker=6`

## Quick start B — local, no Docker (SQLite + in-process jobs)

Needs Python 3.11+ and Node 20+.

```bash
# backend
cd backend
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env                                  # sets API_KEYS=change-me-dev-key
uvicorn app.main:app --reload --port 8000

# frontend (second terminal)
cd frontend
npm install
npm run dev                                           # http://localhost:5173  (proxies /api to :8000)
```

The first OCR and embedding calls load models (RapidOCR models come with the pip package; fastembed
downloads ~70 MB once). Set `EMBEDDING_PROVIDER=hashing` to run fully offline.

**Enable Claude extraction** (optional, recommended for real-world layouts):

```bash
ant auth login        # or: export ANTHROPIC_API_KEY=sk-ant-...
```

With `LLM_MODE=auto` (default) the extractor turns on when credentials are found; `GET /api/health`
shows `llm_enabled`. Without credentials, extraction runs on the rule-based extractor.

**Demo files:** `python -m evaluation.make_samples ../samples` writes one of each type, including a
batch PDF with arithmetic errors, a duplicate, corrupted files and an accounting export for cross-verification.

## Tests and evaluation

```bash
cd backend
pytest -q                                   # 93 tests: parsing, OCR, spreadsheets, extraction, validation, API, failures
python -m evaluation.run_eval               # labeled dataset + 1000-page throughput → docs/EVALUATION.md
python -m evaluation.run_eval --llm         # same, with Claude enabled (needs credentials; costs tokens)
```

Latest results: [docs/TEST_RESULTS.md](docs/TEST_RESULTS.md), [docs/EVALUATION.md](docs/EVALUATION.md).

## API overview

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/documents` | upload one or more files (multipart `files`) → 202 + queued documents / rejected files |
| GET | `/api/documents` | list (filters: status, file_type, filename; pagination) |
| GET | `/api/documents/{id}` | document + extracted invoices + issues |
| GET | `/api/documents/{id}/status` | progress %, stage, error |
| GET | `/api/documents/{id}/results` | structured invoice JSON |
| GET | `/api/documents/{id}/pages` | extracted text per page / sheet (OCR confidence, warnings) |
| GET | `/api/documents/{id}/history` · `/jobs` | processing history, job attempts |
| GET | `/api/documents/{id}/file` | original file |
| POST | `/api/documents/{id}/reprocess` | requeue a document |
| POST | `/api/jobs/reprocess-failed` | requeue all failed documents |
| GET | `/api/jobs` | background jobs (filter by status) |
| DELETE | `/api/documents/{id}` | delete document and its data |
| GET | `/api/invoices` | invoice filters: supplier, customer, number, date range, amount range, currency, needs_review, issue code |
| GET | `/api/invoices/{id}` | invoice + issues + correction history |
| PATCH | `/api/invoices/{id}` | manual corrections (fields and/or line items) → re-validated |
| POST | `/api/invoices/{id}/approve` | close the review |
| GET | `/api/invoices/export.csv` | CSV export |
| GET | `/api/search` | `q`, `mode=keyword|semantic|hybrid` + the invoice filters |
| POST | `/api/reconciliations` | cross-verify two documents |
| GET | `/api/stats` · `/api/health` | dashboard metrics · health |

Full request/response schemas: http://localhost:8000/docs (see also [docs/API.md](docs/API.md)).

## Configuration

All settings are environment variables (see [`backend/app/config.py`](backend/app/config.py) and
`backend/.env.example`). The main ones: `DATABASE_URL`, `QUEUE_BACKEND` (`local`|`redis`), `REDIS_URL`,
`API_KEYS`, `LLM_MODE`, `LLM_MODEL`, `LLM_EFFORT`, `OCR_ENGINE`, `OCR_WORKERS`, `OCR_DPI`,
`OCR_ANGLE_CLS`, `EMBEDDING_PROVIDER`, `MAX_UPLOAD_MB`, `MAX_PDF_PAGES`, `RATE_LIMIT_PER_MINUTE`.

## Project layout

```
backend/
  app/
    api/            REST routers (documents, invoices, search/reconcile/stats)
    processing/     file sniffing, PDF/image parsing, OCR, spreadsheets, pipeline
    extraction/     normalisation, rule extractor, Claude extractor, grounding, hybrid merge, segmentation
    validation/     business rules
    search/         embeddings, chunking, keyword/semantic/hybrid search
    models.py db.py config.py security.py storage.py services.py tasks.py reconcile.py main.py
  tests/            pytest suite
  evaluation/       synthetic labeled data generator, evaluation runner, demo samples
frontend/src/       React pages (Documents, Document detail + invoice editor, Review, Search, Cross-verify)
docs/               architecture, schema, API, evaluation, test results, AI disclosure, walkthrough
docker-compose.yml  postgres+pgvector, redis, api, workers, frontend
```

## Known limitations

* The evaluation dataset is synthetic (generated invoices with fictitious companies, varied layouts and scan
  degradations). It includes a held-out layout the rules were not written for; see the report for the gap.
  Real-world accuracy should be measured on a sample of the company's own documents.
* The rule-based extractor is tuned to common English invoice vocabulary; hybrid mode (Claude) covers other
  layouts and languages.
* Handwriting and rotated (90°/180°) scans are not specifically handled (`OCR_ANGLE_CLS=true` helps with 180°).
* Schema migrations (Alembic) and object storage (S3) are the next production steps; see the security
  checklist in [ARCHITECTURE.md](docs/ARCHITECTURE.md).
