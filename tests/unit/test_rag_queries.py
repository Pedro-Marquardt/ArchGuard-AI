"""Unit tests for build_rag_queries (YOLO-aware multi-query RAG)."""
from __future__ import annotations

from app.core.prompts import build_rag_queries


class TestBuildRagQueries:
    def test_global_query_always_present(self):
        queries = build_rag_queries([{"name": "App", "type": "compute"}])
        labels = [q.label for q in queries]
        assert labels[0] == "global"
        assert "compute" in queries[0].text

    def test_per_type_query_includes_names_and_stride(self):
        components = [
            {"name": "API GW", "type": "gateway", "source": "yolo", "confidence": 0.82},
            {"name": "ALB", "type": "gateway", "source": "yolo", "confidence": 0.78},
        ]
        queries = build_rag_queries(components)
        per_type = next(q for q in queries if q.label == "per_type:gateway")
        assert "API GW" in per_type.text
        assert "ALB" in per_type.text
        assert "spoofing" in per_type.text.lower()
        assert "0.80" in per_type.text  # avg yolo conf

    def test_trust_boundary_query_when_gateway_or_actor(self):
        queries = build_rag_queries([{"name": "User", "type": "actor"}])
        assert any(q.label == "trust_boundary" for q in queries)

    def test_no_trust_boundary_for_internal_only_types(self):
        queries = build_rag_queries([{"name": "DB", "type": "database"}])
        assert not any(q.label == "trust_boundary" for q in queries)

    def test_empty_components_still_returns_global(self):
        queries = build_rag_queries([])
        assert len(queries) == 1
        assert queries[0].label == "global"
        assert "generic" in queries[0].text.lower()

    def test_hybrid_source_does_not_add_yolo_conf_note(self):
        components = [{"name": "Svc", "type": "compute", "source": "hybrid", "confidence": 0.9}]
        per_type = next(q for q in build_rag_queries(components) if q.label == "per_type:compute")
        assert "YOLO avg confidence" not in per_type.text
