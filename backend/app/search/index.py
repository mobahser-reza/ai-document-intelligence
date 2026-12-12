"""Chunking, indexing and keyword / semantic / hybrid search."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import numpy as np
from sqlalchemy import and_, delete, func, or_, select, text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Document, Invoice, TextChunk
from .embeddings import get_embedder


def chunk_text(text_: str, size: int, overlap: int) -> list[str]:
    text_ = re.sub(r"[ \t]{2,}", "  ", text_ or "").strip()
    if not text_:
        return []
    if len(text_) <= size:
        return [text_]
    chunks, start = [], 0
    while start < len(text_):
        end = min(len(text_), start + size)
        if end < len(text_):  # prefer to cut at a line break
            nl = text_.rfind("\n", start + size // 2, end)
            if nl > start:
                end = nl
        chunks.append(text_[start:end].strip())
        if end >= len(text_):
            break
        start = max(end - overlap, start + 1)
    return [c for c in chunks if c]


def invoice_summary(inv: Invoice) -> str:
    parts = ["Invoice"]
    if inv.invoice_number:
        parts.append(f"number {inv.invoice_number}")
    if inv.supplier_name:
        parts.append(f"from supplier {inv.supplier_name}")
    if inv.customer_name:
        parts.append(f"billed to customer {inv.customer_name}")
    if inv.invoice_date:
        parts.append(f"dated {inv.invoice_date}")
    if inv.total is not None:
        parts.append(f"total {inv.total:.2f} {inv.currency or ''}".strip())
    descs = [li.get("description") for li in (inv.line_items or []) if li.get("description")]
    if descs:
        parts.append("items: " + "; ".join(descs[:30]))
    return " ".join(parts)


def index_document(db: Session, doc: Document, embed: bool = True) -> int:
    """(Re)build the search chunks of a document. Returns number of chunks.

    With embed=False chunks are stored without vectors (keyword search works immediately) and
    `embed_pending` fills the vectors later in a background job.
    """
    s = get_settings()
    db.execute(delete(TextChunk).where(TextChunk.document_id == doc.id))
    rows: list[TextChunk] = []
    for inv in doc.invoices:
        rows.append(TextChunk(document_id=doc.id, invoice_id=inv.id, page_number=inv.page_start,
                              chunk_index=-1, content=invoice_summary(inv)))

    def inv_for_page(p: int) -> str | None:
        for inv in doc.invoices:
            if inv.page_start is not None and inv.page_start <= p <= (inv.page_end or inv.page_start):
                return inv.id
        return doc.invoices[0].id if len(doc.invoices) == 1 else None

    idx = 0
    for page in doc.pages:
        for ch in chunk_text(page.text, s.chunk_chars, s.chunk_overlap):
            rows.append(TextChunk(document_id=doc.id, invoice_id=inv_for_page(page.page_number),
                                  page_number=page.page_number, chunk_index=idx, content=ch))
            idx += 1
    if rows:
        if embed:
            _embed_rows(rows)
        db.add_all(rows)
    return len(rows)


def _embed_rows(rows: list[TextChunk]) -> None:
    emb = get_embedder()
    batch = 64
    for i in range(0, len(rows), batch):
        part = rows[i:i + batch]
        vecs = emb.embed([r.content for r in part])
        for r, v in zip(part, vecs):
            r.embedding = v
            r.embedding_model = emb.name


def embed_pending(db: Session, document_id: str, batch: int = 64) -> int:
    """Compute vectors for chunks of a document that have none yet (committed per batch)."""
    done = 0
    while True:
        rows = db.scalars(select(TextChunk).where(TextChunk.document_id == document_id,
                                                  TextChunk.embedding_model.is_(None))
                          .order_by(TextChunk.chunk_index).limit(batch)).all()
        if not rows:
            return done
        _embed_rows(rows)
        db.commit()
        done += len(rows)


# ------------------------------------------------------------------ search
@dataclass
class SearchFilters:
    supplier: str | None = None
    customer: str | None = None
    invoice_number: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    min_total: float | None = None
    max_total: float | None = None
    currency: str | None = None
    file_type: str | None = None
    status: str | None = None
    needs_review: bool | None = None

    def invoice_conditions(self) -> list:
        c = []
        if self.supplier:
            c.append(Invoice.supplier_name.ilike(f"%{self.supplier}%"))
        if self.customer:
            c.append(Invoice.customer_name.ilike(f"%{self.customer}%"))
        if self.invoice_number:
            c.append(Invoice.invoice_number.ilike(f"%{self.invoice_number}%"))
        if self.date_from:
            c.append(Invoice.invoice_date >= self.date_from)
        if self.date_to:
            c.append(Invoice.invoice_date <= self.date_to)
        if self.min_total is not None:
            c.append(Invoice.total >= self.min_total)
        if self.max_total is not None:
            c.append(Invoice.total <= self.max_total)
        if self.currency:
            c.append(Invoice.currency == self.currency.upper())
        if self.needs_review is not None:
            c.append(Invoice.needs_review == self.needs_review)
        return c

    def document_conditions(self) -> list:
        c = []
        if self.file_type:
            c.append(Document.file_type == self.file_type)
        if self.status:
            c.append(Document.status == self.status)
        return c


def _allowed(db: Session, f: SearchFilters) -> tuple[set[str] | None, set[str] | None]:
    """Return (allowed invoice ids, allowed document ids); None = unrestricted."""
    inv_c, doc_c = f.invoice_conditions(), f.document_conditions()
    if not inv_c and not doc_c:
        return None, None
    q = select(Invoice.id, Invoice.document_id).join(Document, Document.id == Invoice.document_id)
    if inv_c or doc_c:
        q = q.where(and_(*inv_c, *doc_c))
    rows = db.execute(q).all()
    inv_ids = {r[0] for r in rows}
    doc_ids = {r[1] for r in rows}
    if not inv_c:  # document-level filters only: also allow documents without invoices
        doc_ids |= set(db.scalars(select(Document.id).where(and_(*doc_c))).all())
        return None, doc_ids
    return inv_ids, doc_ids


def _keyword(db: Session, q: str, limit: int) -> list[tuple[int, float]]:
    terms = [t for t in re.findall(r"[\w\-./]+", q.lower()) if len(t) > 1][:10]
    if not terms:
        return []
    if db.bind.dialect.name == "postgresql":
        sql = text(
            "SELECT id, ts_rank(to_tsvector('english', content), websearch_to_tsquery('english', :q)) AS r "
            "FROM text_chunks WHERE to_tsvector('english', content) @@ websearch_to_tsquery('english', :q) "
            "OR content ILIKE :like ORDER BY r DESC LIMIT :lim"
        )
        rows = db.execute(sql, {"q": q, "like": f"%{q}%", "lim": limit}).all()
        return [(r[0], float(r[1]) + 0.01) for r in rows]
    conds = [func.lower(TextChunk.content).contains(t, autoescape=True) for t in terms]
    rows = db.execute(select(TextChunk.id, TextChunk.content).where(and_(*conds)).limit(limit * 5)).all()
    if not rows:  # fall back to OR semantics
        rows = db.execute(select(TextChunk.id, TextChunk.content).where(or_(*conds)).limit(limit * 5)).all()
    scored = []
    for cid, content in rows:
        low = content.lower()
        score = sum(low.count(t) for t in terms) / (1 + len(low) / 2000)
        score += sum(1.0 for t in terms if t in low)
        if q.lower() in low:
            score += 2
        scored.append((cid, score))
    scored.sort(key=lambda x: -x[1])
    return scored[:limit]


def _semantic(db: Session, q: str, limit: int) -> list[tuple[int, float]]:
    emb = get_embedder()
    qv = emb.embed([q])[0]
    if db.bind.dialect.name == "postgresql":
        vec = "[" + ",".join(f"{x:.6f}" for x in qv.tolist()) + "]"
        rows = db.execute(
            text("SELECT id, 1 - (embedding <=> CAST(:v AS vector)) AS sim FROM text_chunks "
                 "WHERE embedding_model = :m ORDER BY embedding <=> CAST(:v AS vector) LIMIT :lim"),
            {"v": vec, "m": emb.name, "lim": limit},
        ).all()
        return [(r[0], float(r[1])) for r in rows]
    rows = db.execute(select(TextChunk.id, TextChunk.embedding).where(TextChunk.embedding_model == emb.name)).all()
    if not rows:
        return []
    ids = np.array([r[0] for r in rows])
    mat = np.vstack([r[1] for r in rows])
    sims = mat @ qv
    top = np.argsort(-sims)[:limit]
    return [(int(ids[i]), float(sims[i])) for i in top]


def _snippet(content: str, q: str, width: int = 240) -> str:
    low = content.lower()
    pos = -1
    for t in sorted(re.findall(r"\w+", q.lower()), key=len, reverse=True):
        pos = low.find(t)
        if pos >= 0:
            break
    if pos < 0:
        return content[:width].replace("\n", " ")
    start = max(0, pos - width // 3)
    return ("…" if start else "") + content[start:start + width].replace("\n", " ") + "…"


def search(db: Session, q: str, mode: str = "hybrid", filters: SearchFilters | None = None,
           limit: int = 20) -> list[dict[str, Any]]:
    filters = filters or SearchFilters()
    allowed_inv, allowed_doc = _allowed(db, filters)
    pool = max(limit * 10, 100)
    ranked: dict[int, dict[str, float]] = {}
    if q.strip():
        lists = []
        if mode in ("keyword", "hybrid"):
            lists.append(("keyword", _keyword(db, q, pool)))
        if mode in ("semantic", "hybrid"):
            lists.append(("semantic", _semantic(db, q, pool)))
        for kind, lst in lists:
            for rank, (cid, score) in enumerate(lst):
                d = ranked.setdefault(cid, {"rrf": 0.0})
                d["rrf"] += 1.0 / (60 + rank)  # reciprocal rank fusion
                d[kind] = score
    else:  # filter-only search: list invoice summary chunks
        ids = db.scalars(select(TextChunk.id).where(TextChunk.chunk_index == -1).limit(pool * 5)).all()
        ranked = {cid: {"rrf": 0.0} for cid in ids}
    if not ranked:
        return []

    chunks = db.execute(
        select(TextChunk, Document.filename, Document.file_type, Document.status)
        .join(Document, Document.id == TextChunk.document_id)
        .where(TextChunk.id.in_(list(ranked)))
    ).all()
    inv_ids = {c[0].invoice_id for c in chunks if c[0].invoice_id}
    invs = {i.id: i for i in db.scalars(select(Invoice).where(Invoice.id.in_(inv_ids))).all()} if inv_ids else {}

    best: dict[tuple[str, str | None], dict] = {}
    for ch, filename, ftype, status in chunks:
        if allowed_doc is not None and ch.document_id not in allowed_doc:
            continue
        if allowed_inv is not None and ch.invoice_id not in allowed_inv:
            continue
        sc = ranked[ch.id]
        key = (ch.document_id, ch.invoice_id)
        score = sc["rrf"] if q.strip() else 0.0
        if key in best and best[key]["score"] >= score:
            continue
        inv = invs.get(ch.invoice_id) if ch.invoice_id else None
        best[key] = {
            "document_id": ch.document_id,
            "filename": filename,
            "file_type": ftype,
            "document_status": status,
            "invoice_id": ch.invoice_id,
            "invoice_number": inv.invoice_number if inv else None,
            "supplier_name": inv.supplier_name if inv else None,
            "customer_name": inv.customer_name if inv else None,
            "invoice_date": inv.invoice_date if inv else None,
            "total": inv.total if inv else None,
            "currency": inv.currency if inv else None,
            "needs_review": inv.needs_review if inv else None,
            "page_number": ch.page_number,
            "snippet": _snippet(ch.content, q) if q.strip() else ch.content[:240],
            "score": round(score, 5),
            "keyword_score": round(sc.get("keyword", 0.0), 4) if "keyword" in sc else None,
            "semantic_score": round(sc.get("semantic", 0.0), 4) if "semantic" in sc else None,
        }
    out = sorted(best.values(), key=lambda r: -r["score"])
    return out[:limit]
