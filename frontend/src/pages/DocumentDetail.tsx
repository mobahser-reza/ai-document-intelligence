import { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, fmtBytes, fmtDate, fmtMoney } from '../api'
import InvoiceEditor from '../components/InvoiceEditor'
import { Card, Empty, ErrorBox, Progress, StatusBadge } from '../components/ui'
import type { DocumentDetail as Doc, Event, PageText, Paged } from '../types'

type Tab = 'invoices' | 'text' | 'history'

export default function DocumentDetail() {
  const { id = '' } = useParams()
  const nav = useNavigate()
  const [doc, setDoc] = useState<Doc | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [tab, setTab] = useState<Tab>('invoices')
  const [selected, setSelected] = useState<string | null>(null)
  const [pages, setPages] = useState<Paged<PageText> | null>(null)
  const [pageNo, setPageNo] = useState(1)
  const [events, setEvents] = useState<Event[]>([])

  const load = useCallback(async () => {
    try {
      const d = await api.document(id)
      setDoc(d)
      setSelected((s) => s ?? d.invoices.find((i) => i.needs_review)?.id ?? d.invoices[0]?.id ?? null)
    } catch (e) {
      setError(e)
    }
  }, [id])

  useEffect(() => { load() }, [load])
  useEffect(() => {
    if (!doc || !['queued', 'processing'].includes(doc.status)) return
    const t = setInterval(load, 1500)
    return () => clearInterval(t)
  }, [doc, load])
  useEffect(() => {
    if (tab === 'text') api.pages(id, pageNo).then(setPages).catch(setError)
    if (tab === 'history') api.history(id).then(setEvents).catch(setError)
  }, [tab, id, pageNo, doc?.status])

  if (!doc) return <ErrorBox error={error} />
  const busy = ['queued', 'processing'].includes(doc.status)

  return (
    <>
      <div className="crumbs"><Link to="/">Documents</Link> / {doc.filename}</div>
      <Card
        title={<>{doc.filename} <StatusBadge status={doc.status} /></>}
        actions={
          <>
            <button className="btn" onClick={() => api.openFile(doc.id).catch(setError)}>Open original</button>
            <button className="btn" disabled={busy} onClick={async () => { await api.reprocess(doc.id); setSelected(null); load() }}>
              Reprocess
            </button>
            <button className="btn btn-danger" disabled={busy} onClick={async () => {
              if (confirm(`Delete ${doc.filename} and its extracted data?`)) { await api.deleteDocument(doc.id); nav('/') }
            }}>Delete</button>
          </>
        }
      >
        <div className="doc-meta">
          <span>{doc.file_type.toUpperCase()} · {fmtBytes(doc.size_bytes)}</span>
          <span>{doc.page_count ?? '—'} page(s){doc.ocr_pages ? `, ${doc.ocr_pages} via OCR` : ''}</span>
          <span>{doc.invoice_count} invoice(s), {doc.needs_review_count} need review</span>
          <span>{doc.processing_ms ? `processed in ${(doc.processing_ms / 1000).toFixed(1)} s` : ''}</span>
          <span>attempts: {doc.attempts}</span>
          <span>semantic index: {doc.semantic_index ?? '—'}</span>
        </div>
        {busy && <><Progress value={doc.progress} status={doc.status} /><div className="muted small">{doc.stage}</div></>}
        {doc.error && <div className="error-box">{doc.error}</div>}
        {doc.duplicate_of && <div className="warn-box">This exact file was uploaded before (<Link to={`/documents/${doc.duplicate_of}`}>open original upload</Link>).</div>}
      </Card>

      <div className="tabs">
        {(['invoices', 'text', 'history'] as Tab[]).map((t) => (
          <button key={t} className={tab === t ? 'active' : ''} onClick={() => setTab(t)}>
            {t === 'invoices' ? `Extracted data (${doc.invoices.length})` : t === 'text' ? 'Extracted text' : 'Processing history'}
          </button>
        ))}
      </div>

      {tab === 'invoices' && (
        doc.invoices.length === 0 ? <Card><Empty>{busy ? 'Processing…' : 'No invoices were extracted from this document.'}</Empty></Card> : (
          <div className="split">
            <aside className="inv-list">
              {doc.invoices.map((inv) => (
                <button key={inv.id} className={`inv-item ${selected === inv.id ? 'active' : ''}`} onClick={() => setSelected(inv.id)}>
                  <div><b>{inv.invoice_number ?? '(no number)'}</b> {inv.needs_review && <span className="dot-warn" title="needs review" />}</div>
                  <div className="muted small">{inv.supplier_name ?? '—'}</div>
                  <div className="small">{fmtMoney(inv.total, inv.currency)} · {inv.issues.length} issue(s)</div>
                </button>
              ))}
            </aside>
            <Card>{selected && <InvoiceEditor key={selected} invoiceId={selected} onChanged={load} />}</Card>
          </div>
        )
      )}

      {tab === 'text' && pages && (
        <Card title={`Extracted text — ${pages.total} page(s)`}>
          {pages.items.map((p) => (
            <div key={p.page_number} className="page-text">
              <div className="page-head">
                {p.sheet_name ? `Sheet "${p.sheet_name}"` : `Page ${p.page_number}`} · {p.method}
                {p.ocr_confidence !== null && p.method === 'ocr' ? ` · OCR confidence ${(p.ocr_confidence * 100).toFixed(0)}%` : ''}
                {p.warnings.length > 0 && <span className="text-warn"> · {p.warnings.join(', ')}</span>}
              </div>
              <pre>{p.text || '(no text)'}</pre>
            </div>
          ))}
          {pages.total > pages.page_size && (
            <div className="pager">
              <button className="btn" disabled={pageNo === 1} onClick={() => setPageNo(pageNo - 1)}>Previous</button>
              <span>{pageNo} / {Math.ceil(pages.total / pages.page_size)}</span>
              <button className="btn" disabled={pageNo * pages.page_size >= pages.total} onClick={() => setPageNo(pageNo + 1)}>Next</button>
            </div>
          )}
        </Card>
      )}

      {tab === 'history' && (
        <Card title="Processing history">
          <ol className="timeline">
            {events.map((e) => (
              <li key={e.id} className={`ev-${e.event_type}`}>
                <span className="small muted">{fmtDate(e.created_at)}</span> <b>{e.event_type}</b> — {e.message}
              </li>
            ))}
          </ol>
        </Card>
      )}
    </>
  )
}
