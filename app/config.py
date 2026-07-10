"""Runtime configuration driven by environment variables (APP_ENV, LOG_LEVEL)."""
from __future__ import annotations

import json
import os
import sys
from typing import Any, Literal

from loguru import logger

AppEnv = Literal["local", "dev"]
_VALID_ENVS: frozenset[str] = frozenset({"local", "dev"})
_DEFAULT_LOG_LEVELS: dict[AppEnv, str] = {"local": "DEBUG", "dev": "INFO"}


def _normalize_app_env(raw: str | None) -> AppEnv:
    value = (raw or "local").strip().lower()
    if value not in _VALID_ENVS:
        logger.warning(f"APP_ENV inválido '{raw}'; usando 'local'.")
        return "local"
    return value  # type: ignore[return-value]


APP_ENV: AppEnv = _normalize_app_env(os.getenv("APP_ENV"))


def is_local() -> bool:
    return APP_ENV == "local"


def is_dev() -> bool:
    return APP_ENV == "dev"


def resolve_log_level() -> str:
    """LOG_LEVEL env overrides the default for the active APP_ENV."""
    override = (os.getenv("LOG_LEVEL") or "").strip().upper()
    if override:
        return override
    return _DEFAULT_LOG_LEVELS[APP_ENV]


def resolve_log_format() -> str:
    """LOG_FORMAT: text (default) or json for structured Docker logs."""
    return (os.getenv("LOG_FORMAT") or "text").strip().lower()


def rag_min_relevance() -> float:
    """Minimum relevance_score (0-1) for a RAG chunk to enter the STRIDE prompt."""
    try:
        return max(0.0, min(1.0, float(os.getenv("RAG_MIN_RELEVANCE", "0.35"))))
    except ValueError:
        return 0.35


def rag_max_chunks() -> int:
    """Max total chunks after multi-query merge/dedupe."""
    try:
        return max(1, int(os.getenv("RAG_MAX_CHUNKS", "12")))
    except ValueError:
        return 12


def rag_chunks_per_type() -> int:
    """Max chunks reserved per per_type:* query label before global cap."""
    try:
        return max(1, int(os.getenv("RAG_CHUNKS_PER_TYPE", "2")))
    except ValueError:
        return 2


def _json_log_sink(message: Any) -> None:
    record = message.record
    entry: dict[str, Any] = {
        "time": record["time"].isoformat(),
        "level": record["level"].name,
        "message": record["message"],
    }
    extra = dict(record["extra"])
    entry.update(extra)
    sys.stderr.write(json.dumps(entry, default=str, ensure_ascii=False) + "\n")


def configure_logging() -> None:
    """Idempotent loguru setup — call once at application boot."""
    level = resolve_log_level()
    log_format = resolve_log_format()
    logger.remove()
    if log_format == "json":
        logger.add(_json_log_sink, level=level, colorize=False)
    else:
        logger.add(sys.stderr, level=level, colorize=True)
    logger.debug(f"Logging configurado: level={level}, APP_ENV={APP_ENV}, LOG_FORMAT={log_format}")

RiskBlendMode = Literal["hybrid", "rubric_only", "llm_only", "deterministic", "llm_stride", "agent_only"]


def yolo_lock_threshold() -> float:
    try:
        return max(0.0, min(1.0, float(os.getenv("YOLO_LOCK_THRESHOLD", "0.85"))))
    except ValueError:
        return 0.85


def risk_blend_mode() -> RiskBlendMode:
    raw = (os.getenv("RISK_BLEND_MODE") or "hybrid").strip().lower()
    valid = ("hybrid", "rubric_only", "llm_only", "deterministic", "llm_stride", "agent_only")
    if raw in valid:
        return raw  # type: ignore[return-value]
    logger.warning(f"RISK_BLEND_MODE inválido '{raw}'; usando 'hybrid'.")
    return "hybrid"


def agents_enabled() -> bool:
    return (os.getenv("AGENTS_ENABLED") or "true").strip().lower() not in ("0", "false", "no")


def database_url() -> str | None:
    """PostgreSQL connection URL for audit store (SQLAlchemy)."""
    raw = (os.getenv("DATABASE_URL") or "").strip()
    return raw or None


def audit_enabled() -> bool:
    return bool(database_url())


def s3_endpoint_url() -> str | None:
    return (os.getenv("S3_ENDPOINT_URL") or "").strip() or None


def s3_access_key() -> str | None:
    return (os.getenv("S3_ACCESS_KEY") or "").strip() or None


def s3_secret_key() -> str | None:
    return (os.getenv("S3_SECRET_KEY") or "").strip() or None


def s3_bucket_diagrams() -> str:
    return (os.getenv("S3_BUCKET_DIAGRAMS") or "archguard-diagrams").strip()


def s3_region() -> str:
    return (os.getenv("S3_REGION") or "us-east-1").strip()


def s3_enabled() -> bool:
    return bool(s3_endpoint_url() and s3_access_key() and s3_secret_key())

