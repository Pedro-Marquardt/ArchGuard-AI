"""Unit tests for RagQueryAgent label normalization."""
from __future__ import annotations

from app.core.agents.rag_query_agent import _normalize_agent_queries
from app.core.pipeline_trace import RagQuerySpec
from app.core.prompts import build_rag_queries


class TestNormalizeAgentQueries:
    def test_generic_labels_use_full_fallback(self):
        components = [{"name": "DB", "type": "database"}]
        fallback = build_rag_queries(components)
        generic = [RagQuerySpec(label="Database Threats", text="db threats")]
        specs, note = _normalize_agent_queries(generic, fallback, {"database"})
        assert any(s.label == "per_type:database" for s in specs)
        assert "fallback" in note

    def test_missing_per_type_merged_from_fallback(self):
        components = [
            {"name": "GW", "type": "gateway"},
            {"name": "DB", "type": "database"},
        ]
        fallback = build_rag_queries(components)
        partial = [
            RagQuerySpec(label="global", text="global"),
            RagQuerySpec(label="per_type:gateway", text="gw"),
        ]
        specs, note = _normalize_agent_queries(partial, fallback, {"gateway", "database"})
        labels = {s.label for s in specs}
        assert "per_type:gateway" in labels
        assert "per_type:database" in labels
        assert "database" in note
