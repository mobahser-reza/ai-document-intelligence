import { useEffect, useState } from 'react'
import { api, fmtMoney } from '../api'
import { Card, ErrorBox, Stat, StatusBadge } from '../components/ui'
import type { DocumentSummary, Reconciliation } from '../types'

const show = (v: unknown) => (v === null || v === undefined ? '—' : typeof v === 'number' ? fmtMoney(v) : String(v))

export default function Reconcile() {
  const [docs, setDocs] = useState<DocumentSummary[]>([])
  const [left, setLeft] = useState('')
  const [right, setRight] = useState('')
  const [res, setRes] = useState<Reconciliation | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [onlyProblems, setOnlyProblems] = useState(false)

  useEffect(() => {
    api.documents({ page_size: 200 }).then((r) =>
      setDocs(r.items.filter((d) => d.status === 'completed' || d.status === 'needs_review'))).catch(setError)
  }, [])

  const run = async () => {
    setError(null)
    try { setRes(await api.reconcile(left, right)) } catch (e) { setError(e) }
  }
  const s = res?.summary
  const rows = res?.results.filter((r) => !onlyProblems || r.status !== 'matched') ?? []
  const opt = (d: DocumentSummary) => <option key={d.id} value={d.id}>{d.filename} ({d.invoice_count} inv.)</option>

  return (
    <>
      <Card title="Cross-verification">
        <p className="muted">Compare the invoices of two processed documents — e.g. a PDF batch against the accounting
          export (Excel/CSV), or two PDFs. Invoices are matched by invoice number (fallback: supplier + date + total) and
          every field is compared.</p>
        <div className="recon-form">
          <label>Left document<select value={left} onChange={(e) => setLeft(e.target.value)}><option value="">choose…</option>{docs.map(opt)}</select></label>
          <label>Right document<select value={right} onChange={(e) => setRight(e.target.value)}><option value="">choose…</option>{docs.map(opt)}</select></label>
          <button className="btn btn-primary" disabled={!left || !right || left === right} onClick={run}>Compare</button>
        </div>
        <ErrorBox error={error} />
      </Card>
      {res && s && (
        <Card title={s.fully_reconciled ? '✅ Fully reconciled' : 'Differences found'}
          actions={<label className="small"><input type="checkbox" checked={onlyProblems} onChange={(e) => setOnlyProblems(e.target.checked)} /> only problems</label>}>
          <div className="stats">
            <Stat label="Matched" value={String(s.matched)} />
            <Stat label="Mismatched" value={String(s.mismatched)} />
            <Stat label={`Only in ${s.left_filename}`} value={String(s.missing_in_right)} />
            <Stat label={`Only in ${s.right_filename}`} value={String(s.missing_in_left)} />
            <Stat label="Total difference" value={fmtMoney(Number(s.total_difference))} hint={`${fmtMoney(Number(s.left_total))} vs ${fmtMoney(Number(s.right_total))}`} />
          </div>
          <table className="table">
            <thead><tr><th>Invoice</th><th>Status</th><th>Left</th><th>Right</th><th>Differences</th></tr></thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i}>
                  <td><b>{r.invoice_number ?? '—'}</b>{r.matched_by && r.matched_by !== 'invoice_number' && <div className="muted small">matched by {r.matched_by}</div>}</td>
                  <td><StatusBadge status={r.status} /></td>
                  <td className="small">{r.left ? fmtMoney(r.left.total as number, r.left.currency as string) : '—'}</td>
                  <td className="small">{r.right ? fmtMoney(r.right.total as number, r.right.currency as string) : '—'}</td>
                  <td className="small">
                    {r.differences.map((d, j) => (
                      <div key={j}><b>{d.field}</b>: {show(d.left)} → {show(d.right)}{d.difference !== undefined ? ` (Δ ${d.difference})` : ''}</div>
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
    </>
  )
}
