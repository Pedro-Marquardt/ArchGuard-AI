"""Sidebar: LLM provider, YOLO, ntfy; embedding configured on Base RAG page."""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Literal, Optional

import streamlit as st

from ..llm.factory import SUPPORTED_PROVIDERS
from ..llm.model_catalog import EMBEDDING_PROVIDER_LABELS, LLM_PROVIDER_LABELS
from .api_status import render_api_status_sidebar
from .dialog_utils import dismiss_llm_dialog
from .embedding_dialog import EmbeddingMode, read_embedding_config
from .llm_provider_dialog import (
    ensure_llm_model_default,
    open_llm_dialog,
    read_llm_config,
)
from .provider_config_common import (
    LOCAL_PROVIDERS,
    SecretSource,
    render_credential_status,
    resolve_cloud_credential,
    sync_embedding_provider_label_from_vault,
    sync_llm_provider_label_from_vault,
)
from .rag_status import get_rag_status_summary, is_rag_ready_for_analysis

_LLM_LABEL_TO_PROVIDER = {v: k for k, v in LLM_PROVIDER_LABELS.items()}
_EMB_LABEL_TO_PROVIDER = {v: k for k, v in EMBEDDING_PROVIDER_LABELS.items()}

_PROVIDER_ENV_KEYS = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "bedrock": "AWS_BEARER_TOKEN_BEDROCK",
    "ollama": "OLLAMA_BASE_URL",
    "lmstudio": "LMSTUDIO_BASE_URL",
}


@dataclass
class SidebarConfig:
    """Snapshot of sidebar + dialog configuration for the current run."""

    provider_name: str
    api_key: Optional[str]
    base_url: str
    secret_source: SecretSource
    secret_ref: Optional[str]
    aws_region: str
    llm_chat_model: str
    llm_vision_model: str

    embedding_mode: EmbeddingMode
    embedding_provider_name: str
    embedding_model: str
    embedding_base_url: str
    embedding_secret_source: SecretSource
    embedding_secret_ref: Optional[str]
    embedding_api_key: Optional[str]

    yolo_confidence_threshold: float

    ntfy_enabled: bool
    ntfy_base_url: str
    ntfy_topic: str
    ntfy_mode: str

    @property
    def env_var_for_provider(self) -> Optional[str]:
        return _PROVIDER_ENV_KEYS.get(self.provider_name)

    @property
    def embedding_env_var(self) -> Optional[str]:
        if self.embedding_provider_name == "local":
            return None
        return _PROVIDER_ENV_KEYS.get(self.embedding_provider_name)

    @property
    def is_ready(self) -> bool:
        """LLM provider configured (embedding/RAG gate is separate)."""
        if self.provider_name in LOCAL_PROVIDERS:
            return bool(self.base_url.strip())
        resolved = resolve_cloud_credential(
            self.provider_name,
            manual_key=self.api_key,
            kind="llm",
        )
        return resolved.configured

    def rag_ready(self) -> tuple[bool, str]:
        return is_rag_ready_for_analysis(self)


def _current_embedding_provider() -> str:
    label = st.session_state.get(
        "rag_embedding_provider_label",
        EMBEDDING_PROVIDER_LABELS["local"],
    )
    return _EMB_LABEL_TO_PROVIDER.get(label, "local")


def _render_conn_status_sidebar(kind: str, provider: str) -> None:
    status = st.session_state.get(f"conn_status_{kind}_{provider}")
    if not isinstance(status, dict):
        return
    source = st.session_state.get(f"credential_source_{kind}_{provider}", "")
    source_suffix = f" ({source})" if source else ""
    if status.get("ok"):
        st.sidebar.caption(f"Teste de conexão: OK{source_suffix}")
    else:
        st.sidebar.caption("Teste de conexão: falhou — abra Configurar e teste de novo")


def _on_llm_provider_changed() -> None:
    dismiss_llm_dialog()


def render_sidebar() -> SidebarConfig:
    """Render sidebar widgets and return configuration from dialog session state."""
    sync_llm_provider_label_from_vault()
    sync_embedding_provider_label_from_vault()

    st.sidebar.title("⚙️ Configuração")
    st.sidebar.caption(f"Ambiente: **{os.getenv('APP_ENV', 'local')}**")

    st.sidebar.subheader("🤖 Provedor LLM (STRIDE / visão)")
    llm_labels = [LLM_PROVIDER_LABELS[name] for name in SUPPORTED_PROVIDERS]
    llm_label = st.sidebar.selectbox(
        "Provedor LLM",
        llm_labels,
        key="sidebar_llm_provider_label",
        on_change=_on_llm_provider_changed,
    )
    llm_provider = _LLM_LABEL_TO_PROVIDER[llm_label]
    ensure_llm_model_default(llm_provider)

    if st.sidebar.button("Configurar LLM", key="open_llm_dialog"):
        open_llm_dialog(llm_provider)

    llm_cfg = read_llm_config(llm_provider)
    st.sidebar.caption(f"Modelo: `{llm_cfg['llm_chat_model']}`")
    render_credential_status(kind="llm", provider=llm_provider, sidebar=True)
    _render_conn_status_sidebar("llm", llm_provider)

    emb_provider = _current_embedding_provider()
    emb_cfg = read_embedding_config(emb_provider)

    rag_status = get_rag_status_summary(emb_provider, emb_cfg["embedding_model"])
    if rag_status["matches_config"] and rag_status["chunk_count"] > 0:
        st.sidebar.caption(f"RAG pronto — {rag_status['chunk_count']} chunk(s)")
    else:
        st.sidebar.caption("RAG: configure em **Base RAG**")

    st.sidebar.subheader("👁️ Detecção Visual (YOLO)")
    default_threshold = float(os.environ.get("YOLO_CONFIDENCE_THRESHOLD", "0.40"))
    yolo_confidence_threshold = st.sidebar.slider(
        "Limiar de confiança YOLO",
        min_value=0.05,
        max_value=0.95,
        value=default_threshold,
        step=0.05,
        key="sidebar_yolo_threshold",
    )

    st.sidebar.subheader("🔔 Notificações (ntfy.sh)")
    ntfy_enabled = st.sidebar.toggle("Habilitar notificações", value=False, key="sidebar_ntfy_enabled")
    ntfy_base_url = os.environ.get("NTFY_BASE_URL", "https://ntfy.sh")
    ntfy_topic = os.environ.get("NTFY_DEFAULT_TOPIC", "")
    ntfy_mode = "always"
    if ntfy_enabled:
        ntfy_base_url = st.sidebar.text_input("ntfy Base URL", value=ntfy_base_url, key="sidebar_ntfy_base_url")
        ntfy_topic = st.sidebar.text_input("Tópico ntfy", value=ntfy_topic, key="sidebar_ntfy_topic")
        mode_label = st.sidebar.radio(
            "Quando notificar",
            options=[
                "Sempre (resumo + alertas Critical/High)",
                "Notificar tudo (resumo + todas as ameaças)",
                "Apenas Critical/High",
            ],
            key="sidebar_ntfy_mode_label",
        )
        if mode_label.startswith("Sempre"):
            ntfy_mode = "always"
        elif mode_label.startswith("Notificar tudo"):
            ntfy_mode = "all"
        else:
            ntfy_mode = "critical_high_only"

    config = SidebarConfig(
        provider_name=llm_provider,
        api_key=llm_cfg["api_key"],
        base_url=llm_cfg["base_url"],
        secret_source=llm_cfg["secret_source"],
        secret_ref=llm_cfg["secret_ref"],
        aws_region=llm_cfg["aws_region"],
        llm_chat_model=llm_cfg["llm_chat_model"],
        llm_vision_model=llm_cfg["llm_vision_model"],
        embedding_mode=emb_cfg["embedding_mode"],
        embedding_provider_name=emb_cfg["embedding_provider_name"],
        embedding_model=emb_cfg["embedding_model"],
        embedding_base_url=emb_cfg["embedding_base_url"],
        embedding_secret_source=emb_cfg["embedding_secret_source"],
        embedding_secret_ref=emb_cfg["embedding_secret_ref"],
        embedding_api_key=emb_cfg["embedding_api_key"],
        yolo_confidence_threshold=yolo_confidence_threshold,
        ntfy_enabled=ntfy_enabled,
        ntfy_base_url=ntfy_base_url,
        ntfy_topic=ntfy_topic,
        ntfy_mode=ntfy_mode,
    )

    render_api_status_sidebar()
    
    st.sidebar.caption("ArchGuard-AI v2.1.0 — FIAP Software Security Hackathon 2026")

    return config


__all__ = ["SidebarConfig", "render_sidebar"]
