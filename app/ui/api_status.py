"""Sidebar component: REST API availability/status."""
from __future__ import annotations

import os

import streamlit as st


@st.cache_data(ttl=10, show_spinner=False)
def _check_api_health(port: int) -> bool:
    try:
        import requests as _req

        response = _req.get(f"http://localhost:{port}/health", timeout=1)
        return response.status_code == 200
    except Exception:  # noqa: BLE001
        return False


def render_api_status_sidebar() -> None:
    """Render REST API status and Swagger shortcut in the sidebar."""
    api_port = int(os.getenv("API_PORT", "8502"))
    api_host_display = os.getenv("API_HOST_DISPLAY", "localhost")
    api_docs_url = f"http://{api_host_display}:{api_port}/docs"

    api_online = _check_api_health(api_port)
    if api_online:
        st.sidebar.success(f"🟢 REST API online — [{api_docs_url}]({api_docs_url}) (Swagger)", icon=None)
    else:
        st.sidebar.warning(f"🔴 REST API offline — {api_docs_url}", icon=None)


__all__ = ["render_api_status_sidebar"]
