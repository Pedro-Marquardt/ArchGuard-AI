"""Unit tests for app.core.pipeline_trace."""
from __future__ import annotations

import time

import pytest

from app.core.pipeline_trace import (
    PIPELINE_PHASE_LABELS,
    PipelineTrace,
    RagChunkHit,
    RagMultiQueryResult,
    RagQuerySpec,
    chunk_source_doc,
    log_pipeline_event,
    pipeline_phase_label,
    relevance_from_distance,
    text_preview,
)


class TestRagQuerySpec:
    def test_to_dict(self):
        spec = RagQuerySpec(label="global", text="STRIDE query text")
        assert spec.to_dict() == {"label": "global", "text": "STRIDE query text"}


class TestRagChunkHit:
    def test_to_dict_rounds_numeric_fields(self):
        hit = RagChunkHit(
            chunk_id="doc_01_s01",
            query_label="per_type:gateway",
            query_index=1,
            distance=0.123456789,
            relevance_score=0.87654321,
            source_doc="STRIDE Overview",
            text_preview="preview",
            text="full text",
            included_in_prompt=True,
        )
        d = hit.to_dict()
        assert d["distance"] == pytest.approx(0.123457, rel=1e-5)
        assert d["relevance_score"] == pytest.approx(0.8765, rel=1e-4)
        assert d["included_in_prompt"] is True


class TestRagMultiQueryResult:
    def test_chunks_filtered_out_counts_relevance_and_cap(self):
        hits = [
            RagChunkHit("a", "global", 0, 0.1, 0.9, "doc", "p", "t"),
            RagChunkHit("b", "global", 0, 0.5, 0.5, "doc", "p", "t"),
            RagChunkHit("c", "global", 0, 0.8, 0.2, "doc", "p", "t"),
        ]
        result = RagMultiQueryResult(
            all_hits=hits,
            prompt_hits=[hits[0]],
            min_relevance=0.35,
            max_total=1,
        )
        assert result.chunks_filtered_out == 2
        assert result.avg_relevance == pytest.approx(0.9)


class TestPipelineTrace:
    def test_new_generates_analysis_id(self):
        trace = PipelineTrace.new("diagram.png")
        assert trace.analysis_id.startswith("analysis-")
        assert trace.filename == "diagram.png"

    def test_phase_records_duration(self):
        trace = PipelineTrace.new("x.png", analysis_id="analysis-test")
        with trace.phase("image_load") as phase:
            phase.payload = {"has_image": True}
            time.sleep(0.01)
        assert len(trace.phases) == 1
        assert trace.phases[0].name == "image_load"
        assert trace.phases[0].duration_ms >= 5
        assert trace.phases[0].payload["has_image"] is True

    def test_to_dict_includes_phases_and_total(self):
        trace = PipelineTrace.new("a.png", analysis_id="analysis-abc")
        with trace.phase("rag") as phase:
            phase.payload = {"chunks_in_prompt": 3}
        d = trace.to_dict()
        assert d["analysis_id"] == "analysis-abc"
        assert d["filename"] == "a.png"
        assert len(d["phases"]) == 1
        assert d["total_duration_ms"] >= 0


class TestHelpers:
    def test_text_preview_truncates(self):
        long_text = "x" * 400
        assert len(text_preview(long_text)) == 300
        assert text_preview(long_text).endswith("...")

    def test_chunk_source_doc_prefers_title(self):
        assert chunk_source_doc({"title": "T", "fonte": "F"}) == "T"
        assert chunk_source_doc({"fonte": "F"}) == "F"
        assert chunk_source_doc(None) == "unknown"

    def test_relevance_from_distance(self):
        assert relevance_from_distance(0.0) == 1.0
        assert relevance_from_distance(1.0) == 0.0
        assert relevance_from_distance(1.5) == 0.0

    def test_log_pipeline_event_emits_structured_log(self):
        log_pipeline_event("rag_queries_built", "analysis-x", queries=[{"label": "global", "text": "q"}])


class TestPipelinePhaseLabels:
    def test_pipeline_phase_label_known_key(self):
        assert pipeline_phase_label("rag") == PIPELINE_PHASE_LABELS["rag"]

    def test_pipeline_phase_label_unknown_key_returns_key(self):
        assert pipeline_phase_label("unknown_phase") == "unknown_phase"
