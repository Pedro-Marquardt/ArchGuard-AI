"""Lightweight connectivity checks for LLM and embedding providers."""
from __future__ import annotations

import os
from typing import Optional

from ..core.rag_store import local_embedding_function
from ..llm.base import LLMProvider, LLMProviderError
from ..llm.factory import get_provider
from .provider_config_common import (
    LOCAL_PROVIDERS,
    resolve_cloud_credential,
    resolve_cloud_credential_for_test_priority,
)

_ENV_KEYS = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "bedrock": "AWS_BEARER_TOKEN_BEDROCK",
}

_PING_SYSTEM = "Connection test. Reply with one word only."
_PING_PROMPT = "Say OK"


def build_llm_provider(provider: str, cfg: dict, *, for_test: bool = False) -> LLMProvider:
    """Construct an LLMProvider from dialog config (same shape as read_llm_config)."""
    if provider in LOCAL_PROVIDERS:
        base_url = (cfg.get("base_url") or "").strip()
        if not base_url:
            raise ValueError("Informe o host (base URL).")
        credential = cfg.get("api_key")
        kwargs: dict = {
            "base_url": base_url,
            "chat_model": cfg["llm_chat_model"],
            "vision_model": cfg["llm_vision_model"],
        }
        return get_provider(provider, api_key=credential, **kwargs)

    manual = cfg.get("manual_token_for_test") or cfg.get("api_key")
    if for_test:
        resolved = resolve_cloud_credential_for_test_priority(provider, manual_key=manual, kind="llm")
    else:
        resolved = resolve_cloud_credential(provider, manual_key=manual, kind="llm")
    credential = resolved.value

    if not credential:
        raise ValueError("Informe credencial (Vault, sessão ou variável no .env).")

    model = cfg["llm_chat_model"]
    kwargs = {}
    if provider == "anthropic":
        kwargs["model"] = model
    elif provider == "bedrock":
        kwargs["region"] = cfg.get("aws_region", os.environ.get("BEDROCK_REGION", "us-east-1"))
        kwargs["chat_model"] = model
        kwargs["vision_model"] = cfg["llm_vision_model"]
    else:
        kwargs["chat_model"] = model
        kwargs["vision_model"] = cfg["llm_vision_model"]

    return get_provider(provider, api_key=credential, **kwargs)


def build_embedding_provider(provider: str, cfg: dict, *, for_test: bool = False) -> LLMProvider:
    """Construct provider for embedding API test (not used for local ST)."""
    if provider in LOCAL_PROVIDERS:
        base_url = (cfg.get("embedding_base_url") or "").strip()
        if not base_url:
            raise ValueError("Informe o host (base URL).")
        return get_provider(
            provider,
            api_key=cfg.get("embedding_api_key"),
            base_url=base_url,
            embedding_model=cfg["embedding_model"],
        )

    if provider != "openai":
        raise ValueError(f"Provider de embedding não suportado: {provider}")

    if for_test:
        manual = cfg.get("manual_token_for_test") or cfg.get("embedding_api_key")
        resolved = resolve_cloud_credential_for_test_priority("openai", manual_key=manual, kind="embedding")
        credential = resolved.value
    else:
        resolved = resolve_cloud_credential(
            "openai",
            manual_key=cfg.get("embedding_api_key"),
            kind="embedding",
        )
        credential = resolved.value

    if not credential:
        raise ValueError("Informe credencial OpenAI (Vault, sessão ou .env).")

    return get_provider(
        "openai",
        api_key=credential,
        embedding_model=cfg["embedding_model"],
    )


def test_llm_connection(provider: str, cfg: dict) -> tuple[bool, str]:
    """Ping the LLM with a minimal chat call. Returns (success, message)."""
    try:
        llm = build_llm_provider(provider, cfg, for_test=True)
    except ValueError as exc:
        return False, str(exc)
    except Exception as exc:  # noqa: BLE001
        return False, f"Falha ao inicializar provider: {exc}"

    try:
        reply = llm.chat(_PING_SYSTEM, _PING_PROMPT, max_tokens=16, temperature=0)
        snippet = (reply or "").strip()[:100]
        return True, f"Conexão OK — resposta: {snippet!r}"
    except LLMProviderError as exc:
        return False, f"Erro do provider: {exc}"
    except Exception as exc:  # noqa: BLE001
        return False, f"Falha na chamada: {exc}"


def test_embedding_connection(provider: str, cfg: dict) -> tuple[bool, str]:
    """Verify embedding path works. Returns (success, message)."""
    if provider == "local":
        try:
            embed_fn = local_embedding_function(cfg["embedding_model"])
            vectors = embed_fn(["connection test"])
            if not vectors or not vectors[0]:
                return False, "Embedding retornou vetor vazio."
            return True, f"Embedding local OK — dimensão {len(vectors[0])}"
        except Exception as exc:  # noqa: BLE001
            return False, f"Falha no modelo local: {exc}"

    try:
        emb_provider = build_embedding_provider(provider, cfg, for_test=True)
    except ValueError as exc:
        return False, str(exc)
    except Exception as exc:  # noqa: BLE001
        return False, f"Falha ao inicializar provider: {exc}"

    try:
        vectors = emb_provider.embeddings(["connection test"])
        if not vectors or not vectors[0]:
            return False, "API retornou vetor vazio."
        return True, f"Embedding OK — dimensão {len(vectors[0])}"
    except LLMProviderError as exc:
        return False, f"Erro do provider: {exc}"
    except Exception as exc:  # noqa: BLE001
        return False, f"Falha na chamada: {exc}"


__all__ = [
    "build_embedding_provider",
    "build_llm_provider",
    "test_embedding_connection",
    "test_llm_connection",
]
