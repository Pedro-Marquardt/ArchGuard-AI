"""Persistence and export for STRIDE execution audit."""
from __future__ import annotations

import csv
import io
import zipfile
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from loguru import logger
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from ..config import audit_enabled, database_url
from ..core.schemas import StrideReport, risk_band
from ..exporters.json_exporter import export_json
from ..exporters.markdown_exporter import export_markdown
from ..exporters.pdf_exporter import export_pdf, export_pdf_combined
from ..storage import (
    DIAGRAMA_APRIMORADO,
    DIAGRAMA_FLOW_DATA,
    DIAGRAMA_OFICIAL,
    build_diagrams_s3_refs,
    download_diagram,
)
from .models import Base, Execution

_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


@dataclass(frozen=True)
class ExecutionSummary:
    id: UUID
    analysis_id: str
    generated_at: datetime
    filename: str
    execution_source: str
    llm_provider: str
    embedding_provider: str
    embedding_model: str
    overall_risk_score: float
    risk_band: str
    component_count: int
    vulnerability_count: int
    detection_confidence_avg: float
    diagram_s3_bucket: str | None
    diagram_s3_key: str | None
    diagram_content_type: str | None
    diagrams_s3: dict[str, Any] | None
    created_at: datetime


def _get_engine() -> Engine:
    global _engine, _SessionLocal
    url = database_url()
    if not url:
        raise RuntimeError("DATABASE_URL não configurada.")
    if _engine is None:
        _engine = create_engine(url, pool_pre_ping=True)
        _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def _session() -> Session:
    _get_engine()
    assert _SessionLocal is not None
    return _SessionLocal()


def _migrate_schema(engine: Engine) -> None:
    """Lightweight migration for existing PostgreSQL deployments."""
    if engine.dialect.name != "postgresql":
        return
    try:
        with engine.connect() as conn:
            conn.execute(
                text("ALTER TABLE executions ADD COLUMN IF NOT EXISTS diagrams_s3 JSONB")
            )
            conn.execute(
                text(
                    "ALTER TABLE executions "
                    "ADD COLUMN IF NOT EXISTS execution_source VARCHAR(32) NOT NULL DEFAULT 'unknown'"
                )
            )
            conn.commit()
    except SQLAlchemyError as exc:
        logger.warning(f"Migração diagrams_s3 ignorada: {exc}")


def init_db() -> None:
    """Create tables if missing."""
    if not audit_enabled():
        return
    try:
        engine = _get_engine()
        Base.metadata.create_all(engine)
        _migrate_schema(engine)
        logger.debug("Audit DB inicializado (tabela executions).")
    except SQLAlchemyError as exc:
        logger.warning(f"Falha ao inicializar audit DB: {exc}")
        raise


def check_db_health() -> bool:
    if not audit_enabled():
        return False
    try:
        with _get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except SQLAlchemyError:
        return False


def _diagrams_s3_from_row(row: Execution) -> dict[str, Any]:
    if row.diagrams_s3:
        return dict(row.diagrams_s3)
    if row.diagram_s3_key and row.diagram_s3_bucket:
        return {
            DIAGRAMA_OFICIAL: {
                "bucket": row.diagram_s3_bucket,
                "key": row.diagram_s3_key,
                "content_type": row.diagram_content_type or "application/octet-stream",
            }
        }
    return {}


def _artifact_ref(summary: ExecutionSummary, artifact_name: str) -> dict[str, str] | None:
    diagrams = summary.diagrams_s3 or {}
    ref = diagrams.get(artifact_name)
    if isinstance(ref, dict) and ref.get("bucket") and ref.get("key"):
        return ref
    if artifact_name == DIAGRAMA_OFICIAL and summary.diagram_s3_key and summary.diagram_s3_bucket:
        return {
            "bucket": summary.diagram_s3_bucket,
            "key": summary.diagram_s3_key,
            "content_type": summary.diagram_content_type or "application/octet-stream",
        }
    return None


def _to_summary(row: Execution) -> ExecutionSummary:
    diagrams = _diagrams_s3_from_row(row)
    official = diagrams.get(DIAGRAMA_OFICIAL) or {}
    return ExecutionSummary(
        id=row.id,
        analysis_id=row.analysis_id,
        generated_at=row.generated_at,
        filename=row.filename,
        execution_source=row.execution_source,
        llm_provider=row.llm_provider,
        embedding_provider=row.embedding_provider,
        embedding_model=row.embedding_model,
        overall_risk_score=row.overall_risk_score,
        risk_band=row.risk_band,
        component_count=row.component_count,
        vulnerability_count=row.vulnerability_count,
        detection_confidence_avg=row.detection_confidence_avg,
        diagram_s3_bucket=official.get("bucket") or row.diagram_s3_bucket,
        diagram_s3_key=official.get("key") or row.diagram_s3_key,
        diagram_content_type=official.get("content_type") or row.diagram_content_type,
        diagrams_s3=diagrams or None,
        created_at=row.created_at,
    )


def save_execution(
    report: StrideReport,
    *,
    execution_source: str = "unknown",
    llm_provider: str,
    embedding_provider: str,
    embedding_model: str,
    diagram_bytes: bytes | None = None,
    diagram_filename: str | None = None,
) -> bool:
    """Persist a successful STRIDE run. Returns False if skipped or failed (non-fatal)."""
    if not audit_enabled():
        return False

    diagrams_s3 = build_diagrams_s3_refs(
        analysis_id=report.analysis_id,
        official_bytes=diagram_bytes,
        filename=diagram_filename or "diagram.png",
        mermaid=report.mermaid_diagram,
        improved=report.improved_mermaid_diagram,
    )

    official = diagrams_s3.get(DIAGRAMA_OFICIAL) or {}
    bucket = official.get("bucket")
    key = official.get("key")
    content_type = official.get("content_type")

    band = risk_band(report.overall_risk_score)
    row = Execution(
        analysis_id=report.analysis_id,
        generated_at=report.generated_at,
        filename=diagram_filename or "diagram",
        execution_source=(execution_source or "unknown").strip().lower(),
        llm_provider=llm_provider,
        embedding_provider=embedding_provider,
        embedding_model=embedding_model,
        overall_risk_score=report.overall_risk_score,
        risk_band=band,
        component_count=len(report.components),
        vulnerability_count=len(report.vulnerabilities),
        detection_confidence_avg=report.detection_confidence_avg,
        diagram_s3_bucket=bucket,
        diagram_s3_key=key,
        diagram_content_type=content_type,
        diagrams_s3=diagrams_s3 or None,
        report_json=report.model_dump(mode="json"),
    )

    try:
        init_db()
        with _session() as session:
            session.add(row)
            session.commit()
        logger.info(f"Execução auditada: {report.analysis_id}")
        return True
    except IntegrityError:
        logger.debug(f"Execução {report.analysis_id} já existe — ignorando duplicata.")
        return False
    except SQLAlchemyError as exc:
        logger.warning(f"Falha ao salvar execução {report.analysis_id}: {exc}")
        return False


def list_executions(
    *,
    llm_provider: str | None = None,
    risk_band_filter: str | None = None,
    limit: int = 500,
) -> list[ExecutionSummary]:
    if not audit_enabled():
        return []
    try:
        init_db()
        with _session() as session:
            stmt = select(Execution).order_by(Execution.generated_at.desc()).limit(limit)
            if llm_provider:
                stmt = stmt.where(Execution.llm_provider == llm_provider)
            if risk_band_filter:
                stmt = stmt.where(Execution.risk_band == risk_band_filter)
            rows = session.scalars(stmt).all()
            return [_to_summary(r) for r in rows]
    except SQLAlchemyError as exc:
        logger.warning(f"Falha ao listar execuções: {exc}")
        return []


def get_execution(analysis_id: str) -> tuple[ExecutionSummary, StrideReport] | None:
    if not audit_enabled():
        return None
    try:
        init_db()
        with _session() as session:
            row = session.scalars(
                select(Execution).where(Execution.analysis_id == analysis_id)
            ).first()
            if row is None:
                return None
            report = StrideReport.model_validate(row.report_json)
            return _to_summary(row), report
    except (SQLAlchemyError, ValueError) as exc:
        logger.warning(f"Falha ao carregar execução {analysis_id}: {exc}")
        return None


def load_diagram_artifact(summary: ExecutionSummary, artifact_name: str) -> bytes | None:
    ref = _artifact_ref(summary, artifact_name)
    if not ref:
        return None
    return download_diagram(bucket=ref["bucket"], key=ref["key"])


def load_diagram_text(summary: ExecutionSummary, artifact_name: str) -> str | None:
    data = load_diagram_artifact(summary, artifact_name)
    if data is None:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        logger.warning(f"Artefato {artifact_name} não é UTF-8 válido ({summary.analysis_id})")
        return None


def load_diagram_bytes(summary: ExecutionSummary) -> bytes | None:
    """Load official diagram bytes (backward-compatible alias)."""
    return load_diagram_artifact(summary, DIAGRAMA_OFICIAL)


def restore_execution_to_session(analysis_id: str) -> bool:
    """Restore report (+ official diagram when available) into Streamlit session_state."""
    import streamlit as st

    loaded = get_execution(analysis_id)
    if loaded is None:
        return False

    summary, report = loaded
    st.session_state["report"] = report
    st.session_state["last_analysis"] = {
        "analysis_id": report.analysis_id,
        "filename": summary.filename,
        "generated_at": report.generated_at.isoformat(),
    }

    diagram_bytes = load_diagram_artifact(summary, DIAGRAMA_OFICIAL)
    if diagram_bytes:
        st.session_state["last_upload_bytes"] = diagram_bytes
        st.session_state["last_upload_name"] = summary.filename
    else:
        st.session_state.pop("last_upload_bytes", None)
        st.session_state["last_upload_name"] = summary.filename
        has_ref = bool(summary.diagram_s3_key or (summary.diagrams_s3 or {}).get(DIAGRAMA_OFICIAL))
        if has_ref:
            logger.warning(
                f"Restauração parcial {analysis_id}: relatório OK, diagrama oficial indisponível no S3."
            )
    return True


def export_executions_csv(summaries: list[ExecutionSummary]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(
        buf,
        fieldnames=[
            "analysis_id",
            "generated_at",
            "filename",
            "execution_source",
            "llm_provider",
            "embedding_provider",
            "embedding_model",
            "overall_risk_score",
            "risk_band",
            "component_count",
            "vulnerability_count",
            "detection_confidence_avg",
            "diagram_s3_bucket",
            "diagram_s3_key",
            "created_at",
        ],
    )
    writer.writeheader()
    for s in summaries:
        writer.writerow(
            {
                "analysis_id": s.analysis_id,
                "generated_at": s.generated_at.isoformat(),
                "filename": s.filename,
                "execution_source": s.execution_source,
                "llm_provider": s.llm_provider,
                "embedding_provider": s.embedding_provider,
                "embedding_model": s.embedding_model,
                "overall_risk_score": f"{s.overall_risk_score:.2f}",
                "risk_band": s.risk_band,
                "component_count": s.component_count,
                "vulnerability_count": s.vulnerability_count,
                "detection_confidence_avg": f"{s.detection_confidence_avg:.4f}",
                "diagram_s3_bucket": s.diagram_s3_bucket or "",
                "diagram_s3_key": s.diagram_s3_key or "",
                "created_at": s.created_at.isoformat(),
            }
        )
    return buf.getvalue().encode("utf-8")


def export_executions_json_zip(analysis_ids: list[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for aid in analysis_ids:
            loaded = get_execution(aid)
            if loaded is None:
                continue
            _, report = loaded
            zf.writestr(f"{aid}.json", export_json(report))
    return buf.getvalue()


def _execution_pdf_items(analysis_ids: list[str]) -> list[tuple[StrideReport, bytes | None, str | None]]:
    items: list[tuple[StrideReport, bytes | None, str | None]] = []
    for aid in analysis_ids:
        loaded = get_execution(aid)
        if loaded is None:
            continue
        summary, report = loaded
        diagram_bytes = load_diagram_bytes(summary)
        items.append((report, diagram_bytes, summary.diagram_content_type))
    return items


def export_executions_pdf_zip(analysis_ids: list[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for report, diagram_bytes, diagram_content_type in _execution_pdf_items(analysis_ids):
            pdf_bytes = export_pdf(
                report,
                diagram_bytes=diagram_bytes,
                diagram_content_type=diagram_content_type,
            )
            zf.writestr(f"{report.analysis_id}.pdf", pdf_bytes)
    return buf.getvalue()


def export_executions_combined_pdf(analysis_ids: list[str]) -> bytes:
    return export_pdf_combined(_execution_pdf_items(analysis_ids))


def export_execution_pdf(analysis_id: str) -> bytes | None:
    loaded = get_execution(analysis_id)
    if loaded is None:
        return None
    summary, report = loaded
    diagram_bytes = load_diagram_bytes(summary)
    return export_pdf(
        report,
        diagram_bytes=diagram_bytes,
        diagram_content_type=summary.diagram_content_type,
    )


def export_execution_json(analysis_id: str) -> bytes | None:
    loaded = get_execution(analysis_id)
    if loaded is None:
        return None
    _, report = loaded
    return export_json(report)


def export_execution_markdown(analysis_id: str) -> bytes | None:
    loaded = get_execution(analysis_id)
    if loaded is None:
        return None
    _, report = loaded
    return export_markdown(report)


def export_executions_markdown_zip(analysis_ids: list[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for aid in analysis_ids:
            md = export_execution_markdown(aid)
            if md:
                zf.writestr(f"{aid}.md", md)
    return buf.getvalue()


def distinct_llm_providers() -> list[str]:
    if not audit_enabled():
        return []
    try:
        init_db()
        with _session() as session:
            rows = session.scalars(select(Execution.llm_provider).distinct()).all()
            return sorted(r for r in rows if r)
    except SQLAlchemyError:
        return []


__all__ = [
    "ExecutionSummary",
    "check_db_health",
    "distinct_llm_providers",
    "export_execution_json",
    "export_execution_markdown",
    "export_execution_pdf",
    "export_executions_csv",
    "export_executions_json_zip",
    "export_executions_markdown_zip",
    "export_executions_combined_pdf",
    "export_executions_pdf_zip",
    "get_execution",
    "init_db",
    "list_executions",
    "load_diagram_artifact",
    "load_diagram_bytes",
    "load_diagram_text",
    "restore_execution_to_session",
    "save_execution",
]
