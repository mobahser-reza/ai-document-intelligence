export type DocStatus = 'queued' | 'processing' | 'completed' | 'needs_review' | 'failed'

export interface Issue {
  id: number
  code: string
  field: string | null
  severity: 'error' | 'warning' | 'info'
  message: string
  details: Record<string, unknown>
}

export interface LineItem {
  description: string | null
  quantity: number | null
  unit_price: number | null
  amount: number | null
}

export interface Invoice {
  id: string
  document_id: string
  segment_index: number
  page_start: number | null
  page_end: number | null
  source_ref: string | null
  invoice_number: string | null
  invoice_date: string | null
  supplier_name: string | null
  customer_name: string | null
  subtotal: number | null
  tax: number | null
  total: number | null
  currency: string | null
  line_items: LineItem[]
  field_confidence: Record<string, number>
  field_evidence: Record<string, string>
  extraction_method: string
  needs_review: boolean
  review_status: string
  issues: Issue[]
  created_at: string
  updated_at: string
}

export interface Correction {
  id: number
  field: string
  old_value: unknown
  new_value: unknown
  corrected_by: string
  comment: string | null
  created_at: string
}

export interface InvoiceDetail extends Invoice {
  corrections: Correction[]
  filename: string | null
}

export interface DocumentSummary {
  id: string
  filename: string
  file_type: string
  mime_type: string
  size_bytes: number
  status: DocStatus
  progress: number
  stage: string | null
  page_count: number | null
  ocr_pages: number
  error: string | null
  attempts: number
  duplicate_of: string | null
  processing_ms: number | null
  created_at: string
  updated_at: string
  semantic_index: string | null
  invoice_count: number
  issue_count: number
  needs_review_count: number
}

export interface DocumentDetail extends DocumentSummary {
  invoices: Invoice[]
}

export interface PageText {
  page_number: number
  sheet_name: string | null
  method: string
  text: string
  ocr_confidence: number | null
  warnings: string[]
}

export interface Event {
  id: number
  invoice_id: string | null
  event_type: string
  message: string
  data: Record<string, unknown>
  created_at: string
}

export interface Paged<T> {
  total: number
  page: number
  page_size: number
  items: T[]
}

export interface SearchHit {
  document_id: string
  filename: string
  file_type: string
  document_status: string
  invoice_id: string | null
  invoice_number: string | null
  supplier_name: string | null
  customer_name: string | null
  invoice_date: string | null
  total: number | null
  currency: string | null
  needs_review: boolean | null
  page_number: number | null
  snippet: string
  score: number
  keyword_score: number | null
  semantic_score: number | null
}

export interface Stats {
  documents: number
  by_status: Record<string, number>
  by_file_type: Record<string, number>
  invoices: number
  needs_review: number
  issues_by_code: Record<string, number>
  pages_processed: number
  avg_processing_ms: number | null
  success_rate: number | null
  failure_rate: number | null
  jobs_running: number
  llm_enabled: boolean
  embedding_model: string | null
}

export interface ReconRow {
  status: 'matched' | 'mismatch' | 'missing_in_left' | 'missing_in_right'
  matched_by?: string
  invoice_number: string | null
  left: Record<string, unknown> | null
  right: Record<string, unknown> | null
  differences: { field: string; left: unknown; right: unknown; difference?: number }[]
}

export interface Reconciliation {
  id: string
  created_at: string
  summary: Record<string, number | string | boolean>
  results: ReconRow[]
}
