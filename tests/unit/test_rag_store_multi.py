"""Unit tests for RagStore.query_multi (dedupe, relevance filter, cap)."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from app.core.pipeline_trace import RagQuerySpec
from app.core.rag_store import RagStore


SAMPLE_DOC = """# Test Document Title

> **Fonte:** Test Source

## 1. Section Alpha

{alpha}

## 2. Section Beta

{beta}
""".format(
    alpha="Alpha content with enough padding to pass minimum chunk length. " * 8,
    beta="Beta content with enough padding to pass minimum chunk length. " * 8,
)


@pytest.fixture
def store_with_chunks(tmp_path: Path) -> RagStore:
    doc = tmp_path / "01-doc.md"
    doc.write_text(SAMPLE_DOC, encoding="utf-8")
    store = RagStore.in_memory(collection_name="test_query_multi")
    store.ingest_markdown_files(tmp_path, lambda texts: [[float(len(t)), 0.5, 0.1] for t in texts])
    return store


class TestQueryMulti:
    def test_dedupes_same_chunk_from_multiple_queries(self, store_with_chunks: RagStore, mocker):
        store = store_with_chunks
        first_id = store.query("alpha", lambda t: [[1.0, 0.0, 0.0]], k=1)[0]["id"]

        def embed_same(_texts):
            return [[1.0, 0.0, 0.0]]

        queries = [
            RagQuerySpec(label="global", text="alpha section"),
            RagQuerySpec(label="per_type:compute", text="alpha section again"),
        ]
        result = store.query_multi(queries, embed_same, k_per_query=2, max_total=10, min_relevance=0.0)
        ids = [h.chunk_id for h in result.all_hits]
        assert ids.count(first_id) <= 1

    def test_filters_by_min_relevance(self, store_with_chunks: RagStore):
        store = store_with_chunks
        queries = [RagQuerySpec(label="global", text="test")]
        result = store.query_multi(
            queries,
            lambda texts: [[99.0, 99.0, 99.0] for _ in texts],
            k_per_query=5,
            max_total=10,
            min_relevance=0.99,
        )
        assert result.prompt_hits == []

    def test_respects_max_total_cap(self, store_with_chunks: RagStore):
        store = store_with_chunks
        queries = [RagQuerySpec(label="global", text="content")]
        result = store.query_multi(
            queries,
            lambda texts: [[float(i), 0.1, 0.1] for i, _ in enumerate(texts)],
            k_per_query=10,
            max_total=1,
            min_relevance=0.0,
        )
        assert len(result.prompt_hits) == 1
        assert result.chunks_filtered_out >= 0

    def test_respects_per_type_quota_before_global_cap(self, tmp_path: Path):
        doc_a = tmp_path / "06-cloud.md"
        doc_b = tmp_path / "08-micro.md"
        doc_a.write_text(
            "# Cloud\n\n## 1. Database\n\n"
            + "Database tampering in cloud architectures with enough padding. " * 8,
            encoding="utf-8",
        )
        doc_b.write_text(
            "# Micro\n\n## 1. Gateway\n\n"
            + "Gateway spoofing in microservices with enough padding text. " * 8,
            encoding="utf-8",
        )
        store = RagStore.in_memory(collection_name="test_quota")
        store.ingest_markdown_files(tmp_path, lambda texts: [[float(len(t)), 0.1, 0.2] for t in texts])
        queries = [
            RagQuerySpec(label="per_type:compute", text="cloud database tampering"),
            RagQuerySpec(label="per_type:database", text="database cloud"),
            RagQuerySpec(label="global", text="gateway"),
        ]
        result = store.query_multi(
            queries,
            lambda texts: [[float(len(t)), 0.05, 0.05] for t in texts],
            k_per_query=3,
            max_total=3,
            min_relevance=0.0,
            per_type_quota=1,
        )
        assert len(result.prompt_hits) >= 2
        assert len({h.chunk_id for h in result.prompt_hits}) == len(result.prompt_hits)

    def test_empty_queries_returns_empty_result(self):
        store = RagStore.in_memory(collection_name="test_empty_multi")
        result = store.query_multi([], MagicMock(), k_per_query=5)
        assert result.all_hits == []
        assert result.prompt_hits == []
