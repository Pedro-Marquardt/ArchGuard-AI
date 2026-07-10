"""RAG index readiness checks for gating analysis."""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..core.rag_ingest import (
    collection_name_for_embedding,
    list_rag_collections,
    rag_index_fingerprint,
    rag_store_for_embedding,
)
from ..core.rag_store import RagStoreError

if TYPE_CHECKING:
    from .sidebar import SidebarConfig


def get_rag_store_for_config(
    embedding_provider: str,
    embedding_model: str,
    *,
    create_if_missing: bool = False,
):
    return rag_store_for_embedding(
        embedding_provider,
        embedding_model,
        create_if_missing=create_if_missing,
    )


def is_rag_ready_for_analysis(config: "SidebarConfig") -> tuple[bool, str]:
    """True when Chroma has chunks indexed with the current embedding config."""
    provider = config.embedding_provider_name
    model = config.embedding_model
    fingerprint = rag_index_fingerprint(provider, model)
    coll_name = collection_name_for_embedding(provider, model)

    try:
        store = get_rag_store_for_config(provider, model, create_if_missing=False)
    except RagStoreError as exc:
        return False, f"ChromaDB indisponível: {exc}"

    count = store.count()
    if count == 0:
        return (
            False,
            f"Base RAG vazia para `{coll_name}`. Vá em **Base RAG**, configure o embedding "
            "e clique em **Ingerir base RAG**.",
        )

    if not store.is_indexed_for(provider, model):
        return (
            False,
            f"Collection `{coll_name}` não corresponde ao fingerprint `{fingerprint}`. "
            "Reingira em **Base RAG**.",
        )

    return True, f"RAG pronto — {count} chunk(s) em `{coll_name}` (`{fingerprint}`)"


def get_rag_status_summary(embedding_provider: str, embedding_model: str) -> dict:
    """Return connection/count/metadata summary for the RAG setup page."""
    coll_name = collection_name_for_embedding(embedding_provider, embedding_model)
    out: dict = {
        "connected": False,
        "collection_name": coll_name,
        "chunk_count": 0,
        "indexed_provider": None,
        "indexed_model": None,
        "matches_config": False,
        "other_collections": [],
        "message": "",
    }
    try:
        store = get_rag_store_for_config(embedding_provider, embedding_model, create_if_missing=False)
        out["connected"] = True
        out["chunk_count"] = store.count()
        meta = store.get_index_metadata()
        out["indexed_provider"] = meta.get("embedding_provider")
        out["indexed_model"] = meta.get("embedding_model")
        out["matches_config"] = store.is_indexed_for(embedding_provider, embedding_model)
        out["other_collections"] = [
            name for name in list_rag_collections() if name != coll_name and "__" in name
        ]
        out["message"] = "OK" if out["matches_config"] and out["chunk_count"] > 0 else "Reindexação necessária"
    except RagStoreError as exc:
        out["message"] = str(exc)
    return out


__all__ = [
    "get_rag_status_summary",
    "get_rag_store_for_config",
    "is_rag_ready_for_analysis",
]
