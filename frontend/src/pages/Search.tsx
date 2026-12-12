import { useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { api, fmtMoney } from '../api'
import { Card, Empty, ErrorBox, StatusBadge } from '../components/ui'
import type { SearchHit } from '../types'

const EMPTY = { supplier: '', customer: '', invoice_number: '', date_from: '', date_to: '', min_total: '',
  max_total: '', currency: '', file_type: '', needs_review: '' }

export default function Search() {
  const [q, setQ] = useState('')
  const [mode, setMode] = useState('hybrid')
  const [f, setF] = useState(EMPTY)
  const [hits, setHits] = useState<SearchHit[] | null>(null)
  const [took, setTook] = useState(0)
  const [error, setError] = useState<unknown>(null)

  const run = async (e?: FormEvent) => {
    e?.preventDefault()
    try {
      const r = await api.search({ q, mode, ...f, limit: 50 })
      setHits(r.results)
      setTook(r.took_ms)
      setError(null)
    } catch (err) {
      setError(err)
    }
  }
  const field = (k: keyof typeof EMPTY, label: string, type = 'text') => (
    <label className="filter">
      <span>{label}</span>
      <input type={type} value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} />
    </label>
  )

  return (
    <>
      <Card title="Search processed documents">
        <form onSubmit={run} className="search-form">
          <div className="search-row">
            <input className="search-input" autoFocus placeholder='e.g. "office chairs from last spring", INV-1042, toner…'
              value={q} onChange={(e) => setQ(e.target.value)} />
            <select value={mode} onChange={(e) => setMode(e.target.value)} title="Search mode">
              <option value="hybrid">Hybrid (keyword + semantic)</option>
              <option value="keyword">Keyword</option>
              <option value="semantic">Semantic</option>
            </select>
            <button className="btn btn-primary" type="submit">Search</button>
          </div>
          <div className="filters">
            {field('supplier', 'Supplier')}
            {field('customer', 'Customer')}
            {field('invoice_number', 'Invoice #')}
            {field('date_from', 'Date from', 'date')}
            {field('date_to', 'Date to', 'date')}
            {field('min_total', 'Min total', 'number')}
            {field('max_total', 'Max total', 'number')}
            {field('currency', 'Currency')}
            <label className="filter"><span>File type</span>
              <select value={f.file_type} onChange={(e) => setF({ ...f, file_type: e.target.value })}>
                <option value="">any</option>{['pdf', 'image', 'xlsx', 'xls', 'csv'].map((t) => <option key={t}>{t}</option>)}
              </select>
            </label>
            <label className="filter"><span>Review</span>
              <select value={f.needs_review} onChange={(e) => setF({ ...f, needs_review: e.target.value })}>
                <option value="">any</option><option value="true">needs review</option><option value="false">ok</option>
              </select>
            </label>
            <button type="button" className="btn-link" onClick={() => setF(EMPTY)}>clear filters</button>
          </div>
        </form>
      </Card>
      <ErrorBox error={error} />
      {hits && (
        <Card title={`${hits.length} result(s) · ${took} ms`}>
          {hits.length === 0 ? <Empty>No matches.</Empty> : (
            <ul className="results">
              {hits.map((h) => (
                <li key={`${h.document_id}-${h.invoice_id}`}>
                  <div className="result-head">
                    <Link to={`/documents/${h.document_id}`}><b>{h.invoice_number ?? h.filename}</b></Link>
                    <span className="muted small">{h.filename}{h.page_number ? ` · p.${h.page_number}` : ''}</span>
                    <StatusBadge status={h.needs_review ? 'needs_review' : h.document_status} />
                    <span className="score" title={`keyword ${h.keyword_score ?? '-'} / semantic ${h.semantic_score ?? '-'}`}>
                      score {h.score.toFixed(3)}
                    </span>
                  </div>
                  <div className="small">{h.supplier_name ?? '—'} → {h.customer_name ?? '—'} · {h.invoice_date ?? '—'} · <b>{fmtMoney(h.total, h.currency)}</b></div>
                  <div className="snippet">{h.snippet}</div>
                </li>
              ))}
            </ul>
          )}
        </Card>
      )}
    </>
  )
}
