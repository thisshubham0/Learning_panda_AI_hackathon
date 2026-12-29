"""Configuration loaded from .env with safe defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# Load .env from project root without overwriting already-set env vars.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(_PROJECT_ROOT / ".env", override=False)


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name)
    return int(raw) if raw not in (None, "") else default


def _float_env(name: str, default: float) -> float:
    raw = os.getenv(name)
    return float(raw) if raw not in (None, "") else default


_DEFAULT_CORS_ORIGINS = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
)


def _parse_cors_origins(raw: str | None) -> tuple[str, ...]:
    """Parse comma-separated CORS origins, stripping whitespace and trailing slashes."""
    if not raw or not raw.strip():
        return _DEFAULT_CORS_ORIGINS
    cleaned = [item.strip().rstrip("/") for item in raw.split(",") if item.strip()]
    return tuple(cleaned) if cleaned else _DEFAULT_CORS_ORIGINS


@dataclass(frozen=True)
class Settings:
    # API credentials (never log or expose these values)
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "").strip()
    tavily_api_key: str = os.getenv("TAVILY_API_KEY", "").strip()

    # Model IDs
    extract_model: str = os.getenv("EXTRACT_MODEL", "gemini-3.1-flash-lite").strip()
    correct_model: str = os.getenv("CORRECT_MODEL", "gemini-3.1-flash-lite").strip()
    decision_model: str = os.getenv("DECISION_MODEL", "gemini-decision-2").strip()

    # Pipeline limits & thresholds
    max_claims: int = _int_env("MAX_CLAIMS", 20)
    concurrency_limit: int = _int_env("CONCURRENCY_LIMIT", 8)
    external_timeout_seconds: float = _float_env("EXTERNAL_TIMEOUT_SECONDS", 8.0)
    review_confidence_threshold: float = _float_env("REVIEW_CONFIDENCE_THRESHOLD", 0.60)
    contradiction_threshold: float = _float_env("CONTRADICTION_THRESHOLD", 0.60)
    rewrite_support_threshold: float = _float_env("REWRITE_SUPPORT_THRESHOLD", 0.60)
    max_snippets_per_claim: int = _int_env("MAX_SNIPPETS_PER_CLAIM", 3)
    max_snippet_chars: int = _int_env("MAX_SNIPPET_CHARS", 500)

    # CORS origins for hosted frontends (e.g. Vercel)
    cors_origins: tuple[str, ...] = _parse_cors_origins(os.getenv("CORS_ORIGINS"))

    # SQLite cache (local) / Firestore Enterprise (Cloud Run)
    cache_db_path: str = os.getenv("CACHE_DB_PATH", str(_PROJECT_ROOT / "cache.db")).strip()
    cache_ttl_hours: int = _int_env("CACHE_TTL_HOURS", 24)
    firestore_project_id: str = os.getenv("FIRESTORE_PROJECT_ID", os.getenv("GOOGLE_CLOUD_PROJECT", "")).strip()
    firestore_database_id: str = os.getenv("FIRESTORE_DATABASE_ID", "").strip()

    # Unit pricing (USD) verified from Dec 2026 official docs
    flash_lite_input_usd_per_1m: float = _float_env("FLASH_LITE_INPUT_USD_PER_1M", 0.25)
    flash_lite_output_usd_per_1m: float = _float_env("FLASH_LITE_OUTPUT_USD_PER_1M", 1.50)
    decision_input_usd_per_1m: float = _float_env("DECISION_INPUT_USD_PER_1M", 0.10)
    tavily_usd_per_credit: float = _float_env("TAVILY_USD_PER_CREDIT", 0.008)


def get_settings() -> Settings:
    """Return a fresh Settings snapshot from current environment variables."""
    return Settings(
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        tavily_api_key=os.getenv("TAVILY_API_KEY", "").strip(),
        extract_model=os.getenv("EXTRACT_MODEL", "gemini-3.1-flash-lite").strip(),
        correct_model=os.getenv("CORRECT_MODEL", "gemini-3.1-flash-lite").strip(),
        decision_model=os.getenv("DECISION_MODEL", "gemini-decision-2").strip(),
        max_claims=_int_env("MAX_CLAIMS", 20),
        concurrency_limit=_int_env("CONCURRENCY_LIMIT", 8),
        external_timeout_seconds=_float_env("EXTERNAL_TIMEOUT_SECONDS", 8.0),
        review_confidence_threshold=_float_env("REVIEW_CONFIDENCE_THRESHOLD", 0.60),
        contradiction_threshold=_float_env("CONTRADICTION_THRESHOLD", 0.60),
        rewrite_support_threshold=_float_env("REWRITE_SUPPORT_THRESHOLD", 0.60),
        max_snippets_per_claim=_int_env("MAX_SNIPPETS_PER_CLAIM", 3),
        max_snippet_chars=_int_env("MAX_SNIPPET_CHARS", 500),
        cors_origins=_parse_cors_origins(os.getenv("CORS_ORIGINS")),
        cache_db_path=os.getenv("CACHE_DB_PATH", str(_PROJECT_ROOT / "cache.db")).strip(),
        cache_ttl_hours=_int_env("CACHE_TTL_HOURS", 24),
        firestore_project_id=os.getenv("FIRESTORE_PROJECT_ID", os.getenv("GOOGLE_CLOUD_PROJECT", "")).strip(),
        firestore_database_id=os.getenv("FIRESTORE_DATABASE_ID", "").strip(),
        flash_lite_input_usd_per_1m=_float_env("FLASH_LITE_INPUT_USD_PER_1M", 0.25),
        flash_lite_output_usd_per_1m=_float_env("FLASH_LITE_OUTPUT_USD_PER_1M", 1.50),
        decision_input_usd_per_1m=_float_env("DECISION_INPUT_USD_PER_1M", 0.10),
        tavily_usd_per_credit=_float_env("TAVILY_USD_PER_CREDIT", 0.008),
    )
