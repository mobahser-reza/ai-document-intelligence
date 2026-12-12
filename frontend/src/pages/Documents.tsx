import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, fmtBytes, fmtDate } from '../api'
import { Card, Empty, ErrorBox, Progress, Stat, StatusBadge } from '../components/ui'
import type { DocumentSummary, Stats } from '../types'

const ACCEPT = '.pdf,.jpg,.jpeg,.png,.tif,.tiff,.xlsx,.xls,.csv'
const ACTIVE = new Set(['queued', 'processing'])

export default function Documents() {
  const [docs, setDocs] = useState<DocumentSummary[]>([])
  const [total, setTotal] = useState(0)
  const [stats, setStats] = useState<Stats | null>(null)
  const [status, setStatus] = useState('')
  const [fileType, setFileType] = useState('')
  const [q, setQ] = useState('')
  const [page, setPage] = useState(1)
  const [error, setError] = useState<unknown>(null)
  const [uploading, setUploading] = useState(false)
  const [rejected, setRejected] = useState<{ filename: string; reason: string }[]>([])
  const [drag, setDrag] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)

  const load = useCallback(async () => {
    try {
      const [d, s] = await Promise.all([
        api.documents({ status, file_type: fileType, q, page, page_size: 25 }),
        api.stats(),
      ])
      setDocs(d.items)
      setTotal(d.total)
      setStats(s)
      setError(null)
    } catch (e) {
      setError(e)
    }
  }, [status, fileType, q, page])

  useEffect(() => { load() }, [load])

  // poll while anything is queued/processing
  const busy = docs.some((d) => ACTIVE.has(d.status))
  useEffect(() => {
    if (!busy) return
    const t = setInterval(load, 1500)
    return () => clearInterval(t)
  }, [busy, load])

  const upload = async (files: FileList | File[]) => {
    const list = Array.from(files)
    if (!list.length) return
    setUploading(true)
    setRejected([])
    try {
      const res = await api.upload(list)
      setRejected(res.rejected)
      setPage(1)
      await load()
    } catch (e) {
      setError(e)
    } finally {
      setUploading(false)
      if (inputRef.current) inputRef.current.value = ''
    }
  }

  const failed = stats?.by_status?.failed ?? 0

  return (
    <>
      {stats && (
        <div className="stats">
          <Stat label="Documents" value={stats.documents} />
          <Stat label="Invoices extracted" value={stats.invoices} />
          <Stat label="Need review" value={stats.needs_review} />
          <Stat label="Pages processed" value={stats.pages_processed.toLocaleString()} />
          <Stat label="Success rate" value={stats.success_rate === null ? '—' : `${(stats.success_rate * 100).toFixed(1)}%`} />
          <Stat label="Avg processing" value={stats.avg_processing_ms ? `${(stats.avg_processing_ms / 1000).toFixed(1)} s` : '—'}
            hint={stats.llm_enabled ? 'Claude + rules' : 'rules only (LLM off)'} />
        </div>
      )}

      <Card title="Upload documents">
        <div
          className={`dropzone ${drag ? 'drag' : ''}`}
          onDragOver={(e) => { e.preventDefault(); setDrag(true) }}
          onDragLeave={() => setDrag(false)}
          onDrop={(e) => { e.preventDefault(); setDrag(false); upload(e.dataTransfer.files) }}
          onClick={() => inputRef.current?.click()}
          role="button"
          tabIndex={0}
        >
          <input ref={inputRef} type="file" multiple accept={ACCEPT} hidden onChange={(e) => e.target.files && upload(e.target.files)} />
          <strong>{uploading ? 'Uploading…' : 'Drop files here or click to choose'}</strong>
          <span>PDF (digital or scanned), JPG, PNG, TIFF, XLSX, XLS, CSV — multiple files at once</span>
        </div>
        {rejected.length > 0 && (
          <div className="error-box">
            {rejected.map((r) => <div key={r.filename}><b>{r.filename}</b>: {r.reason}</div>)}
          </div>
        )}
      </Card>

      <Card
        title={`Documents (${total})`}
        actions={
          <>
            <input placeholder="Filename…" value={q} onChange={(e) => { setQ(e.target.value); setPage(1) }} />
            <select value={status} onChange={(e) => { setStatus(e.target.value); setPage(1) }}>
              <option value="">All statuses</option>
              {['queued', 'processing', 'completed', 'needs_review', 'failed'].map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
            <select value={fileType} onChange={(e) => { setFileType(e.target.value); setPage(1) }}>
              <option value="">All types</option>
              {['pdf', 'image', 'xlsx', 'xls', 'csv'].map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
            {failed > 0 && (
              <button className="btn" onClick={async () => { await api.reprocessFailed(); load() }}>
                Retry {failed} failed
              </button>
            )}
          </>
        }
      >
        <ErrorBox error={error} />
        {docs.length === 0 ? <Empty>No documents yet. Upload some files above.</Empty> : (
          <table className="table">
            <thead>
              <tr>
                <th>File</th><th>Type</th><th>Status</th><th style={{ width: 180 }}>Progress</th>
                <th>Pages</th><th>Invoices</th><th>Review</th><th>Time</th><th>Uploaded</th>
              </tr>
            </thead>
            <tbody>
              {docs.map((d) => (
                <tr key={d.id}>
                  <td>
                    <Link to={`/documents/${d.id}`}>{d.filename}</Link>
                    <div className="muted small">{fmtBytes(d.size_bytes)}{d.duplicate_of ? ' · duplicate file' : ''}</div>
                    {d.error && <div className="text-error small">{d.error}</div>}
                  </td>
                  <td>{d.file_type}</td>
                  <td><StatusBadge status={d.status} /></td>
                  <td>
                    <Progress value={d.progress} status={d.status} />
                    <div className="muted small">{d.stage}</div>
                  </td>
                  <td>{d.page_count ?? '—'}{d.ocr_pages ? <span className="muted small"> ({d.ocr_pages} OCR)</span> : null}</td>
                  <td>{d.invoice_count}</td>
                  <td>{d.needs_review_count ? <span className="text-warn">{d.needs_review_count}</span> : '0'}</td>
                  <td>{d.processing_ms ? `${(d.processing_ms / 1000).toFixed(1)} s` : '—'}</td>
                  <td className="small">{fmtDate(d.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {total > 25 && (
          <div className="pager">
            <button className="btn" disabled={page === 1} onClick={() => setPage(page - 1)}>Previous</button>
            <span>Page {page} of {Math.ceil(total / 25)}</span>
            <button className="btn" disabled={page * 25 >= total} onClick={() => setPage(page + 1)}>Next</button>
          </div>
        )}
      </Card>
    </>
  )
}
