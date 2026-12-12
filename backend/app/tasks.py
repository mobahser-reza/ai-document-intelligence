"""Background job dispatch.

* redis: jobs go to an RQ queue on Redis and run in separate `worker` processes/containers
         (horizontally scalable: run N workers).
* local: in-process thread pool (development, Windows, tests) - no extra services needed.

The `jobs` table is the source of truth for job state in both modes.
"""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import Document, DocumentStatus, Job
from .services import log_event

log = logging.getLogger(__name__)

_pool: ThreadPoolExecutor | None = None
_pool_lock = threading.Lock()
_sync_mode = False  # tests: run jobs inline


def set_sync_mode(enabled: bool) -> None:
    global _sync_mode
    _sync_mode = enabled


def _local_pool() -> ThreadPoolExecutor:
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ThreadPoolExecutor(max_workers=get_settings().local_workers, thread_name_prefix="job")
        return _pool


def run_job(document_id: str, job_id: str) -> str:
    from .processing.pipeline import process_document

    return process_document(document_id, job_id)


def run_embedding(document_id: str) -> int:
    """Background stage: semantic vectors for a processed document."""
    import time

    from .db import SessionLocal
    from .search.index import embed_pending

    t0 = time.perf_counter()
    with SessionLocal() as db:
        try:
            n = embed_pending(db, document_id)
        except Exception as exc:  # search degrades to keyword-only; never fails the document
            log.exception("Embedding failed for %s", document_id)
            db.rollback()
            if (doc := db.get(Document, document_id)):
                doc.meta = {**(doc.meta or {}), "semantic_index": "failed"}
                log_event(db, document_id, "warning", f"Semantic indexing failed: {type(exc).__name__}")
                db.commit()
            return 0
        doc = db.get(Document, document_id)
        if doc:
            ms = int((time.perf_counter() - t0) * 1000)
            doc.meta = {**(doc.meta or {}), "semantic_index": "done", "embedding_ms": ms}
            log_event(db, document_id, "indexed", f"Semantic index built: {n} chunk(s) in {ms} ms",
                      {"chunks": n, "duration_ms": ms})
            db.commit()
        return n


def enqueue_embedding(document_id: str) -> None:
    s = get_settings()
    if _sync_mode:
        run_embedding(document_id)
    elif s.queue_backend == "redis":
        from redis import Redis
        from rq import Queue

        Queue("indexing", connection=Redis.from_url(s.redis_url)).enqueue(
            "app.tasks.run_embedding", document_id, job_timeout=s.job_timeout_seconds, result_ttl=3600)
    else:
        _local_pool().submit(run_embedding, document_id)


def enqueue(db: Session, doc: Document, kind: str = "process") -> Job:
    """Create a job row and dispatch it. Caller commits."""
    s = get_settings()
    attempt = len(doc.jobs) + 1 if doc.jobs is not None else 1
    job = Job(document_id=doc.id, kind=kind, status="queued", attempt=attempt)
    db.add(job)
    doc.status, doc.progress, doc.stage, doc.error = DocumentStatus.QUEUED, 0, "queued", None
    log_event(db, doc.id, "queued" if kind == "process" else "reprocess_requested",
              f"Job queued ({kind}, attempt {attempt})")
    db.commit()

    if _sync_mode:
        run_job(doc.id, job.id)
        db.expire_all()
        return job
    if s.queue_backend == "redis":
        from redis import Redis
        from rq import Queue

        q = Queue("documents", connection=Redis.from_url(s.redis_url), default_timeout=s.job_timeout_seconds)
        rq_job = q.enqueue("app.tasks.run_job", doc.id, job.id, job_timeout=s.job_timeout_seconds,
                           result_ttl=86400, failure_ttl=7 * 86400)
        job.queue_job_id = rq_job.id
        db.commit()
    else:
        fut = _local_pool().submit(run_job, doc.id, job.id)
        fut.add_done_callback(lambda f: f.exception() and log.error("job crashed: %s", f.exception()))
    return job


def recover_interrupted(db: Session) -> int:
    """Local mode: re-dispatch documents left queued/processing by a previous process crash."""
    if get_settings().queue_backend != "local":
        return 0
    docs = db.scalars(
        select(Document).where(Document.status.in_([DocumentStatus.QUEUED, DocumentStatus.PROCESSING]))
    ).all()
    for d in docs:
        for j in d.jobs:
            if j.status in ("queued", "running"):
                j.status, j.error = "failed", "interrupted by restart"
        enqueue(db, d, kind="reprocess")
    return len(docs)
