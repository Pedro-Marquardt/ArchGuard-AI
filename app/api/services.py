"""Service functions used by API route handlers."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from loguru import logger

from ..core.rag_ingest import rag_store_for_embedding
from ..core.rag_store import (
    EmbedFn,
    RagStore,
    RagStoreError,
    embed_fn_from_provider,
    local_embedding_function,
)
from ..core.vision_detector import YoloDetector
from ..llm.base import LLMProvider
from ..llm.factory import get_provider
from .settings import ApiSettings


def load_yolo_detector(model_path: Path) -> Optional[YoloDetector]:
    """Load YOLO detector if the model exists; return None on failure."""
    if not model_path.exists():
        logger.warning(f"YOLO model not found at {model_path}; detection will use LLM fallback.")
        return None

    try:
        detector = YoloDetector(str(model_path))
        logger.info(f"YOLO model loaded from {model_path}")
        return detector
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"YOLO model could not be loaded: {exc}")
        return None


def build_llm_provider(
    *,
    provider_name: str,
    api_key: Optional[str],
    base_url: str,
    chat_model: str,
    vision_model: str,
    local_providers: frozenset[str],
) -> LLMProvider:
    """Construct an LLMProvider from resolved request/environment values."""
    kwargs: dict = {"chat_model": chat_model, "vision_model": vision_model}
    if provider_name in local_providers:
        kwargs["base_url"] = base_url
    return get_provider(provider_name, api_key=api_key, **kwargs)


def build_rag(
    *,
    embedding_provider: str,
    embedding_model: str,
    settings: ApiSettings,
) -> tuple[Optional[RagStore], Optional[EmbedFn]]:
    """Open RAG store + embedding function; degrade gracefully on store errors."""
    try:
        rag = rag_store_for_embedding(embedding_provider, embedding_model, create_if_missing=False)
        if embedding_provider == "local":
            embed_fn = local_embedding_function(embedding_model)
            return rag, embed_fn

        emb_kwargs: dict = {"embedding_model": embedding_model}
        if embedding_provider in settings.local_providers:
            emb_kwargs["base_url"] = (
                settings.default_embedding_base_url or settings.default_base_url
            )

        emb_provider = get_provider(
            embedding_provider,
            api_key=settings.default_embedding_api_key,
            **emb_kwargs,
        )
        embed_fn = embed_fn_from_provider(emb_provider, local_model_name=embedding_model)
        return rag, embed_fn
    except RagStoreError as exc:
        logger.warning(f"RAG unavailable, proceeding without context: {exc}")
        return None, None
