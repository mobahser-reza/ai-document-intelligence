import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, fmtMoney } from '../api'
import { Card, Empty, ErrorBox, SeverityBadge } from '../components/ui'
import type { Invoice } from '../types'

export default function Review() {
  const [items, setItems] = useState<Invoice[]>([])
  const [total, setTotal] = useState(0)
  const [code, setCode] = useState('')
  const [error, setError] = useState<unknown>(null)

  useEffect(() => {
    api.invoices({ needs_review: true, issue_code: code, page_size: 100 })
      .then((r) => { setItems(r.items); setTotal(r.total) })
      .catch(setError)
  }, [code])

  return (
    <Card
      title={`Review queue (${total})`}
      actions={
        <select value={code} onChange={(e) => setCode(e.target.value)}>
          <option value="">All issue types</option>
          {['missing_field', 'total_mismatch', 'line_items_mismatch', 'duplicate_invoice', 'possible_duplicate',
            'low_confidence', 'tax_exceeds_subtotal', 'invalid_currency', 'future_date', 'source_document_damaged']
            .map((c) => <option key={c} value={c}>{c}</option>)}
        </select>
      }
    >
      <ErrorBox error={error} />
      {items.length === 0 ? <Empty>Nothing to review 🎉</Empty> : (
        <table className="table">
          <thead><tr><th>Invoice</th><th>Supplier</th><th>Date</th><th>Total</th><th>Issues</th><th /></tr></thead>
          <tbody>
            {items.map((i) => (
              <tr key={i.id}>
                <td><b>{i.invoice_number ?? '(missing)'}</b><div className="muted small">{i.extraction_method}</div></td>
                <td>{i.supplier_name ?? '—'}</td>
                <td>{i.invoice_date ?? '—'}</td>
                <td>{fmtMoney(i.total, i.currency)}</td>
                <td>
                  {i.issues.filter((x) => x.severity !== 'info').slice(0, 4).map((x) => (
                    <div key={x.id} className="small"><SeverityBadge severity={x.severity} /> {x.message}</div>
                  ))}
                  {i.issues.length > 4 && <div className="muted small">+{i.issues.length - 4} more</div>}
                </td>
                <td><Link className="btn" to={`/documents/${i.document_id}`}>Review</Link></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  )
}
