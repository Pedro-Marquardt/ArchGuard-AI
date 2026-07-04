"""Dark "cybersecurity" visual theme for the ArchGuard-AI Streamlit app.

Complements `.streamlit/config.toml` (native widget dark theme) with extra
CSS for things Streamlit doesn't theme out of the box: severity-colored
badges/cards, a monospaced font for code/JSON blocks, and a branded header.
"""
from __future__ import annotations

import streamlit as st

PAGE_TITLE = "ArchGuard-AI"
PAGE_ICON = "🛡️"

# Keyed by schemas.risk_band() / SeverityLevel.value -- single source of
# truth for color mapping shared across theme, dashboard and exporters'
# conceptual palette (exporters use their own hex constants since they
# don't depend on Streamlit, but the values are kept visually consistent).
RISK_COLORS = {
    "critical": "#d32f2f",
    "high": "#f57c00",
    "medium": "#fbc02d",
    "low": "#388e3c",
}

SEVERITY_COLORS = {
    "critical": "#d32f2f",
    "high": "#f57c00",
    "medium": "#fbc02d",
    "low": "#388e3c",
    "informational": "#1976d2",
}

_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;600&family=Inter:wght@400;600;800&display=swap');

html, body, [class*="css"]  {
    font-family: 'Inter', sans-serif;
}

code, pre, .stCode {
    font-family: 'JetBrains Mono', monospace !important;
}

/* Branded gradient header banner used at the top of every page. */
.archguard-header {
    background: linear-gradient(90deg, #d32f2f 0%, #f57c00 100%);
    padding: 1.1rem 1.5rem;
    border-radius: 10px;
    margin-bottom: 1.5rem;
    box-shadow: 0 4px 14px rgba(211, 47, 47, 0.25);
}
.archguard-header h1 {
    color: #ffffff;
    margin: 0;
    font-weight: 800;
    font-size: 1.6rem;
    letter-spacing: 0.02em;
}
.archguard-header p {
    color: #ffe9e0;
    margin: 0.2rem 0 0 0;
    font-size: 0.92rem;
}

/* Generic metric/info card with a colored left border. */
.archguard-card {
    background-color: #161b22;
    border: 1px solid #30363d;
    border-left: 5px solid #ff4b4b;
    border-radius: 8px;
    padding: 0.9rem 1.1rem;
    margin-bottom: 0.8rem;
}
.archguard-card h4 {
    margin: 0 0 0.3rem 0;
    color: #e6edf3;
}

/* Severity-colored badge chip, e.g. <span class="archguard-badge critical">CRITICAL</span> */
.archguard-badge {
    display: inline-block;
    padding: 0.15rem 0.6rem;
    border-radius: 999px;
    font-size: 0.75rem;
    font-weight: 700;
    letter-spacing: 0.03em;
    color: #ffffff;
    text-transform: uppercase;
}
.archguard-badge.critical { background-color: #d32f2f; }
.archguard-badge.high { background-color: #f57c00; }
.archguard-badge.medium { background-color: #fbc02d; color: #1a1a1a; }
.archguard-badge.low { background-color: #388e3c; }
.archguard-badge.informational { background-color: #1976d2; }

/* Card variants matching the badge palette, for e.g. vulnerability write-ups. */
.archguard-card.critical { border-left-color: #d32f2f; }
.archguard-card.high { border-left-color: #f57c00; }
.archguard-card.medium { border-left-color: #fbc02d; }
.archguard-card.low { border-left-color: #388e3c; }
.archguard-card.informational { border-left-color: #1976d2; }

section[data-testid="stSidebar"] {
    border-right: 1px solid #30363d;
}
</style>
"""


def apply_theme() -> None:
    """Inject the shared dark CSS theme. Call once near the top of every page."""
    st.markdown(_CSS, unsafe_allow_html=True)


def render_header(subtitle: str = "STRIDE Threat Modeling via IA — Diagramas de Arquitetura") -> None:
    """Render the branded gradient header banner."""
    st.markdown(
        f"""
        <div class="archguard-header">
            <h1>{PAGE_ICON} {PAGE_TITLE}</h1>
            <p>{subtitle}</p>
        </div>
        """,
        unsafe_allow_html=True,
    )


def severity_badge_html(severity: str) -> str:
    """Return an HTML badge chip for a severity/risk-band string."""
    normalized = (severity or "").lower()
    label = severity.upper() if severity else "UNKNOWN"
    return f'<span class="archguard-badge {normalized}">{label}</span>'


def risk_color(band: str) -> str:
    return RISK_COLORS.get((band or "").lower(), "#888888")


def severity_color(severity: str) -> str:
    return SEVERITY_COLORS.get((severity or "").lower(), "#888888")


__all__ = [
    "PAGE_TITLE",
    "PAGE_ICON",
    "RISK_COLORS",
    "SEVERITY_COLORS",
    "apply_theme",
    "render_header",
    "severity_badge_html",
    "risk_color",
    "severity_color",
]
