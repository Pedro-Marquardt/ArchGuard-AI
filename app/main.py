"""ArchGuard-AI Streamlit entrypoint.

Per PROMPT_MASTER_ARCHGUARD.md Tarefa 8.6 -- simple page routing via
`st.sidebar.radio` (works across Streamlit versions, unlike `st.navigation`
which requires >=1.36 with a specific multi-file layout).

NOTE on imports: this file is executed directly by `streamlit run app/main.py`
(not imported as a package module), so it must use ABSOLUTE imports rooted at
the repo directory (`from app.ui...`), which requires launching Streamlit
from the repository root so that directory is on `sys.path`. Every other
module *inside* `app/` uses relative imports and is unaffected, since once
`app.ui.sidebar` etc. are imported as proper package submodules, their own
internal relative imports resolve normally.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# Ensure the repository root (parent of this file's `app/` package) is on
# sys.path, regardless of the current working directory Streamlit was
# launched from -- makes `streamlit run app/main.py` robust from any CWD.
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import streamlit as st
from dotenv import load_dotenv

load_dotenv(_REPO_ROOT / ".env")

from app.ui import page_analyze, page_dashboard, page_reports  # noqa: E402
from app.ui.sidebar import render_sidebar  # noqa: E402
from app.ui.theme import PAGE_ICON, PAGE_TITLE, apply_theme, render_header  # noqa: E402

st.set_page_config(page_title=PAGE_TITLE, page_icon=PAGE_ICON, layout="wide")

apply_theme()
render_header()

config = render_sidebar()

st.sidebar.divider()
page_label = st.sidebar.radio(
    "📑 Navegação",
    options=["🔍 Analisar", "📈 Dashboard", "📄 Relatórios"],
    key="main_page_selector",
)

if page_label == "🔍 Analisar":
    page_analyze.render(config)
elif page_label == "📈 Dashboard":
    page_dashboard.render()
elif page_label == "📄 Relatórios":
    page_reports.render()

st.sidebar.divider()
st.sidebar.caption("ArchGuard-AI v2.0.0 — FIAP Software Security Hackathon 2026")
