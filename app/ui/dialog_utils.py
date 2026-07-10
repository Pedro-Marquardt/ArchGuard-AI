"""Streamlit dialog helper — supports on_dismiss when available (Streamlit >= 1.37)."""
from __future__ import annotations

import inspect
from typing import Callable

import streamlit as st

ACTIVE_LLM_DIALOG_KEY = "active_llm_dialog"
ACTIVE_EMBEDDING_DIALOG_KEY = "active_embedding_dialog"
EMBEDDING_DIALOG_STICKY_KEY = "embedding_dialog_sticky"


def dismiss_llm_dialog() -> None:
    st.session_state.pop(ACTIVE_LLM_DIALOG_KEY, None)


def dismiss_embedding_dialog() -> None:
    st.session_state.pop(ACTIVE_EMBEDDING_DIALOG_KEY, None)
    st.session_state.pop(EMBEDDING_DIALOG_STICKY_KEY, None)


def mark_embedding_dialog_sticky() -> None:
    """Keep embedding modal open across reruns triggered inside Base RAG (Vault save, etc.)."""
    st.session_state[EMBEDDING_DIALOG_STICKY_KEY] = True


def _current_llm_provider_from_session() -> str | None:
    from ..llm.model_catalog import LLM_PROVIDER_LABELS

    label = st.session_state.get("sidebar_llm_provider_label")
    if not label:
        return None
    mapping = {v: k for k, v in LLM_PROVIDER_LABELS.items()}
    return mapping.get(str(label))


def _current_embedding_provider_from_session() -> str | None:
    from ..llm.model_catalog import EMBEDDING_PROVIDER_LABELS

    label = st.session_state.get("rag_embedding_provider_label")
    if not label:
        return None
    mapping = {v: k for k, v in EMBEDDING_PROVIDER_LABELS.items()}
    return mapping.get(str(label), "local")

_DIALOG_SUPPORTS_ON_DISMISS = "on_dismiss" in inspect.signature(st.dialog).parameters


def provider_dialog(title: str, on_dismiss: Callable[[], None] | None = None):
    """Return st.dialog decorator with on_dismiss when supported."""
    kwargs: dict = {"width": "large"}
    if on_dismiss is not None and _DIALOG_SUPPORTS_ON_DISMISS:
        kwargs["on_dismiss"] = on_dismiss
    return st.dialog(title, **kwargs)


def show_active_embedding_dialog() -> None:
    """Re-open embedding dialog only while sticky (explicit Base RAG flow)."""
    from .embedding_dialog import _EMBEDDING_DIALOGS, ensure_embedding_model_default

    if not st.session_state.get(EMBEDDING_DIALOG_STICKY_KEY):
        return

    emb_provider = st.session_state.get(ACTIVE_EMBEDDING_DIALOG_KEY)
    current_emb = _current_embedding_provider_from_session()
    if emb_provider and current_emb and emb_provider != current_emb:
        dismiss_embedding_dialog()
        emb_provider = None

    if emb_provider and emb_provider in _EMBEDDING_DIALOGS:
        ensure_embedding_model_default(emb_provider)
        _EMBEDDING_DIALOGS[emb_provider]()


def show_active_llm_dialog() -> None:
    """Re-open LLM dialog when opened from the sidebar."""
    from .llm_provider_dialog import _LLM_DIALOGS, ensure_llm_model_default

    llm_provider = st.session_state.get(ACTIVE_LLM_DIALOG_KEY)
    current_llm = _current_llm_provider_from_session()
    if llm_provider and current_llm and llm_provider != current_llm:
        dismiss_llm_dialog()
        llm_provider = None

    if llm_provider and llm_provider in _LLM_DIALOGS:
        ensure_llm_model_default(llm_provider)
        _LLM_DIALOGS[llm_provider]()


def show_active_provider_dialog() -> None:
    """Backward-compatible entry: LLM + embedding (prefer scoped helpers)."""
    show_active_embedding_dialog()
    show_active_llm_dialog()


__all__ = [
    "ACTIVE_EMBEDDING_DIALOG_KEY",
    "ACTIVE_LLM_DIALOG_KEY",
    "EMBEDDING_DIALOG_STICKY_KEY",
    "dismiss_embedding_dialog",
    "dismiss_llm_dialog",
    "mark_embedding_dialog_sticky",
    "provider_dialog",
    "show_active_embedding_dialog",
    "show_active_llm_dialog",
    "show_active_provider_dialog",
]
