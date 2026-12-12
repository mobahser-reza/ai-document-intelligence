"""Application settings, loaded from environment variables (or a .env file)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Document Intelligence API"
    environment: str = "development"

    # --- storage / database -------------------------------------------------
    database_url: str = f"sqlite:///{(BASE_DIR / 'data' / 'docintel.db').as_posix()}"
    storage_dir: Path = BASE_DIR / "data" / "uploads"

    # --- queue ---------------------------------------------------------------
    # "local" = in-process thread pool (dev / Windows), "redis" = RQ workers (production)
    queue_backend: str = "local"
    redis_url: str = "redis://localhost:6379/0"
    local_workers: int = 2
    job_timeout_seconds: int = 3600
    max_attempts: int = 3

    # --- security ------------------------------------------------------------
    # Comma separated list of accepted API keys. Empty = auth disabled (dev only).
    api_keys: str = ""
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000"
    max_upload_mb: int = 200
    max_files_per_request: int = 50
    max_pdf_pages: int = 3000
    max_image_pixels: int = 120_000_000
    max_xlsx_uncompressed_mb: int = 300
    rate_limit_per_minute: int = 600

    # --- OCR -----------------------------------------------------------------
    ocr_engine: str = "auto"  # auto | rapidocr | tesseract | none
    ocr_dpi: int = 200
    ocr_workers: int = 4
    min_chars_digital_page: int = 25  # below this a PDF page is treated as scanned
    ocr_angle_cls: bool = False  # 180-degree text classifier: ~3x slower, only needed for upside-down scans
    ocr_threads_per_engine: int = 0  # 0 = cpu_count // ocr_workers

    # --- LLM extraction ------------------------------------------------------
    # auto = use Claude when credentials are configured, otherwise rule-based extraction only
    llm_mode: str = "auto"  # auto | on | off
    llm_model: str = "claude-opus-5-5"
    llm_effort: str = "low"
    llm_max_input_chars: int = 60_000
    llm_timeout_seconds: float = 120.0
    anthropic_api_key: str = ""

    # --- search --------------------------------------------------------------
    embedding_provider: str = "auto"  # auto | fastembed | hashing
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384
    chunk_chars: int = 1200
    chunk_overlap: int = 150
    # Embeddings are computed in a separate background stage so results are available immediately
    async_embeddings: bool = True

    # --- validation ----------------------------------------------------------
    amount_tolerance_abs: float = 0.02
    amount_tolerance_rel: float = 0.0  # amounts are printed to the cent: no relative slack by default
    low_confidence_threshold: float = 0.6

    @property
    def api_key_list(self) -> list[str]:
        return [k.strip() for k in self.api_keys.split(",") if k.strip()]

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.storage_dir.mkdir(parents=True, exist_ok=True)
    if s.is_sqlite:
        Path(s.database_url.replace("sqlite:///", "")).parent.mkdir(parents=True, exist_ok=True)
    return s
