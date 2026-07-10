"""Unit tests for app.audit.store (SQLite in-memory)."""
from __future__ import annotations

import importlib

import pytest

from app.audit.store import (
    ExecutionSummary,
    export_executions_csv,
    get_execution,
    list_executions,
    load_diagram_artifact,
    restore_execution_to_session,
    save_execution,
)
from app.storage.diagrams import DIAGRAMA_APRIMORADO, DIAGRAMA_FLOW_DATA, DIAGRAMA_OFICIAL


def _mock_diagrams_s3_refs(**kwargs):
    aid = kwargs["analysis_id"]
    refs = {
        DIAGRAMA_OFICIAL: {
            "bucket": "archguard-diagrams",
            "key": f"executions/{aid}/diagrama_oficial.png",
            "content_type": "image/png",
        },
    }
    if kwargs.get("mermaid"):
        refs[DIAGRAMA_FLOW_DATA] = {
            "bucket": "archguard-diagrams",
            "key": f"executions/{aid}/diagrama_flow_data.mmd",
            "content_type": "text/plain",
        }
    if kwargs.get("improved"):
        refs[DIAGRAMA_APRIMORADO] = {
            "bucket": "archguard-diagrams",
            "key": f"executions/{aid}/diagrama_aprimorado.mmd",
            "content_type": "text/plain",
        }
    return refs


@pytest.fixture
def audit_store(monkeypatch, sample_report, fake_image_bytes):
    monkeypatch.setenv("DATABASE_URL", "sqlite+pysqlite:///:memory:")
    monkeypatch.setenv("S3_ENDPOINT_URL", "http://minio:9000")
    monkeypatch.setenv("S3_ACCESS_KEY", "k")
    monkeypatch.setenv("S3_SECRET_KEY", "s")

    import app.audit.store as store
    import app.config as config

    importlib.reload(config)
    store._engine = None
    store._SessionLocal = None
    store.init_db()

    monkeypatch.setattr(store, "build_diagrams_s3_refs", _mock_diagrams_s3_refs)

    return store


class TestAuditStore:
    def test_save_and_list(self, audit_store, sample_report, fake_image_bytes):
        ok = save_execution(
            sample_report,
            llm_provider="openai",
            embedding_provider="local",
            embedding_model="all-MiniLM-L6-v2",
            diagram_bytes=fake_image_bytes,
            diagram_filename="diagram.png",
        )
        assert ok is True
        rows = list_executions()
        assert len(rows) == 1
        assert rows[0].analysis_id == sample_report.analysis_id
        assert rows[0].diagram_s3_key is not None
        assert rows[0].diagrams_s3 is not None
        assert DIAGRAMA_OFICIAL in rows[0].diagrams_s3
        assert DIAGRAMA_FLOW_DATA in rows[0].diagrams_s3

    def test_save_with_improved_diagram(self, audit_store, sample_report, fake_image_bytes):
        report = sample_report.model_copy(
            update={"improved_mermaid_diagram": "graph LR\nA-->B"}
        )
        save_execution(
            report,
            llm_provider="openai",
            embedding_provider="local",
            embedding_model="local",
            diagram_bytes=fake_image_bytes,
            diagram_filename="diagram.png",
        )
        rows = list_executions()
        assert DIAGRAMA_APRIMORADO in (rows[0].diagrams_s3 or {})

    def test_duplicate_skipped(self, audit_store, sample_report, fake_image_bytes):
        save_execution(
            sample_report,
            llm_provider="openai",
            embedding_provider="local",
            embedding_model="local",
            diagram_bytes=fake_image_bytes,
            diagram_filename="diagram.png",
        )
        ok = save_execution(
            sample_report,
            llm_provider="openai",
            embedding_provider="local",
            embedding_model="local",
            diagram_bytes=fake_image_bytes,
            diagram_filename="diagram.png",
        )
        assert ok is False
        assert len(list_executions()) == 1

    def test_get_execution_roundtrip(self, audit_store, sample_report, fake_image_bytes):
        save_execution(
            sample_report,
            llm_provider="openai",
            embedding_provider="local",
            embedding_model="local",
            diagram_bytes=fake_image_bytes,
            diagram_filename="diagram.png",
        )
        loaded = get_execution(sample_report.analysis_id)
        assert loaded is not None
        summary, report = loaded
        assert summary.llm_provider == "openai"
        assert report.analysis_id == sample_report.analysis_id
        assert len(report.vulnerabilities) == len(sample_report.vulnerabilities)

    def test_restore_execution_to_session(self, audit_store, sample_report, fake_image_bytes, monkeypatch):
        save_execution(
            sample_report,
            llm_provider="openai",
            embedding_provider="local",
            embedding_model="local",
            diagram_bytes=fake_image_bytes,
            diagram_filename="diagram.png",
        )
        session: dict = {}
        monkeypatch.setattr("streamlit.session_state", session)
        monkeypatch.setattr(
            audit_store,
            "load_diagram_artifact",
            lambda summary, name: fake_image_bytes if name == DIAGRAMA_OFICIAL else None,
        )

        ok = restore_execution_to_session(sample_report.analysis_id)
        assert ok is True
        assert session["last_upload_bytes"] == fake_image_bytes
        assert session["last_upload_name"] == "diagram.png"
        assert session["report"].analysis_id == sample_report.analysis_id

    def test_restore_partial_without_diagram_bytes(self, audit_store, sample_report, monkeypatch):
        save_execution(
            sample_report,
            llm_provider="openai",
            embedding_provider="local",
            embedding_model="local",
            diagram_bytes=b"png",
            diagram_filename="diagram.png",
        )
        session: dict = {}
        monkeypatch.setattr("streamlit.session_state", session)
        monkeypatch.setattr(audit_store, "load_diagram_artifact", lambda summary, name: None)

        ok = restore_execution_to_session(sample_report.analysis_id)
        assert ok is True
        assert "last_upload_bytes" not in session
        assert session["last_upload_name"] == "diagram.png"
        assert session["report"].analysis_id == sample_report.analysis_id

    def test_load_diagram_artifact_legacy_columns(self, audit_store, fake_image_bytes, monkeypatch):
        from datetime import datetime, timezone
        from uuid import uuid4

        monkeypatch.setattr(
            audit_store,
            "download_diagram",
            lambda **kwargs: fake_image_bytes,
        )
        summary = ExecutionSummary(
            id=uuid4(),
            analysis_id="analysis-legacy",
            generated_at=datetime.now(timezone.utc),
            filename="old.png",
            llm_provider="openai",
            embedding_provider="local",
            embedding_model="local",
            overall_risk_score=5.0,
            risk_band="medium",
            component_count=1,
            vulnerability_count=1,
            detection_confidence_avg=0.8,
            diagram_s3_bucket="archguard-diagrams",
            diagram_s3_key="executions/old/diagram.png",
            diagram_content_type="image/png",
            diagrams_s3=None,
            created_at=datetime.now(timezone.utc),
        )
        data = load_diagram_artifact(summary, DIAGRAMA_OFICIAL)
        assert data == fake_image_bytes

    def test_export_csv(self, audit_store, sample_report, fake_image_bytes):
        save_execution(
            sample_report,
            llm_provider="openai",
            embedding_provider="local",
            embedding_model="local",
            diagram_bytes=fake_image_bytes,
            diagram_filename="diagram.png",
        )
        rows = list_executions()
        csv_bytes = export_executions_csv(rows)
        text = csv_bytes.decode("utf-8")
        assert "analysis_id" in text
        assert sample_report.analysis_id in text

    def test_export_markdown_zip(self, audit_store, sample_report, fake_image_bytes):
        from app.audit.store import export_executions_markdown_zip

        save_execution(
            sample_report,
            llm_provider="openai",
            embedding_provider="local",
            embedding_model="local",
            diagram_bytes=fake_image_bytes,
            diagram_filename="diagram.png",
        )
        z = export_executions_markdown_zip([sample_report.analysis_id])
        assert z[:2] == b"PK"
        assert len(z) > 100

    def test_export_pdf_zip_and_combined(self, audit_store, sample_report, fake_image_bytes):
        from app.audit.store import export_executions_combined_pdf, export_executions_pdf_zip

        save_execution(
            sample_report,
            llm_provider="openai",
            embedding_provider="local",
            embedding_model="local",
            diagram_bytes=fake_image_bytes,
            diagram_filename="diagram.png",
        )
        aid = sample_report.analysis_id
        zip_bytes = export_executions_pdf_zip([aid])
        combined = export_executions_combined_pdf([aid])
        assert zip_bytes[:2] == b"PK"
        assert combined[:4] == b"%PDF"
        assert len(combined) > 500
