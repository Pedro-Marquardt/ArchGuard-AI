"""Unit tests for app.core.rag_ingest."""
from __future__ import annotations

from pathlib import Path

import pytest

from app.core.rag_ingest import (
    collection_name_for_embedding,
    embedding_config_from_cli,
    rag_index_fingerprint,
    run_rag_ingest,
)


class TestRagIngestHelpers:
    def test_fingerprint(self):
        assert rag_index_fingerprint("local", "paraphrase-multilingual-MiniLM-L12-v2") == (
            "local:paraphrase-multilingual-MiniLM-L12-v2"
        )

    def test_collection_name_for_embedding(self):
        assert collection_name_for_embedding("openai", "text-embedding-3-small") == (
            "openai__text-embedding-3-small"
        )

    def test_embedding_config_from_cli_local(self):
        cfg = embedding_config_from_cli(provider="local")
        assert cfg["embedding_provider_name"] == "local"
        assert cfg["embedding_mode"] == "local"
        assert cfg["embedding_model"]

    def test_embedding_config_from_cli_ollama(self):
        cfg = embedding_config_from_cli(
            provider="ollama",
            embedding_model="nomic-embed-text",
            base_url="http://localhost:11434",
        )
        assert cfg["embedding_provider_name"] == "ollama"
        assert cfg["embedding_base_url"] == "http://localhost:11434"


class TestRunRagIngestSkip:
    def test_skips_when_index_already_valid(self, tmp_path: Path, monkeypatch):
        (tmp_path / "01-doc.md").write_text(
            "# Title\n\n## One\n\nEnough content here for chunking threshold. " * 3,
            encoding="utf-8",
        )

        class FakeStore:
            collection_name = "local__test-model"

            def is_indexed_for(self, provider: str, model: str) -> bool:
                return True

            def count(self) -> int:
                return 109

            def ingest_markdown_files(self, *args, **kwargs):
                raise AssertionError("ingest should be skipped")

        monkeypatch.setattr(
            "app.core.rag_ingest.rag_store_for_embedding",
            lambda *args, **kwargs: FakeStore(),
        )
        cfg = embedding_config_from_cli(provider="local")
        result = run_rag_ingest(emb_cfg=cfg, source_dir=tmp_path, force=False)
        assert result.skipped is True
        assert result.chunk_count == 0
        assert result.total_chunks == 109
        assert result.collection_name.startswith("local__")

    def test_force_runs_ingest(self, tmp_path: Path, monkeypatch):
        (tmp_path / "01-doc.md").write_text(
            "# Title\n\n## One\n\nEnough content here for chunking threshold. " * 3,
            encoding="utf-8",
        )
        ingest_called = {"value": False}

        class FakeStore:
            collection_name = "local__test-model"

            def is_indexed_for(self, provider: str, model: str) -> bool:
                return True

            def count(self) -> int:
                return 109

            def ingest_markdown_files(self, folder, embed_fn, batch_size=32):
                ingest_called["value"] = True
                return 3

            def update_index_metadata(self, **kwargs):
                pass

        monkeypatch.setattr(
            "app.core.rag_ingest.rag_store_for_embedding",
            lambda *args, **kwargs: FakeStore(),
        )
        monkeypatch.setattr(
            "app.core.rag_ingest.build_embed_fn_for_config",
            lambda _cfg: lambda texts: [[0.1, 0.2] for _ in texts],
        )
        cfg = embedding_config_from_cli(provider="local")
        result = run_rag_ingest(emb_cfg=cfg, source_dir=tmp_path, force=True)
        assert ingest_called["value"] is True
        assert result.skipped is False
        assert result.chunk_count == 3
