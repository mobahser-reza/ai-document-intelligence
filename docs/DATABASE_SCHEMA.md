# Database schema

Defined in [`backend/app/models.py`](../backend/app/models.py). PostgreSQL (pgvector) in production,
SQLite for local development: the same models serve both.

```mermaid
erDiagram
    documents ||--o{ document_pages : "has"
    documents ||--o{ invoices : "contains"
    documents ||--o{ jobs : "processed by"
    documents ||--o{ processing_events : "history"
    documents ||--o{ text_chunks : "indexed as"
    invoices ||--o{ validation_issues : "flagged with"
    invoices ||--o{ corrections : "corrected by"
    invoices ||--o{ text_chunks : "summary chunk"
    documents ||--o{ reconciliations : "left / right"

    documents {
        varchar id PK "uuid"
        varchar filename
        varchar file_type "pdf|image|xlsx|xls|csv"
        varchar mime_type
        int size_bytes
        varchar sha256 "file-level duplicate detection"
        varchar storage_path
        varchar status "queued|processing|completed|needs_review|failed"
        int progress "0-100"
        varchar stage
        int page_count
        int ocr_pages
        text error
        int attempts
        varchar duplicate_of "id of identical earlier upload"
        int processing_ms
        json meta "semantic_index state, damaged flag"
        timestamptz created_at
        timestamptz started_at
        timestamptz finished_at
    }
    document_pages {
        int id PK
        varchar document_id FK
        int page_number
        varchar sheet_name
        varchar method "digital|ocr|spreadsheet|failed"
        text text "extracted text"
        float ocr_confidence
        json warnings "deskewed, low_contrast, repaired..."
    }
    invoices {
        varchar id PK
        varchar document_id FK
        int segment_index
        int page_start
        int page_end
        varchar source_ref "Sheet!rows 3-7"
        varchar invoice_number
        varchar invoice_number_norm "indexed, for duplicates"
        varchar invoice_date "ISO yyyy-mm-dd"
        varchar supplier_name
        varchar customer_name
        numeric subtotal
        numeric tax
        numeric total
        varchar currency "ISO 4217"
        json line_items "description, quantity, unit_price, amount"
        json field_confidence
        json field_evidence "source quote per field"
        varchar extraction_method "rules|llm|hybrid|spreadsheet"
        bool needs_review
        varchar review_status "pending|corrected|approved"
    }
    validation_issues {
        int id PK
        varchar invoice_id FK
        varchar document_id
        varchar code
        varchar field
        varchar severity "error|warning|info"
        text message
        json details
    }
    corrections {
        int id PK
        varchar invoice_id FK
        varchar field
        json old_value
        json new_value
        varchar corrected_by
        text comment
        timestamptz created_at
    }
    jobs {
        varchar id PK
        varchar document_id FK
        varchar kind "process|reprocess"
        varchar status "queued|running|succeeded|failed"
        int attempt
        text error
        varchar queue_job_id "RQ id"
        int duration_ms
    }
    processing_events {
        int id PK
        varchar document_id FK
        varchar invoice_id
        varchar event_type "uploaded|queued|started|segmented|completed|failed|corrected|approved|indexed"
        text message
        json data
        timestamptz created_at
    }
    text_chunks {
        int id PK
        varchar document_id FK
        varchar invoice_id
        int page_number
        int chunk_index "-1 = invoice summary"
        text content
        vector embedding "vector(384)"
        varchar embedding_model
    }
    reconciliations {
        varchar id PK
        varchar left_document_id FK
        varchar right_document_id FK
        json summary
        json results
    }
```

## Indexes

| Table | Index | Purpose |
|---|---|---|
| documents | status, file_type, sha256, created_at | list filters, duplicate files |
| invoices | document_id, invoice_number, invoice_number_norm, invoice_date, supplier_name, total, needs_review | keyword filters, duplicate detection, review queue |
| validation_issues | invoice_id, document_id, code | issue filters |
| text_chunks | `hnsw (embedding vector_cosine_ops)` (PG) | semantic search (ANN) |
| text_chunks | `gin (to_tsvector('english', content))` (PG) | keyword / full-text search |

## Notes

* Amounts are `NUMERIC(18,4)`, not floats, so stored values are exact.
* Dates are stored as ISO strings, which sort and compare correctly and keep "unknown" (`NULL`) explicit.
* All child rows cascade on document delete.
* Schema is created at startup (`init_db`, guarded by an advisory lock on PostgreSQL). Alembic migrations are the
  next step before schema changes reach production.
