"""Database engine, session factory and portable column types."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import numpy as np
from sqlalchemy import LargeBinary, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.types import TypeDecorator, UserDefinedType

from .config import get_settings

settings = get_settings()


class Base(DeclarativeBase):
    pass


def _make_engine(url: str):
    if url.startswith("sqlite"):
        eng = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30})

        @event.listens_for(eng, "connect")
        def _sqlite_pragmas(dbapi_conn, _):  # pragma: no cover - trivial
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA synchronous=NORMAL")
            cur.close()

        return eng
    return create_engine(url, pool_size=10, max_overflow=20, pool_pre_ping=True)


engine = _make_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


class _PgVector(UserDefinedType):
    """Minimal pgvector column type (avoids a hard dependency at import time)."""

    cache_ok = True

    def __init__(self, dim: int):
        self.dim = dim

    def get_col_spec(self, **_):
        return f"vector({self.dim})"


class Embedding(TypeDecorator):
    """float32 vector: pgvector `vector(dim)` on PostgreSQL, raw bytes elsewhere."""

    impl = LargeBinary
    cache_ok = True

    def __init__(self, dim: int, *args, **kwargs):
        self.dim = dim
        super().__init__(*args, **kwargs)

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(_PgVector(self.dim))
        return dialect.type_descriptor(LargeBinary())

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        arr = np.asarray(value, dtype=np.float32)
        if dialect.name == "postgresql":
            return "[" + ",".join(f"{x:.6f}" for x in arr.tolist()) + "]"
        return arr.tobytes()

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if dialect.name == "postgresql":
            if isinstance(value, str):
                return np.array([float(x) for x in value.strip("[]").split(",")], dtype=np.float32)
            return np.asarray(value, dtype=np.float32)
        return np.frombuffer(value, dtype=np.float32)


def init_db() -> None:
    """Create tables/indexes (idempotent). Use Alembic migrations for schema changes in production."""
    from . import models  # noqa: F401  (register mappers)

    if engine.dialect.name != "postgresql":
        Base.metadata.create_all(engine)
        return
    with engine.begin() as conn:
        # several API processes start at once -> serialise DDL with a transaction-level advisory lock
        conn.exec_driver_sql("SELECT pg_advisory_xact_lock(724001)")
        conn.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS vector")
        Base.metadata.create_all(conn)
        # ANN index for semantic search + full-text index for keyword search
        conn.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_chunks_embedding_hnsw ON text_chunks "
            "USING hnsw (embedding vector_cosine_ops)"
        )
        conn.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_chunks_fts ON text_chunks "
            "USING gin (to_tsvector('english', content))"
        )
