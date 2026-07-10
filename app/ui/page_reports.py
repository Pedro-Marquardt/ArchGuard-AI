"""Page: Reports — download PDF/JSON/Markdown + a live Markdown preview.

Per PROMPT_MASTER_ARCHGUARD.md Tarefa 8.5.
"""
from __future__ import annotations

from typing import Optional

import streamlit as st

from ..core.schemas import StrideReport
from ..exporters.json_exporter import export_json
from ..exporters.markdown_exporter import export_markdown, render_markdown
from ..exporters.pdf_exporter import export_pdf


def render() -> None:
    st.header("📄 Relatórios")

    report: Optional[StrideReport] = st.session_state.get("report")
    if report is None:
        st.info(
            "Nenhuma análise na sessão. Execute uma análise na aba **Analisar** — "
            "o relatório permanece ao trocar de aba até uma nova análise."
        )
        return

    st.markdown("Baixe o relatório STRIDE completo no formato desejado:")
    col1, col2, col3 = st.columns(3)

    with col1:
        st.download_button(
            "⬇️ Baixar PDF",
            data=export_pdf(report),
            file_name=f"{report.analysis_id}.pdf",
            mime="application/pdf",
            use_container_width=True,
        )
    with col2:
        st.download_button(
            "⬇️ Baixar JSON",
            data=export_json(report),
            file_name=f"{report.analysis_id}.json",
            mime="application/json",
            use_container_width=True,
        )
    with col3:
        st.download_button(
            "⬇️ Baixar Markdown",
            data=export_markdown(report),
            file_name=f"{report.analysis_id}.md",
            mime="text/markdown",
            use_container_width=True,
        )

    if report.improved_mermaid_diagram:
        st.download_button(
            "🎨 Baixar Diagrama Aprimorado (Mermaid)",
            data=report.improved_mermaid_diagram.encode("utf-8"),
            file_name=f"{report.analysis_id}_aprimorado.mmd",
            mime="text/plain",
            use_container_width=True,
        )
    elif report.improved_diagram_svg:
        st.download_button(
            "🎨 Baixar Diagrama Aprimorado (SVG)",
            data=report.improved_diagram_svg.encode("utf-8"),
            file_name=f"{report.analysis_id}_aprimorado.svg",
            mime="image/svg+xml",
            use_container_width=True,
        )

    st.divider()
    st.markdown("#### Pré-visualização (Markdown)")
    with st.expander("Ver relatório completo em Markdown", expanded=False):
        st.markdown(render_markdown(report))


__all__ = ["render"]
