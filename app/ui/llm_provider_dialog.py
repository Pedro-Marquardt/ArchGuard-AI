"""Per-provider Streamlit dialogs for LLM (STRIDE / vision) configuration."""
from __future__ import annotations

import os
from typing import Mapping, Optional

import streamlit as st

from ..llm.model_catalog import (
    LLM_PROVIDER_LABELS,
    get_default_model,
    get_model_choices,
)
from .dialog_utils import (
    dismiss_embedding_dialog,
    dismiss_llm_dialog,
    provider_dialog,
)
from .provider_config_common import (
    LOCAL_PROVIDERS,
    render_connection_test,
    render_session_token_field,
    render_vault_block,
    resolve_cloud_credential,
)


def _dismiss_llm_dialog() -> None:
    dismiss_llm_dialog()


def ensure_llm_model_default(provider: str) -> None:
    key = f"llm_{provider}_model"
    if key not in st.session_state:
        st.session_state[key] = get_default_model(provider, "chat")


def _select_model(provider: str, key: str) -> str:
    choices = list(get_model_choices(provider, "chat"))
    default = get_default_model(provider, "chat")
    if not choices:
        return default
    if key not in st.session_state or st.session_state[key] not in choices:
        st.session_state[key] = default if default in choices else choices[0]
    index = choices.index(st.session_state[key])
    return st.selectbox("Modelo", options=choices, index=index, key=key)


def _select_vision_model(provider: str, key: str) -> str:
    choices = list(get_model_choices(provider, "vision"))
    default = get_default_model(provider, "vision")
    if not choices:
        return default
    if key not in st.session_state or st.session_state[key] not in choices:
        st.session_state[key] = default if default in choices else choices[0]
    index = choices.index(st.session_state[key])
    return st.selectbox("Modelo de visão (imagens)", options=choices, index=index, key=key)


def _default_host(provider: str) -> str:
    if provider == "ollama":
        return os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
    return os.environ.get("LMSTUDIO_BASE_URL", "http://localhost:1234")


def _render_cloud_llm_body(provider: str) -> None:
    render_vault_block(provider, key_prefix="llm", kind="llm")
    render_session_token_field(provider, key=f"llm_{provider}_token")
    _select_model(provider, f"llm_{provider}_model")
    if provider == "bedrock":
        default_region = os.environ.get("BEDROCK_REGION", "us-east-1")
        st.text_input(
            "Região AWS",
            value=st.session_state.get("llm_bedrock_region", default_region),
            key="llm_bedrock_region",
        )


def _render_local_llm_body(provider: str) -> None:
    host_key = f"llm_{provider}_host"
    if host_key not in st.session_state:
        st.session_state[host_key] = _default_host(provider)
    st.text_input("Host (base URL)", key=host_key)
    st.text_input("API key (opcional)", type="password", key=f"llm_{provider}_api_key")
    _select_model(provider, f"llm_{provider}_model")
    _select_vision_model(provider, f"llm_{provider}_vision_model")


def _render_llm_connection_test(provider: str) -> None:
    render_connection_test(kind="llm", provider=provider, read_config=read_llm_config)


@provider_dialog("Configurar OpenAI", on_dismiss=_dismiss_llm_dialog)
def _openai_dialog() -> None:
    _render_cloud_llm_body("openai")
    _render_llm_connection_test("openai")


@provider_dialog("Configurar Claude (Anthropic)", on_dismiss=_dismiss_llm_dialog)
def _anthropic_dialog() -> None:
    _render_cloud_llm_body("anthropic")
    _render_llm_connection_test("anthropic")


@provider_dialog("Configurar AWS Bedrock", on_dismiss=_dismiss_llm_dialog)
def _bedrock_dialog() -> None:
    _render_cloud_llm_body("bedrock")
    _render_llm_connection_test("bedrock")


@provider_dialog("Configurar Ollama", on_dismiss=_dismiss_llm_dialog)
def _ollama_dialog() -> None:
    _render_local_llm_body("ollama")
    _render_llm_connection_test("ollama")


@provider_dialog("Configurar LM Studio", on_dismiss=_dismiss_llm_dialog)
def _lmstudio_dialog() -> None:
    _render_local_llm_body("lmstudio")
    _render_llm_connection_test("lmstudio")


_LLM_DIALOGS = {
    "openai": _openai_dialog,
    "anthropic": _anthropic_dialog,
    "bedrock": _bedrock_dialog,
    "ollama": _ollama_dialog,
    "lmstudio": _lmstudio_dialog,
}


def open_llm_dialog(provider: str) -> None:
    """Open LLM modal immediately (only on explicit button click)."""
    ensure_llm_model_default(provider)
    dismiss_embedding_dialog()
    if provider in _LLM_DIALOGS:
        _LLM_DIALOGS[provider]()


def request_llm_dialog(provider: str) -> None:
    """Deprecated: use open_llm_dialog() for direct open without sticky rerun."""
    open_llm_dialog(provider)


def show_active_llm_dialog() -> None:
    """No-op — LLM dialog opens only via open_llm_dialog()."""
    return


def open_llm_provider_dialog(provider: str) -> None:
    """Deprecated alias — use open_llm_dialog()."""
    open_llm_dialog(provider)


def read_llm_config(provider: str, state: Mapping[str, object] | None = None) -> dict:
    """Build LLM fields from session_state."""
    s = state if state is not None else st.session_state
    model = s.get(f"llm_{provider}_model", get_default_model(provider, "chat"))
    model_str = str(model)

    base_url = ""
    api_key: Optional[str] = None
    aws_region = str(s.get("llm_bedrock_region", os.environ.get("BEDROCK_REGION", "us-east-1")))

    if provider in LOCAL_PROVIDERS:
        base_url = str(s.get(f"llm_{provider}_host", _default_host(provider)))
        raw_key = s.get(f"llm_{provider}_api_key")
        api_key = str(raw_key) if raw_key else None
        secret_source, secret_ref = "manual", None
    else:
        raw_token = s.get(f"llm_{provider}_token")
        manual = str(raw_token) if raw_token else None
        resolved = resolve_cloud_credential(provider, manual_key=manual, kind="llm")
        api_key = manual
        if resolved.source == "vault":
            secret_source, secret_ref = "vault", resolved.vault_path
        else:
            secret_source, secret_ref = "manual", None

    if provider in LOCAL_PROVIDERS:
        raw_vision = s.get(f"llm_{provider}_vision_model", get_default_model(provider, "vision"))
        vision_model_str = str(raw_vision)
    else:
        vision_model_str = model_str

    return {
        "api_key": api_key,
        "base_url": base_url,
        "secret_source": secret_source,
        "secret_ref": secret_ref,
        "aws_region": aws_region,
        "llm_chat_model": model_str,
        "llm_vision_model": vision_model_str,
    }


__all__ = [
    "LLM_PROVIDER_LABELS",
    "ensure_llm_model_default",
    "open_llm_dialog",
    "open_llm_provider_dialog",
    "read_llm_config",
    "request_llm_dialog",
    "show_active_llm_dialog",
]
