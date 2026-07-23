"""SQLAlchemy models for execution audit."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import JSON


class Base(DeclarativeBase):
    pass


def _json_type():
    """JSONB on PostgreSQL, generic JSON elsewhere (SQLite tests)."""
    return JSON().with_variant(JSONB(), "postgresql")


class Execution(Base):
    __tablename__ = "executions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    analysis_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    filename: Mapped[str] = mapped_column(String(512), nullable=False)
    execution_source: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    llm_provider: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    embedding_provider: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    embedding_model: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    overall_risk_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    risk_band: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    component_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    vulnerability_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    detection_confidence_avg: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    diagram_s3_bucket: Mapped[str | None] = mapped_column(String(128), nullable=True)
    diagram_s3_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    diagram_content_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    diagrams_s3: Mapped[dict | None] = mapped_column(_json_type(), nullable=True)
    report_json: Mapped[dict] = mapped_column(_json_type(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
    )

    __table_args__ = (
        Index("ix_executions_generated_at", "generated_at"),
        Index("ix_executions_llm_provider", "llm_provider"),
        Index("ix_executions_risk_band", "risk_band"),
    )


__all__ = ["Base", "Execution"]
