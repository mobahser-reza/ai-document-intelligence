import type { ReactNode } from 'react'

const STATUS_LABEL: Record<string, string> = {
  queued: 'Queued',
  processing: 'Processing',
  completed: 'Completed',
  needs_review: 'Needs review',
  failed: 'Failed',
  matched: 'Matched',
  mismatch: 'Mismatch',
  missing_in_left: 'Missing in left',
  missing_in_right: 'Missing in right',
  approved: 'Approved',
  corrected: 'Corrected',
  pending: 'Pending',
}

export function StatusBadge({ status }: { status: string }) {
  return <span className={`badge badge-${status}`}>{STATUS_LABEL[status] ?? status}</span>
}

export function SeverityBadge({ severity }: { severity: string }) {
  return <span className={`badge sev-${severity}`}>{severity}</span>
}

export function Progress({ value, status }: { value: number; status: string }) {
  return (
    <div className="progress" aria-label={`progress ${value}%`}>
      <div className={`progress-bar progress-${status}`} style={{ width: `${Math.max(2, value)}%` }} />
    </div>
  )
}

export function Confidence({ value }: { value: number | undefined }) {
  if (value === undefined) return null
  const level = value >= 0.85 ? 'high' : value >= 0.6 ? 'mid' : 'low'
  return (
    <span className={`conf conf-${level}`} title={`extraction confidence ${(value * 100).toFixed(0)}%`}>
      {(value * 100).toFixed(0)}%
    </span>
  )
}

export function Card({ title, children, actions }: { title?: ReactNode; children: ReactNode; actions?: ReactNode }) {
  return (
    <section className="card">
      {(title || actions) && (
        <header className="card-head">
          {title && <h2>{title}</h2>}
          {actions && <div className="card-actions">{actions}</div>}
        </header>
      )}
      {children}
    </section>
  )
}

export function Stat({ label, value, hint }: { label: string; value: ReactNode; hint?: string }) {
  return (
    <div className="stat">
      <div className="stat-value">{value}</div>
      <div className="stat-label">{label}</div>
      {hint && <div className="stat-hint">{hint}</div>}
    </div>
  )
}

export function ErrorBox({ error }: { error: unknown }) {
  if (!error) return null
  return <div className="error-box">{error instanceof Error ? error.message : String(error)}</div>
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>
}
