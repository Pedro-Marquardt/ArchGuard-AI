"""Unit tests for the ChromaDB RAG store (app/core/rag_store.py).

Uses ChromaDB's in-process `EphemeralClient` (no server/network needed) and
fully mocked embedding functions -- no real network calls, no downloading of
the sentence-transformers model.
"""
from __future__ import annotations

from pathlib import Path

import chromadb
import pytest

from app.core.rag_store import (
    RagStore,
    RagStoreError,
    _extract_metadata,
    _extract_title,
    chunk_markdown_document,
    collection_name_for_embedding,
    embed_fn_from_provider,
    local_embedding_function,
)
import app.core.rag_store as rag_store_module


def fake_embed_fn(texts: list[str]) -> list[list[float]]:
    """Deterministic, order-preserving embeddings for testing (no ML model)."""
    return [[float(len(t) % 50), float(sum(map(ord, t[:8])) % 100), 0.5] for t in texts]


SAMPLE_DOC = """# Test Document Title

> **Fonte:** Test Source
> **Tipo:** Test Type
> **Relevância para o projeto:** Test relevance justification

---

## 1. Short Section

{short_padding}

## 2. Large Section With Subsections

{large_padding}

### 2.1 Sub A

{sub_a_padding}

### 2.2 Sub B

{sub_b_padding}

## 3. Too Short

x
""".format(
    short_padding="This is a short section with just enough padding text to clear the minimum chunk size. " * 2,
    large_padding="Filler introductory sentence before the sub-headings kick in for this oversized section. " * 5,
    sub_a_padding="Sub-section A content padded out so it clears the minimum chunk length threshold nicely. " * 60,
    sub_b_padding="Sub-section B content padded out so it clears the minimum chunk length threshold nicely. " * 60,
)


@pytest.fixture
def sample_doc_path(tmp_path: Path) -> Path:
    doc_path = tmp_path / "01-test-doc.md"
    doc_path.write_text(SAMPLE_DOC, encoding="utf-8")
    return doc_path


class TestMetadataExtraction:
    def test_extracts_known_fields(self):
        metadata = _extract_metadata(SAMPLE_DOC)
        assert metadata["fonte"] == "Test Source"
        assert metadata["tipo"] == "Test Type"
        assert metadata["relevancia"] == "Test relevance justification"

    def test_missing_metadata_returns_empty_dict(self):
        assert _extract_metadata("# Just a title\n\nNo blockquote here.") == {}

    def test_extract_title(self):
        assert _extract_title(SAMPLE_DOC) == "Test Document Title"
        assert _extract_title("no heading here") == "Untitled"


class TestChunkMarkdownDocument:
    def test_splits_by_h2_sections(self, sample_doc_path: Path):
        chunks = chunk_markdown_document(sample_doc_path)
        section_titles = {c["metadata"]["section_title"] for c in chunks}
        assert "1. Short Section" in section_titles
        assert "2. Large Section With Subsections" in section_titles

    def test_skips_sections_below_minimum_length(self, sample_doc_path: Path):
        chunks = chunk_markdown_document(sample_doc_path)
        section_titles = {c["metadata"]["section_title"] for c in chunks}
        assert "3. Too Short" not in section_titles

    def test_large_section_is_split_by_h3(self, sample_doc_path: Path):
        chunks = chunk_markdown_document(sample_doc_path)
        large_section_chunks = [
            c for c in chunks if c["metadata"]["section_title"] == "2. Large Section With Subsections"
        ]
        # Should be split into sub-chunks, not returned as one oversized chunk.
        assert len(large_section_chunks) >= 2
        subsection_titles = {c["metadata"]["subsection_title"] for c in large_section_chunks}
        assert "2.1 Sub A" in subsection_titles
        assert "2.2 Sub B" in subsection_titles

    def test_short_section_is_not_split(self, sample_doc_path: Path):
        chunks = chunk_markdown_document(sample_doc_path)
        short_section_chunks = [c for c in chunks if c["metadata"]["section_title"] == "1. Short Section"]
        assert len(short_section_chunks) == 1
        assert short_section_chunks[0]["metadata"]["subsection_title"] == ""

    def test_chunk_ids_are_deterministic(self, sample_doc_path: Path):
        chunks_a = chunk_markdown_document(sample_doc_path)
        chunks_b = chunk_markdown_document(sample_doc_path)
        assert [c["id"] for c in chunks_a] == [c["id"] for c in chunks_b]

    def test_chunk_ids_are_unique_within_document(self, sample_doc_path: Path):
        chunks = chunk_markdown_document(sample_doc_path)
        ids = [c["id"] for c in chunks]
        assert len(ids) == len(set(ids))

    def test_chunk_ids_use_filename_prefix(self, sample_doc_path: Path):
        chunks = chunk_markdown_document(sample_doc_path)
        assert all(c["id"].startswith("doc_01_") for c in chunks)

    def test_metadata_includes_source_file_and_title(self, sample_doc_path: Path):
        chunks = chunk_markdown_document(sample_doc_path)
        assert all(c["metadata"]["source_file"] == "01-test-doc.md" for c in chunks)
        assert all(c["metadata"]["title"] == "Test Document Title" for c in chunks)
        assert all(c["metadata"]["fonte"] == "Test Source" for c in chunks)

    def test_enriched_metadata_includes_domain_tags(self, sample_doc_path: Path):
        chunks = chunk_markdown_document(sample_doc_path)
        assert chunks
        meta = chunks[0]["metadata"]
        assert meta.get("doc_id") == "01"
        assert meta.get("primary_domain")
        assert meta.get("domains")
        assert "component_types" in meta

    def test_no_none_values_in_metadata(self, sample_doc_path: Path):
        chunks = chunk_markdown_document(sample_doc_path)
        for chunk in chunks:
            assert all(v is not None for v in chunk["metadata"].values())


class TestRagStoreInMemory:
    def test_in_memory_starts_empty(self):
        store = RagStore.in_memory(collection_name="test_empty")
        assert store.count() == 0

    def test_ingest_returns_chunk_count(self, tmp_path: Path):
        (tmp_path / "01-doc.md").write_text(SAMPLE_DOC, encoding="utf-8")
        store = RagStore.in_memory(collection_name="test_ingest")

        chunk_count = store.ingest_markdown_files(tmp_path, fake_embed_fn)

        assert chunk_count > 0
        assert store.count() == chunk_count

    def test_readme_is_excluded_from_ingestion(self, tmp_path: Path):
        (tmp_path / "01-doc.md").write_text(SAMPLE_DOC, encoding="utf-8")
        (tmp_path / "README.md").write_text("# Index\n\nJust an index file, not real content.", encoding="utf-8")
        store = RagStore.in_memory(collection_name="test_readme_excluded")

        chunk_count = store.ingest_markdown_files(tmp_path, fake_embed_fn)

        # Only 01-doc.md's chunks should be counted; README.md contributes nothing.
        expected = len(chunk_markdown_document(tmp_path / "01-doc.md"))
        assert chunk_count == expected

    def test_reingesting_same_corpus_is_idempotent(self, tmp_path: Path):
        (tmp_path / "01-doc.md").write_text(SAMPLE_DOC, encoding="utf-8")
        store = RagStore.in_memory(collection_name="test_idempotent")

        first_count = store.ingest_markdown_files(tmp_path, fake_embed_fn)
        second_count = store.ingest_markdown_files(tmp_path, fake_embed_fn)

        assert first_count == second_count
        assert store.count() == first_count  # no duplication

    def test_ingest_missing_folder_raises(self):
        store = RagStore.in_memory(collection_name="test_missing_folder")
        with pytest.raises(RagStoreError):
            store.ingest_markdown_files("this/folder/does/not/exist", fake_embed_fn)

    def test_query_on_empty_collection_returns_empty_list(self):
        store = RagStore.in_memory(collection_name="test_query_empty")
        results = store.query("anything", fake_embed_fn, k=5)
        assert results == []

    def test_query_returns_expected_shape(self, tmp_path: Path):
        (tmp_path / "01-doc.md").write_text(SAMPLE_DOC, encoding="utf-8")
        store = RagStore.in_memory(collection_name="test_query_shape")
        store.ingest_markdown_files(tmp_path, fake_embed_fn)

        results = store.query("test query text", fake_embed_fn, k=2)

        assert 0 < len(results) <= 2
        for result in results:
            assert set(result.keys()) == {"id", "text", "metadata", "distance"}
            assert isinstance(result["text"], str)
            assert isinstance(result["metadata"], dict)

    def test_query_texts_returns_only_strings(self, tmp_path: Path):
        (tmp_path / "01-doc.md").write_text(SAMPLE_DOC, encoding="utf-8")
        store = RagStore.in_memory(collection_name="test_query_texts")
        store.ingest_markdown_files(tmp_path, fake_embed_fn)

        texts = store.query_texts("test query text", fake_embed_fn, k=2)

        assert all(isinstance(t, str) for t in texts)

    def test_query_k_larger_than_collection_size_does_not_error(self, tmp_path: Path):
        (tmp_path / "01-doc.md").write_text(SAMPLE_DOC, encoding="utf-8")
        store = RagStore.in_memory(collection_name="test_query_k_large")
        count = store.ingest_markdown_files(tmp_path, fake_embed_fn)

        results = store.query("test query", fake_embed_fn, k=count + 1000)

        assert len(results) == count

    def test_in_memory_default_collection_name(self):
        store = RagStore.in_memory()
        assert store.collection_name == "test__embedding"

    def test_collection_name_for_embedding(self):
        name = collection_name_for_embedding("openai", "text-embedding-3-small")
        assert name == "openai__text-embedding-3-small"
        long_name = collection_name_for_embedding("local", "paraphrase-multilingual-MiniLM-L12-v2")
        assert long_name.startswith("local__")

    def test_index_metadata_roundtrip(self, tmp_path: Path):
        (tmp_path / "01-doc.md").write_text(SAMPLE_DOC, encoding="utf-8")
        coll = collection_name_for_embedding("local", "test-model")
        store = RagStore.in_memory(collection_name=coll)
        store.ingest_markdown_files(tmp_path, fake_embed_fn)
        store.update_index_metadata(embedding_provider="local", embedding_model="test-model")
        assert store.is_indexed_for("local", "test-model")
        assert not store.is_indexed_for("openai", "test-model")

    def test_create_if_missing_false_on_empty_db(self):
        client = chromadb.EphemeralClient()
        store = RagStore(client=client, collection_name="missing_coll", create_if_missing=False)
        assert store.collection is None
        assert store.count() == 0
        assert store.get_index_metadata() == {}

    def test_create_if_missing_true_creates_collection(self):
        client = chromadb.EphemeralClient()
        store = RagStore(client=client, collection_name="new_coll", create_if_missing=True)
        assert store.collection is not None
        assert store.count() == 0

    def test_existing_collection_opened_without_recreate(self, tmp_path: Path):
        client = chromadb.EphemeralClient()
        (tmp_path / "01-doc.md").write_text(SAMPLE_DOC, encoding="utf-8")
        coll = collection_name_for_embedding("local", "m1")
        first = RagStore(client=client, collection_name=coll, create_if_missing=True)
        first.ingest_markdown_files(tmp_path, fake_embed_fn)
        first.update_index_metadata(embedding_provider="local", embedding_model="m1")
        assert first.count() > 0

        second = RagStore(client=client, collection_name=coll, create_if_missing=False)
        assert second.count() == first.count()
        assert second.is_indexed_for("local", "m1")


class TestLocalEmbeddingFunction:
    @pytest.fixture(autouse=True)
    def _clear_model_cache(self):
        rag_store_module._LOCAL_MODEL_CACHE.clear()
        yield
        rag_store_module._LOCAL_MODEL_CACHE.clear()

    def test_lazily_constructs_and_caches_model(self, mocker):
        import numpy as np

        mock_st_cls = mocker.patch("sentence_transformers.SentenceTransformer")
        mock_model = mock_st_cls.return_value
        # sentence-transformers returns numpy arrays; our embed_fn calls .tolist() per row.
        mock_model.encode.return_value = np.array([[0.1, 0.2], [0.3, 0.4]])

        embed = local_embedding_function("fake-model-A")
        result = embed(["text one", "text two"])

        assert result == [[0.1, 0.2], [0.3, 0.4]]
        mock_st_cls.assert_called_once_with("fake-model-A")

    def test_second_call_reuses_cached_model(self, mocker):
        import numpy as np

        mock_st_cls = mocker.patch("sentence_transformers.SentenceTransformer")
        mock_st_cls.return_value.encode.return_value = np.array([[1.0]])

        embed = local_embedding_function("fake-model-B")
        embed(["first call"])
        embed(["second call"])

        mock_st_cls.assert_called_once()  # constructed only once despite 2 embed() calls


class TestEmbedFnFromProvider:
    def test_uses_provider_embeddings_when_available(self, mocker):
        provider = mocker.Mock()
        provider.name = "openai"
        provider.embeddings.return_value = [[1.0, 2.0]]

        embed = embed_fn_from_provider(provider)
        result = embed(["hello"])

        assert result == [[1.0, 2.0]]
        provider.embeddings.assert_called_once_with(["hello"])

    def test_falls_back_to_local_model_on_provider_failure(self, mocker):
        provider = mocker.Mock()
        provider.name = "anthropic"
        provider.embeddings.side_effect = RuntimeError("no embeddings endpoint")

        fallback = mocker.patch("app.core.rag_store.local_embedding_function")
        fallback.return_value.return_value = [[9.0, 9.0]]

        embed = embed_fn_from_provider(provider)
        result = embed(["hello"])

        assert result == [[9.0, 9.0]]
