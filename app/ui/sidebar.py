"""Sidebar: LLM provider selection, API keys, YOLO threshold, ntfy config.

Per PROMPT_MASTER_ARCHGUARD.md Tarefa 8.2. API keys are read into
`st.session_state` only (via the widgets' own state) and are never written to
disk, logs, or `build_state.json` -- they live purely in the browser session's
server-side memory for the lifetime of that Streamlit session.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

import streamlit as st

from ..llm.factory import SUPPORTED_PROVIDERS

_PROVIDER_LABELS = {
    "openai": "ChatGPT (OpenAI)",
    "anthropic": "Claude (Anthropic)",
    "ollama": "Ollama (local)",
    "huggingface": "HuggingFace",
}
_LABEL_TO_PROVIDER = {v: k for k, v in _PROVIDER_LABELS.items()}

# Claude models the user may choose between in the sidebar. Kept separate from
# AnthropicProvider.DEFAULT_CHAT_MODEL so the UI's supported list can evolve
# without touching the provider implementation.
ANTHROPIC_MODEL_CHOICES = (
    "claude-haiku-4-5-20251001",
    "claude-sonnet-5",
    "claude-opus-4-8",
)
_DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-5"


@dataclass
class SidebarConfig:
    """Snapshot of everything configured in the sidebar for the current run."""

    provider_name: str
    api_key: Optional[str]
    ollama_base_url: str
    anthropic_model: str

    yolo_confidence_threshold: float

    rag_enabled: bool
    chroma_host: str
    chroma_port: int
    chroma_token: Optional[str]

    ntfy_enabled: bool
    ntfy_base_url: str
    ntfy_topic: str
    ntfy_mode: str  # "always" | "all" | "critical_high_only"

    @property
    def requires_api_key(self) -> bool:
        return self.provider_name != "ollama"

    @property
    def is_ready(self) -> bool:
        """Whether enough sidebar config is present to attempt a run."""
        if self.requires_api_key and not self.api_key:
            return False
        return True


def render_sidebar() -> SidebarConfig:
    """Render every sidebar widget and return the resulting configuration.

    Safe to call on every Streamlit rerun (idempotent) -- widget values are
    preserved across reruns by Streamlit's own session_state binding via the
    `key=` arguments below.
    """
    st.sidebar.title("⚙️ Configuração")

    # --- LLM Provider -------------------------------------------------
    st.sidebar.subheader("🤖 Provedor de IA")
    labels = [_PROVIDER_LABELS[name] for name in SUPPORTED_PROVIDERS]
    selected_label = st.sidebar.selectbox("Provedor LLM", labels, key="sidebar_provider_label")
    provider_name = _LABEL_TO_PROVIDER[selected_label]

    api_key: Optional[str] = None
    ollama_base_url = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
    anthropic_model = _DEFAULT_ANTHROPIC_MODEL

    if provider_name == "ollama":
        ollama_base_url = st.sidebar.text_input(
            "Ollama Base URL",
            value=ollama_base_url,
            key="sidebar_ollama_base_url",
            help="Endpoint local do Ollama. Vision só funciona se o modelo local suportar (ex.: llava).",
        )
    else:
        env_var_name = f"{provider_name.upper()}_API_KEY"
        api_key = st.sidebar.text_input(
            f"{_PROVIDER_LABELS[provider_name]} API Key",
            value="",
            type="password",
            key=f"sidebar_api_key_{provider_name}",
            help=(
                "Armazenada apenas nesta sessão do navegador (st.session_state) -- "
                "nunca é gravada em disco, log ou repositório."
            ),
        )
        if not api_key:
            st.sidebar.caption(
                f"⚠️ Nenhuma chave informada. Defina `{env_var_name}` no `.env` para uso local, "
                "ou informe a chave acima."
            )

        if provider_name == "anthropic":
            anthropic_model = st.sidebar.selectbox(
                "Modelo Claude",
                options=list(ANTHROPIC_MODEL_CHOICES),
                index=ANTHROPIC_MODEL_CHOICES.index(_DEFAULT_ANTHROPIC_MODEL),
                key="sidebar_anthropic_model",
                help="Modelo Claude usado para chat/visão nesta análise.",
            )

    # --- YOLO -----------------------------------------------------------
    st.sidebar.subheader("👁️ Detecção Visual (YOLO)")
    default_threshold = float(os.environ.get("YOLO_CONFIDENCE_THRESHOLD", "0.40"))
    yolo_confidence_threshold = st.sidebar.slider(
        "Limiar de confiança YOLO",
        min_value=0.05,
        max_value=0.95,
        value=default_threshold,
        step=0.05,
        key="sidebar_yolo_threshold",
        help="Abaixo deste limiar (ou se nada for detectado), o pipeline recorre à visão do LLM.",
    )

    # --- RAG / Knowledge base --------------------------------------------
    st.sidebar.subheader("📚 Base de Conhecimento (RAG)")
    rag_enabled = st.sidebar.toggle(
        "Habilitar contexto RAG (ChromaDB)",
        value=True,
        key="sidebar_rag_enabled",
        help="Se desabilitado ou o ChromaDB estiver indisponível, a análise segue sem contexto STRIDE adicional.",
    )
    chroma_host = os.environ.get("CHROMA_HOST", "localhost")
    chroma_port = int(os.environ.get("CHROMA_PORT", "8000"))
    chroma_token = os.environ.get("CHROMA_TOKEN") or None
    if rag_enabled:
        chroma_host = st.sidebar.text_input("ChromaDB Host", value=chroma_host, key="sidebar_chroma_host")
        chroma_port = st.sidebar.number_input(
            "ChromaDB Port", value=chroma_port, min_value=1, max_value=65535, key="sidebar_chroma_port"
        )

    # --- Notifications ----------------------------------------------------
    st.sidebar.subheader("🔔 Notificações (ntfy.sh)")
    ntfy_enabled = st.sidebar.toggle("Habilitar notificações", value=False, key="sidebar_ntfy_enabled")
    ntfy_base_url = os.environ.get("NTFY_BASE_URL", "https://ntfy.sh")
    ntfy_topic = os.environ.get("NTFY_DEFAULT_TOPIC", "")
    ntfy_mode = "always"
    if ntfy_enabled:
        ntfy_base_url = st.sidebar.text_input("ntfy Base URL", value=ntfy_base_url, key="sidebar_ntfy_base_url")
        ntfy_topic = st.sidebar.text_input(
            "Tópico ntfy",
            value=ntfy_topic,
            key="sidebar_ntfy_topic",
            help="Se vazio, notificações são puladas silenciosamente.",
        )
        mode_label = st.sidebar.radio(
            "Quando notificar",
            options=["Sempre (resumo + alertas Critical/High)", "Notificar tudo (resumo + todas as ameaças)", "Apenas Critical/High"],
            key="sidebar_ntfy_mode_label",
        )
        if mode_label.startswith("Sempre"):
            ntfy_mode = "always"
        elif mode_label.startswith("Notificar tudo"):
            ntfy_mode = "all"
        else:
            ntfy_mode = "critical_high_only"

    return SidebarConfig(
        provider_name=provider_name,
        api_key=api_key,
        ollama_base_url=ollama_base_url,
        anthropic_model=anthropic_model,
        yolo_confidence_threshold=yolo_confidence_threshold,
        rag_enabled=rag_enabled,
        chroma_host=chroma_host,
        chroma_port=chroma_port,
        chroma_token=chroma_token,
        ntfy_enabled=ntfy_enabled,
        ntfy_base_url=ntfy_base_url,
        ntfy_topic=ntfy_topic,
        ntfy_mode=ntfy_mode,
    )


__all__ = ["SidebarConfig", "render_sidebar", "ANTHROPIC_MODEL_CHOICES"]
