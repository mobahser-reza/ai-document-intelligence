import { useEffect, useMemo, useState } from 'react'
import { api, fmtDate, fmtMoney } from '../api'
import type { Invoice, InvoiceDetail, LineItem } from '../types'
import { Confidence, ErrorBox, SeverityBadge, StatusBadge } from './ui'

const FIELDS: { key: keyof Invoice; label: string; type?: string }[] = [
  { key: 'invoice_number', label: 'Invoice number' },
  { key: 'invoice_date', label: 'Invoice date', type: 'date' },
  { key: 'supplier_name', label: 'Supplier' },
  { key: 'customer_name', label: 'Customer' },
  { key: 'subtotal', label: 'Subtotal', type: 'number' },
  { key: 'tax', label: 'Tax', type: 'number' },
  { key: 'total', label: 'Total', type: 'number' },
  { key: 'currency', label: 'Currency' },
]

type Draft = Record<string, string>

const toDraft = (inv: Invoice): Draft =>
  Object.fromEntries(FIELDS.map((f) => [f.key, inv[f.key] === null || inv[f.key] === undefined ? '' : String(inv[f.key])]))

const numOrNull = (v: unknown) => (v === '' || v === null || v === undefined ? null : Number(v))

export default function InvoiceEditor({ invoiceId, onChanged }: { invoiceId: string; onChanged: () => void }) {
  const [inv, setInv] = useState<InvoiceDetail | null>(null)
  const [draft, setDraft] = useState<Draft>({})
  const [items, setItems] = useState<LineItem[]>([])
  const [comment, setComment] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [saved, setSaved] = useState('')

  const reset = (d: InvoiceDetail) => {
    setInv(d)
    setDraft(toDraft(d))
    setItems(d.line_items.map((li) => ({ ...li })))
  }

  useEffect(() => {
    api.invoice(invoiceId).then(reset).catch(setError)
  }, [invoiceId])

  const changedFields = useMemo(() => {
    if (!inv) return {}
    const orig = toDraft(inv)
    return Object.fromEntries(Object.entries(draft).filter(([k, v]) => v !== orig[k]).map(([k, v]) => [k, v === '' ? null : v]))
  }, [draft, inv])
  const itemsChanged = inv ? JSON.stringify(items) !== JSON.stringify(inv.line_items) : false
  const dirty = Object.keys(changedFields).length > 0 || itemsChanged

  if (!inv) return <ErrorBox error={error} />

  const issuesFor = (field: string) => inv.issues.filter((i) => i.field === field)
  const itemsSum = items.reduce((s, li) => s + (Number(li.amount) || 0), 0)

  const save = async () => {
    setSaving(true)
    setError(null)
    try {
      const cleanItems = itemsChanged
        ? items.map((li) => ({ description: li.description || null, quantity: numOrNull(li.quantity),
            unit_price: numOrNull(li.unit_price), amount: numOrNull(li.amount) }))
        : undefined
      const d = await api.correct(inv.id, changedFields, cleanItems, comment || undefined)
      reset(d)
      setComment('')
      setSaved('Corrections saved and re-validated')
      onChanged()
    } catch (e) {
      setError(e)
    } finally {
      setSaving(false)
    }
  }

  const approve = async () => {
    try {
      reset(await api.approve(inv.id, comment || undefined))
      setSaved('Invoice approved')
      onChanged()
    } catch (e) {
      setError(e)
    }
  }

  const setItem = (i: number, key: keyof LineItem, value: string) =>
    setItems(items.map((li, j) => (j === i ? { ...li, [key]: key === 'description' ? value : (value as unknown as number) } : li)))

  return (
    <div className="invoice-editor">
      <div className="inv-meta">
        <StatusBadge status={inv.needs_review ? 'needs_review' : 'completed'} />
        <StatusBadge status={inv.review_status} />
        <span className="muted small">
          method: <b>{inv.extraction_method}</b>
          {inv.page_start ? ` · pages ${inv.page_start}${inv.page_end && inv.page_end !== inv.page_start ? `–${inv.page_end}` : ''}` : ''}
          {inv.source_ref ? ` · ${inv.source_ref}` : ''}
        </span>
      </div>

      {inv.issues.length > 0 && (
        <div className="issues">
          <h3>Validation ({inv.issues.length})</h3>
          <ul>
            {inv.issues.map((i) => (
              <li key={i.id}><SeverityBadge severity={i.severity} /> <code>{i.code}</code> {i.message}</li>
            ))}
          </ul>
        </div>
      )}

      <div className="field-grid">
        {FIELDS.map((f) => {
          const iss = issuesFor(f.key)
          const sev = iss.some((i) => i.severity === 'error') ? 'error' : iss.length ? 'warning' : ''
          return (
            <label key={f.key} className={`field ${sev ? `field-${sev}` : ''}`}>
              <span className="field-label">
                {f.label} <Confidence value={inv.field_confidence[f.key]} />
              </span>
              <input
                type={f.type === 'number' ? 'text' : f.type ?? 'text'}
                inputMode={f.type === 'number' ? 'decimal' : undefined}
                value={draft[f.key] ?? ''}
                placeholder="not found"
                onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })}
              />
              {inv.field_evidence[f.key] && (
                <span className="evidence" title="Text the value was extracted from">“{inv.field_evidence[f.key]}”</span>
              )}
            </label>
          )
        })}
      </div>

      <h3>Line items <span className="muted small">sum {fmtMoney(itemsSum, inv.currency)}</span></h3>
      <table className="table compact">
        <thead><tr><th>Description</th><th>Qty</th><th>Unit price</th><th>Amount</th><th /></tr></thead>
        <tbody>
          {items.map((li, i) => (
            <tr key={i}>
              <td><input value={li.description ?? ''} onChange={(e) => setItem(i, 'description', e.target.value)} /></td>
              <td><input className="num" value={li.quantity ?? ''} onChange={(e) => setItem(i, 'quantity', e.target.value)} /></td>
              <td><input className="num" value={li.unit_price ?? ''} onChange={(e) => setItem(i, 'unit_price', e.target.value)} /></td>
              <td><input className="num" value={li.amount ?? ''} onChange={(e) => setItem(i, 'amount', e.target.value)} /></td>
              <td><button className="btn-link" onClick={() => setItems(items.filter((_, j) => j !== i))} title="Remove line">✕</button></td>
            </tr>
          ))}
          {items.length === 0 && <tr><td colSpan={5} className="muted">No line items extracted</td></tr>}
        </tbody>
      </table>
      <button className="btn-link" onClick={() => setItems([...items, { description: '', quantity: null, unit_price: null, amount: null }])}>
        + Add line
      </button>

      {inv.field_evidence._notes && <p className="muted small">Notes: {inv.field_evidence._notes}</p>}

      <div className="editor-actions">
        <input placeholder="Comment (optional)" value={comment} onChange={(e) => setComment(e.target.value)} />
        <button className="btn" disabled={!dirty} onClick={() => reset(inv)}>Discard</button>
        <button className="btn btn-primary" disabled={!dirty || saving} onClick={save}>{saving ? 'Saving…' : 'Save corrections'}</button>
        <button className="btn btn-success" disabled={dirty || inv.review_status === 'approved'} onClick={approve}>Approve</button>
      </div>
      {saved && <div className="ok-box">{saved}</div>}
      <ErrorBox error={error} />

      {inv.corrections.length > 0 && (
        <details className="corrections">
          <summary>Correction history ({inv.corrections.length})</summary>
          <table className="table compact">
            <thead><tr><th>When</th><th>Field</th><th>Old</th><th>New</th><th>By</th><th>Comment</th></tr></thead>
            <tbody>
              {inv.corrections.map((c) => (
                <tr key={c.id}>
                  <td className="small">{fmtDate(c.created_at)}</td><td>{c.field}</td>
                  <td className="small">{JSON.stringify(c.old_value)}</td><td className="small">{JSON.stringify(c.new_value)}</td>
                  <td>{c.corrected_by}</td><td>{c.comment}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      )}
    </div>
  )
}
