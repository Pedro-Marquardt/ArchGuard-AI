"""Shared RAG ingestion logic for UI and CLI."""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from loguru import logger

from ..llm.factory import get_provider
from ..secrets import resolve_secret
from .rag_store import (
    META_EMBEDDING_MODEL,
    META_EMBEDDING_PROVIDER,
    META_INGESTED_AT,
    META_SOURCE_SIGNATURE,
    SUPPORTED_RAG_EXTENSIONS,
    EmbedFn,
    RagStore,
    RagStoreError,
    collection_name_for_embedding,
    embed_fn_from_provider,
    local_embedding_function,
)

_LOCAL_PROVIDERS = frozenset({"ollama", "lmstudio"})
_EMBEDDING_ENV_KEYS = {
    "openai": "OPENAI_API_KEY",
}


@dataclass
class IngestResult:
    doc_count: int
    chunk_count: int
    total_chunks: int
    fingerprint: str
    collection_name: str
    skipped: bool = False


def default_rag_source_dir() -> Path:
    return Path(os.getenv("RAG_SOURCE", "RAG"))


def rag_index_fingerprint(embedding_provider: str, embedding_model: str) -> str:
    return f"{embedding_provider}:{embedding_model}"


def chroma_connection_kwargs() -> dict:
    return {
        "host": os.environ.get("CHROMA_HOST", "localhost"),
        "port": int(os.environ.get("CHROMA_PORT", "8000")),
        "token": os.environ.get("CHROMA_TOKEN") or None,
    }


def rag_store_for_embedding(
    embedding_provider: str,
    embedding_model: str,
    *,
    create_if_missing: bool = False,
) -> RagStore:
    """Open the Chroma collection dedicated to one embedding fingerprint."""
    return RagStore(
        **chroma_connection_kwargs(),
        collection_name=collection_name_for_embedding(embedding_provider, embedding_model),
        create_if_missing=create_if_missing,
    )


def list_rag_collections() -> list[str]:
    """List collection names in Chroma (for UI/debug)."""
    try:
        store = RagStore(**chroma_connection_kwargs(), collection_name="probe__unused", create_if_missing=False)
        names = sorted(RagStore._collection_names(store.client))
        return names
    except RagStoreError:
        return []


def embedding_config_from_cli(
    *,
    provider: str,
    embedding_model: Optional[str] = None,
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
) -> dict:
    """Build embedding config dict compatible with UI ``read_embedding_config``."""
    mode = "local" if provider == "local" else "provider"
    name = "local" if provider == "local" else provider
    model = embedding_model or ""
    if not model and provider == "local":
        from ..llm.model_catalog import get_default_model

        model = get_default_model("local", "embedding")
    elif not model:
        from ..llm.model_catalog import get_default_model

        model = get_default_model(provider, "embedding")

    return {
        "embedding_mode": mode,
        "embedding_provider_name": name,
        "embedding_model": model,
        "embedding_api_key": api_key,
        "embedding_base_url": base_url or "",
        "embedding_secret_source": "manual",
        "embedding_secret_ref": None,
    }


def _resolve_embedding_credential(emb_cfg: dict) -> Optional[str]:
    provider = emb_cfg["embedding_provider_name"]
    if provider in _LOCAL_PROVIDERS or provider == "local":
        return emb_cfg.get("embedding_api_key")
    ref = emb_cfg.get("embedding_secret_ref") if emb_cfg.get("embedding_secret_source") == "vault" else None
    return resolve_secret(
        manual_value=emb_cfg.get("embedding_api_key"),
        secret_ref=ref,
        env_var=_EMBEDDING_ENV_KEYS.get(provider),
    )


def build_embed_fn_for_config(emb_cfg: dict) -> EmbedFn:
    """Build embed_fn from embedding config (UI or CLI)."""
    if emb_cfg.get("embedding_mode") == "local" or emb_cfg["embedding_provider_name"] == "local":
        return local_embedding_function(emb_cfg["embedding_model"])

    provider = emb_cfg["embedding_provider_name"]
    credential = _resolve_embedding_credential(emb_cfg)
    if provider == "openai" and not credential:
        raise ValueError("OpenAI embedding requer credencial (Vault, sessão ou OPENAI_API_KEY).")

    kwargs: dict = {"embedding_model": emb_cfg["embedding_model"]}
    if provider in _LOCAL_PROVIDERS:
        base_url = (emb_cfg.get("embedding_base_url") or "").strip()
        if not base_url:
            raise ValueError(f"Informe o host para {provider}.")
        kwargs["base_url"] = base_url

    llm_provider = get_provider(provider, api_key=credential, **kwargs)
    return embed_fn_from_provider(llm_provider, local_model_name=emb_cfg["embedding_model"])


def _build_source_signature(folder: Path) -> str:
    """Stable signature of supported RAG files to detect corpus changes."""
    files = [
        f
        for f in folder.iterdir()
        if f.is_file()
        and f.suffix.lower() in SUPPORTED_RAG_EXTENSIONS
        and f.name.lower() != "readme.md"
    ]
    payload = "|".join(
        f"{f.name}:{f.stat().st_size}:{int(f.stat().st_mtime_ns)}" for f in sorted(files)
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def run_rag_ingest(
    *,
    emb_cfg: dict,
    source_dir: Path | None = None,
    chroma_host: str | None = None,
    chroma_port: int | None = None,
    chroma_token: str | None = None,
    batch_size: int = 32,
    force: bool = False,
) -> IngestResult:
    """Ingest markdown + spreadsheet corpus into ChromaDB."""
    folder = source_dir or default_rag_source_dir()
    if not folder.is_dir():
        raise RagStoreError(f"Pasta RAG não encontrada: {folder}")

    provider = emb_cfg["embedding_provider_name"]
    model = emb_cfg["embedding_model"]
    fingerprint = rag_index_fingerprint(provider, model)
    coll_name = collection_name_for_embedding(provider, model)

    if chroma_host is not None or chroma_port is not None or chroma_token is not None:
        store = RagStore(
            host=chroma_host or os.environ.get("CHROMA_HOST", "localhost"),
            port=chroma_port if chroma_port is not None else int(os.environ.get("CHROMA_PORT", "8000")),
            token=chroma_token if chroma_token is not None else (os.environ.get("CHROMA_TOKEN") or None),
            collection_name=coll_name,
            create_if_missing=True,
        )
    else:
        store = rag_store_for_embedding(provider, model, create_if_missing=True)

    doc_count = len(
        [
            f
            for f in folder.iterdir()
            if f.is_file()
            and f.suffix.lower() in SUPPORTED_RAG_EXTENSIONS
            and f.name.lower() != "readme.md"
        ]
    )
    if doc_count == 0:
        exts = ", ".join(SUPPORTED_RAG_EXTENSIONS)
        raise RagStoreError(
            f"Nenhum arquivo RAG suportado ({exts}) em '{folder}' (exceto README.md)."
        )

    current_signature = _build_source_signature(folder)
    index_meta = store.get_index_metadata()
    indexed_signature = str(index_meta.get(META_SOURCE_SIGNATURE) or "")

    if not force and store.is_indexed_for(provider, model) and indexed_signature == current_signature:
        total = store.count()
        logger.info(
            f"RAG ingest skipped: collection '{coll_name}' already has {total} chunk(s) "
            f"(fingerprint={fingerprint})"
        )
        return IngestResult(
            doc_count=doc_count,
            chunk_count=0,
            total_chunks=total,
            fingerprint=fingerprint,
            collection_name=coll_name,
            skipped=True,
        )

    embed_fn = build_embed_fn_for_config(emb_cfg)
    chunk_count = store.ingest_markdown_files(folder, embed_fn, batch_size=batch_size)

    store.update_index_metadata(
        **{
            META_EMBEDDING_PROVIDER: provider,
            META_EMBEDDING_MODEL: model,
            META_INGESTED_AT: datetime.now(timezone.utc).isoformat(),
            META_SOURCE_SIGNATURE: current_signature,
        }
    )

    total = store.count()
    logger.info(
        f"RAG ingest complete: collection='{coll_name}', {doc_count} doc(s), {chunk_count} chunk(s), "
        f"total={total}, fingerprint={fingerprint}"
    )
    return IngestResult(
        doc_count=doc_count,
        chunk_count=chunk_count,
        total_chunks=total,
        fingerprint=fingerprint,
        collection_name=coll_name,
        skipped=False,
    )


__all__ = [
    "IngestResult",
    "build_embed_fn_for_config",
    "chroma_connection_kwargs",
    "collection_name_for_embedding",
    "default_rag_source_dir",
    "embedding_config_from_cli",
    "list_rag_collections",
    "rag_index_fingerprint",
    "rag_store_for_embedding",
    "run_rag_ingest",
]
