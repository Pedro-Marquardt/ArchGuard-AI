"""Unit tests for app.ui.page_executions helpers."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from app.audit.store import ExecutionSummary
from app.ui.page_executions import apply_execution_filters


def _summary(filename: str, component_count: int) -> ExecutionSummary:
    now = datetime.now(timezone.utc)
    return ExecutionSummary(
        id=uuid4(),
        analysis_id=f"analysis-{filename}",
        generated_at=now,
        filename=filename,
        llm_provider="openai",
        embedding_provider="local",
        embedding_model="all-MiniLM-L6-v2",
        overall_risk_score=5.0,
        risk_band="medium",
        component_count=component_count,
        vulnerability_count=2,
        detection_confidence_avg=0.8,
        diagram_s3_bucket=None,
        diagram_s3_key=None,
        diagram_content_type=None,
        diagrams_s3=None,
        created_at=now,
    )


class TestApplyExecutionFilters:
    def test_filter_by_filename_substring(self):
        items = [
            _summary("web-architecture.png", 3),
            _summary("api-flow.svg", 5),
        ]
        result = apply_execution_filters(items, name_query="web")
        assert len(result) == 1
        assert result[0].filename == "web-architecture.png"

    def test_filter_by_exact_component_count(self):
        items = [
            _summary("a.png", 3),
            _summary("b.png", 5),
        ]
        result = apply_execution_filters(items, component_count=5)
        assert len(result) == 1
        assert result[0].filename == "b.png"

    def test_zero_component_count_means_any(self):
        items = [_summary("a.png", 3), _summary("b.png", 5)]
        assert len(apply_execution_filters(items, component_count=0)) == 2

    def test_combined_filters(self):
        items = [
            _summary("prod-web.png", 4),
            _summary("prod-api.png", 4),
            _summary("dev-web.png", 2),
        ]
        result = apply_execution_filters(items, name_query="prod", component_count=4)
        assert len(result) == 2
        assert all("prod" in s.filename for s in result)
        assert all(s.component_count == 4 for s in result)
