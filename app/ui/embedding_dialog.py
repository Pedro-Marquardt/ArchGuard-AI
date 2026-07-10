"""Per-provider Streamlit dialogs for RAG embedding configuration."""
from __future__ import annotations

import os
from typing import Literal, Mapping, Optional

import streamlit as st

from ..llm.model_catalog import (
    EMBEDDING_PROVIDER_LABELS,
    get_default_model,
    get_model_choices,
)
from .dialog_utils import (
    ACTIVE_EMBEDDING_DIALOG_KEY,
    ACTIVE_LLM_DIALOG_KEY,
    dismiss_embedding_dialog,
    mark_embedding_dialog_sticky,
    provider_dialog,
)
from .provider_config_common import (
    LOCAL_PROVIDERS,
    render_connection_test,
    render_session_token_field,
    render_vault_block,
    resolve_cloud_credential,
)

EmbeddingMode = Literal["local", "provider"]


def _dismiss_embedding_dialog() -> None:
    dismiss_embedding_dialog()


def _default_host(provider: str) -> str:
    if provider == "ollama":
        return os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
    return os.environ.get("LMSTUDIO_BASE_URL", "http://localhost:1234")


def ensure_embedding_model_default(provider: str) -> None:
    if provider == "local":
        key = "emb_local_model"
        if key not in st.session_state:
            st.session_state[key] = get_default_model("local", "embedding")
    else:
        key = f"emb_{provider}_model"
        if key not in st.session_state:
            st.session_state[key] = get_default_model(provider, "embedding")


def _select_embedding_model(provider: str, key: str) -> str:
    catalog_provider = "local" if provider == "local" else provider
    choices = list(get_model_choices(catalog_provider, "embedding"))
    default = get_default_model(catalog_provider, "embedding")
    if not choices:
        return default
    if key not in st.session_state or st.session_state[key] not in choices:
        st.session_state[key] = default if default in choices else choices[0]
    index = choices.index(st.session_state[key])
    return st.selectbox("Modelo de embedding", options=choices, index=index, key=key)


@provider_dialog("Configurar Embeddings — Local", on_dismiss=_dismiss_embedding_dialog)
def _local_embedding_dialog() -> None:
    st.caption("sentence-transformers — baixa o modelo na primeira execução.")
    _select_embedding_model("local", "emb_local_model")
    render_connection_test(kind="embedding", provider="local", read_config=read_embedding_config)


@provider_dialog("Configurar Embeddings — OpenAI", on_dismiss=_dismiss_embedding_dialog)
def _openai_embedding_dialog() -> None:
    render_vault_block("openai", key_prefix="emb", kind="embedding")
    render_session_token_field("openai", key="emb_openai_token")
    _select_embedding_model("openai", "emb_openai_model")
    render_connection_test(kind="embedding", provider="openai", read_config=read_embedding_config)


@provider_dialog("Configurar Embeddings — Ollama", on_dismiss=_dismiss_embedding_dialog)
def _ollama_embedding_dialog() -> None:
    host_key = "emb_ollama_host"
    if host_key not in st.session_state:
        st.session_state[host_key] = _default_host("ollama")
    st.text_input("Host (base URL)", key=host_key)
    _select_embedding_model("ollama", "emb_ollama_model")
    render_connection_test(kind="embedding", provider="ollama", read_config=read_embedding_config)


@provider_dialog("Configurar Embeddings — LM Studio", on_dismiss=_dismiss_embedding_dialog)
def _lmstudio_embedding_dialog() -> None:
    host_key = "emb_lmstudio_host"
    if host_key not in st.session_state:
        st.session_state[host_key] = _default_host("lmstudio")
    st.text_input("Host (base URL)", key=host_key)
    st.text_input("API key (opcional)", type="password", key="emb_lmstudio_api_key")
    _select_embedding_model("lmstudio", "emb_lmstudio_model")
    render_connection_test(kind="embedding", provider="lmstudio", read_config=read_embedding_config)


_EMBEDDING_DIALOGS = {
    "local": _local_embedding_dialog,
    "openai": _openai_embedding_dialog,
    "ollama": _ollama_embedding_dialog,
    "lmstudio": _lmstudio_embedding_dialog,
}


def request_embedding_dialog(provider: str) -> None:
    """Mark embedding dialog as open (survives Streamlit reruns on Base RAG)."""
    ensure_embedding_model_default(provider)
    st.session_state.pop(ACTIVE_LLM_DIALOG_KEY, None)
    st.session_state[ACTIVE_EMBEDDING_DIALOG_KEY] = provider
    mark_embedding_dialog_sticky()


def show_active_embedding_dialog() -> None:
    """Re-open embedding dialog if still active (prefer show_active_provider_dialog)."""
    provider = st.session_state.get(ACTIVE_EMBEDDING_DIALOG_KEY)
    if not provider or provider not in _EMBEDDING_DIALOGS:
        return
    ensure_embedding_model_default(provider)
    _EMBEDDING_DIALOGS[provider]()


def open_embedding_provider_dialog(provider: str) -> None:
    """Request embedding dialog (shown once per run via show_active_provider_dialog)."""
    request_embedding_dialog(provider)


def read_embedding_config(provider: str, state: Mapping[str, object] | None = None) -> dict:
    """Build embedding fields from session_state."""
    s = state if state is not None else st.session_state
    embedding_mode: EmbeddingMode = "local" if provider == "local" else "provider"

    if provider == "local":
        model = str(s.get("emb_local_model", get_default_model("local", "embedding")))
        return {
            "embedding_mode": embedding_mode,
            "embedding_provider_name": "local",
            "embedding_model": model,
            "embedding_api_key": None,
            "embedding_base_url": "",
            "embedding_secret_source": "manual",
            "embedding_secret_ref": None,
        }

    model = str(s.get(f"emb_{provider}_model", get_default_model(provider, "embedding")))
    base_url = ""
    api_key: Optional[str] = None
    secret_source = "manual"
    secret_ref = None

    if provider in LOCAL_PROVIDERS:
        base_url = str(s.get(f"emb_{provider}_host", _default_host(provider)))
        raw_key = s.get(f"emb_{provider}_api_key")
        api_key = str(raw_key) if raw_key else None
    elif provider == "openai":
        raw_token = s.get("emb_openai_token")
        manual = str(raw_token) if raw_token else None
        resolved = resolve_cloud_credential("openai", manual_key=manual, kind="embedding")
        api_key = manual
        if resolved.source == "vault":
            secret_source, secret_ref = "vault", resolved.vault_path
        else:
            secret_source, secret_ref = "manual", None

    return {
        "embedding_mode": embedding_mode,
        "embedding_provider_name": provider,
        "embedding_model": model,
        "embedding_api_key": api_key,
        "embedding_base_url": base_url,
        "embedding_secret_source": secret_source,
        "embedding_secret_ref": secret_ref,
    }


__all__ = [
    "EMBEDDING_PROVIDER_LABELS",
    "EmbeddingMode",
    "ensure_embedding_model_default",
    "open_embedding_provider_dialog",
    "read_embedding_config",
    "request_embedding_dialog",
    "show_active_embedding_dialog",
]
