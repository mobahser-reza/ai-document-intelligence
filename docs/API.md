# API reference

Generated from the FastAPI OpenAPI spec ([openapi.json](openapi.json)). Interactive docs: `http://localhost:8000/docs`.

All `/api/*` endpoints except `/api/health` require the `X-API-Key` header (when `API_KEYS` is set).

| Method | Path | Summary | Parameters |
|---|---|---|---|
| POST | `/api/documents` | Upload one or more documents (PDF, JPG, PNG, TIFF, XLSX, XLS, CSV) | body: multipart/form-data |
| GET | `/api/documents` | List documents with filters | `status`, `file_type`, `q`, `page`, `page_size` |
| GET | `/api/documents/{doc_id}` | Get Document |  |
| DELETE | `/api/documents/{doc_id}` | Delete Document |  |
| GET | `/api/documents/{doc_id}/status` | Document Status |  |
| GET | `/api/documents/{doc_id}/results` | Extracted structured invoices with validation issues |  |
| GET | `/api/documents/{doc_id}/pages` | Extracted text per page/sheet | `page`, `page_size` |
| GET | `/api/documents/{doc_id}/history` | Document History |  |
| GET | `/api/documents/{doc_id}/jobs` | Document Jobs |  |
| GET | `/api/documents/{doc_id}/file` | Download the original file |  |
| POST | `/api/documents/{doc_id}/reprocess` | Re-run processing (e.g. a failed job) |  |
| POST | `/api/jobs/reprocess-failed` | Requeue every failed document | `limit` |
| GET | `/api/jobs` | List background jobs | `status`, `page`, `page_size` |
| GET | `/api/invoices` | List invoices (keyword filters) | `supplier`, `customer`, `invoice_number`, `currency`, `date_from`, `date_to`, `min_total`, `max_total`, `needs_review`, `q`, `issue_code`, `page`, `page_size` |
| GET | `/api/invoices/export.csv` | Export filtered invoices as CSV | `supplier`, `currency`, `date_from`, `date_to`, `needs_review` |
| GET | `/api/invoices/{invoice_id}` | Get Invoice |  |
| PATCH | `/api/invoices/{invoice_id}` | Manually correct extracted values | body: application/json |
| POST | `/api/invoices/{invoice_id}/approve` | Approve an invoice after review (clears needs_review) | body: application/json |
| POST | `/api/invoices/{invoice_id}/revalidate` | Revalidate Invoice |  |
| GET | `/api/search` | Keyword, semantic or hybrid search over processed documents | `q`, `mode`, `supplier`, `customer`, `invoice_number`, `date_from`, `date_to`, `min_total`, `max_total`, `currency`, `file_type`, `status`, `needs_review`, `limit` |
| POST | `/api/reconciliations` | Cross-verify two documents (PDF-PDF, PDF-Excel, ...) | body: application/json |
| GET | `/api/reconciliations` | List Reconciliations | `limit` |
| GET | `/api/reconciliations/{rec_id}` | Get Reconciliation |  |
| GET | `/api/stats` | Dashboard metrics |  |
| GET | `/api/health` | Health |  |

## Example

```bash
curl -H 'X-API-Key: $KEY' -F files=@invoice.pdf -F files=@export.xlsx http://localhost:8000/api/documents
curl -H 'X-API-Key: $KEY' http://localhost:8000/api/documents/<id>/status
curl -H 'X-API-Key: $KEY' http://localhost:8000/api/documents/<id>/results
curl -H 'X-API-Key: $KEY' -X PATCH -H 'Content-Type: application/json' \
     -d '{"fields": {"total": "1,250.00"}, "comment": "fixed OCR error"}' http://localhost:8000/api/invoices/<invoice_id>
curl -H 'X-API-Key: $KEY' 'http://localhost:8000/api/search?q=toner&mode=hybrid&min_total=100'
```

## Result JSON (one invoice)

```json
{
 "invoice_number": "INV-104233",
 "invoice_date": "2025-03-14",
 "supplier_name": "Bluepeak Office Supplies Ltd",
 "customer_name": "Maplecrest Holdings",
 "subtotal": 420.0,
 "tax": 63.0,
 "total": 483.0,
 "currency": "USD",
 "line_items": [
  {
   "description": "A4 Copy Paper (box)",
   "quantity": 10.0,
   "unit_price": 25.0,
   "amount": 250.0
  }
 ],
 "field_confidence": {
  "invoice_number": 0.9,
  "total": 0.97
 },
 "field_evidence": {
  "total": "Grand Total    USD 483.00"
 },
 "extraction_method": "hybrid",
 "needs_review": false,
 "issues": []
}
```
