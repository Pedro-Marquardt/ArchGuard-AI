"""ArchGuard-AI Streamlit entrypoint.

Per PROMPT_MASTER_ARCHGUARD.md Tarefa 8.6 -- page routing via top-level tabs
in the main area; sidebar holds configuration only.
"""
from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import streamlit as st
from dotenv import load_dotenv

load_dotenv(_REPO_ROOT / ".env")

from app.config import configure_logging  # noqa: E402

configure_logging()

from loguru import logger  # noqa: E402

# Start the REST API server once per process (daemon thread).
from app.api._runner import ensure_started as _ensure_api_started  # noqa: E402

_ensure_api_started()

from app.audit import init_db  # noqa: E402
from app.config import audit_enabled  # noqa: E402

if audit_enabled():
    try:
        init_db()
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"Audit DB não inicializado no boot: {exc}")

from app.ui import (  # noqa: E402
    page_analyze,
    page_dashboard,
    page_executions,
    page_rag_setup,
)
from app.ui.sidebar import render_sidebar  # noqa: E402
from app.ui.theme import PAGE_ICON, PAGE_TITLE, apply_theme, render_header  # noqa: E402

st.set_page_config(page_title=PAGE_TITLE, page_icon=PAGE_ICON, layout="wide")

apply_theme()
render_header()

config = render_sidebar()

tab_rag, tab_analyze, tab_dashboard, tab_executions = st.tabs(
    ["📚 Base RAG", "🔍 Analisar", "📈 Dashboard", "Execuções"]
)

with tab_rag:
    page_rag_setup.render(config)

with tab_analyze:
    rag_ok, rag_msg = config.rag_ready()
    if not rag_ok:
        st.warning(rag_msg)
        st.info("Configure o embedding e ingira os artigos na aba **Base RAG**.")
    else:
        page_analyze.render(config)

with tab_dashboard:
    page_dashboard.render()

with tab_executions:
    page_executions.render()
