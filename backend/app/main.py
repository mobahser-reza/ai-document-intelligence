"""FastAPI application entry point."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from .api import documents, invoices, search
from .config import get_settings
from .db import SessionLocal, engine, init_db
from .extraction.llm import ClaudeExtractor
from .processing.ocr import OcrService
from .security import RateLimitMiddleware, SecurityHeadersMiddleware
from .tasks import recover_interrupted

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("docintel")


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    init_db()
    if not s.api_key_list:
        log.warning("API_KEYS is empty: authentication is DISABLED (development mode only)")
    with SessionLocal() as db:
        n = recover_interrupted(db)
        if n:
            log.info("Re-queued %d interrupted document(s)", n)
    log.info("Queue=%s LLM=%s DB=%s", s.queue_backend, ClaudeExtractor.enabled(), engine.dialect.name)
    yield


settings = get_settings()
app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="Upload invoices/receipts (PDF, images, spreadsheets), extract structured data with OCR + "
                "LLM, validate, correct, search and cross-verify.",
    lifespan=lifespan,
)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(RateLimitMiddleware, per_minute=settings.rate_limit_per_minute)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "X-API-Key"],
)
app.include_router(documents.router)
app.include_router(invoices.router)
app.include_router(search.router)


@app.get("/api/health", tags=["system"])
def health():
    db_ok = True
    try:
        with engine.connect() as c:
            c.execute(text("SELECT 1"))
    except Exception:
        db_ok = False
    return {
        "status": "ok" if db_ok else "degraded",
        "database": engine.dialect.name if db_ok else "unreachable",
        "queue": settings.queue_backend,
        "ocr_engine": OcrService.get().engine_name,
        "llm_enabled": ClaudeExtractor.enabled(),
        "auth_enabled": bool(settings.api_key_list),
    }
