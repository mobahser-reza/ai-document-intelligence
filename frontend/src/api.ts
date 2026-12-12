import type {
  DocumentDetail, DocumentSummary, Event, Invoice, InvoiceDetail, LineItem, PageText, Paged,
  Reconciliation, SearchHit, Stats,
} from './types'

const BASE = (import.meta.env.VITE_API_URL as string | undefined) ?? ''
const KEY_STORAGE = 'docintel.apiKey'

export const getApiKey = () => localStorage.getItem(KEY_STORAGE) ?? (import.meta.env.VITE_API_KEY as string) ?? ''
export const setApiKey = (k: string) => localStorage.setItem(KEY_STORAGE, k)

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  const key = getApiKey()
  if (key) headers.set('X-API-Key', key)
  if (init.body && !(init.body instanceof FormData)) headers.set('Content-Type', 'application/json')
  const res = await fetch(`${BASE}${path}`, { ...init, headers })
  if (!res.ok) {
    let msg = res.statusText
    try {
      const body = await res.json()
      msg = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail)
    } catch { /* not json */ }
    throw new ApiError(res.status, msg)
  }
  if (res.status === 204) return undefined as T
  return res.json() as Promise<T>
}

const qs = (params: Record<string, unknown>) => {
  const p = new URLSearchParams()
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== '') p.set(k, String(v))
  })
  const s = p.toString()
  return s ? `?${s}` : ''
}

export const api = {
  upload: (files: File[]) => {
    const fd = new FormData()
    files.forEach((f) => fd.append('files', f))
    return request<{ accepted: DocumentSummary[]; rejected: { filename: string; reason: string }[] }>(
      '/api/documents', { method: 'POST', body: fd })
  },
  documents: (params: Record<string, unknown> = {}) =>
    request<Paged<DocumentSummary>>(`/api/documents${qs(params)}`),
  document: (id: string) => request<DocumentDetail>(`/api/documents/${id}`),
  pages: (id: string, page = 1) => request<Paged<PageText>>(`/api/documents/${id}/pages${qs({ page, page_size: 5 })}`),
  history: (id: string) => request<Event[]>(`/api/documents/${id}/history`),
  reprocess: (id: string) => request<DocumentSummary>(`/api/documents/${id}/reprocess`, { method: 'POST' }),
  reprocessFailed: () => request<{ requeued: string[] }>('/api/jobs/reprocess-failed', { method: 'POST' }),
  deleteDocument: (id: string) => request<void>(`/api/documents/${id}`, { method: 'DELETE' }),
  /** Download the original with the API key in a header (never in the URL), then open it. */
  openFile: async (id: string) => {
    const headers = new Headers()
    const key = getApiKey()
    if (key) headers.set('X-API-Key', key)
    const res = await fetch(`${BASE}/api/documents/${id}/file`, { headers })
    if (!res.ok) throw new ApiError(res.status, res.statusText)
    const url = URL.createObjectURL(await res.blob())
    window.open(url, '_blank', 'noopener')
    setTimeout(() => URL.revokeObjectURL(url), 60_000)
  },
  invoices: (params: Record<string, unknown> = {}) => request<Paged<Invoice>>(`/api/invoices${qs(params)}`),
  invoice: (id: string) => request<InvoiceDetail>(`/api/invoices/${id}`),
  correct: (id: string, fields: Record<string, unknown>, line_items?: LineItem[], comment?: string) =>
    request<InvoiceDetail>(`/api/invoices/${id}`, {
      method: 'PATCH', body: JSON.stringify({ fields, line_items, comment }),
    }),
  approve: (id: string, comment?: string) =>
    request<InvoiceDetail>(`/api/invoices/${id}/approve`, { method: 'POST', body: JSON.stringify({ comment }) }),
  search: (params: Record<string, unknown>) =>
    request<{ query: string; mode: string; count: number; took_ms: number; results: SearchHit[] }>(
      `/api/search${qs(params)}`),
  reconcile: (left: string, right: string) =>
    request<Reconciliation>('/api/reconciliations', {
      method: 'POST', body: JSON.stringify({ left_document_id: left, right_document_id: right }),
    }),
  stats: () => request<Stats>('/api/stats'),
  health: () => request<Record<string, unknown>>('/api/health'),
}

export const fmtMoney = (v: number | null | undefined, ccy?: string | null) =>
  v === null || v === undefined ? '—' : `${v.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}${ccy ? ` ${ccy}` : ''}`

export const fmtBytes = (n: number) =>
  n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`

export const fmtDate = (s: string) => new Date(s).toLocaleString()
