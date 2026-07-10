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
    """No-op — embedding modal só abre via open_embedding_dialog() na Base RAG."""
    return


def show_active_llm_dialog() -> None:
    """No-op — LLM modal só abre via open_llm_dialog() no sidebar."""
    return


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
