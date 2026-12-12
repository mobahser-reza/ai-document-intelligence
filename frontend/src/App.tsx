import { useEffect, useState } from 'react'
import { BrowserRouter, NavLink, Route, Routes } from 'react-router-dom'
import { api, getApiKey, setApiKey } from './api'
import DocumentDetail from './pages/DocumentDetail'
import Documents from './pages/Documents'
import Reconcile from './pages/Reconcile'
import Review from './pages/Review'
import Search from './pages/Search'

function ApiKeyControl() {
  const [key, setKey] = useState(getApiKey())
  const [health, setHealth] = useState<Record<string, unknown> | null>(null)
  useEffect(() => { api.health().then(setHealth).catch(() => setHealth(null)) }, [])
  return (
    <div className="topbar-right">
      {health && (
        <span className="muted small" title="backend status">
          OCR: {String(health.ocr_engine)} · LLM: {health.llm_enabled ? 'on' : 'off'} · DB: {String(health.database)}
        </span>
      )}
      <input
        type="password"
        placeholder="API key"
        value={key}
        onChange={(e) => setKey(e.target.value)}
        onBlur={() => { setApiKey(key); window.dispatchEvent(new Event('apikey')) }}
        title="Sent as X-API-Key header"
      />
    </div>
  )
}

export default function App() {
  const [k, setK] = useState(0)
  useEffect(() => {
    const h = () => setK((x) => x + 1)
    window.addEventListener('apikey', h)
    return () => window.removeEventListener('apikey', h)
  }, [])
  return (
    <BrowserRouter>
      <header className="topbar">
        <div className="brand">📄 DocIntel</div>
        <nav>
          <NavLink to="/" end>Documents</NavLink>
          <NavLink to="/review">Review queue</NavLink>
          <NavLink to="/search">Search</NavLink>
          <NavLink to="/reconcile">Cross-verify</NavLink>
        </nav>
        <ApiKeyControl />
      </header>
      <main className="container" key={k}>
        <Routes>
          <Route path="/" element={<Documents />} />
          <Route path="/documents/:id" element={<DocumentDetail />} />
          <Route path="/review" element={<Review />} />
          <Route path="/search" element={<Search />} />
          <Route path="/reconcile" element={<Reconcile />} />
        </Routes>
      </main>
    </BrowserRouter>
  )
}
