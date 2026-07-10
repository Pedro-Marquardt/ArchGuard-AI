"""Page: Report — select persisted STRIDE reports and export (single or bulk)."""
from __future__ import annotations

from datetime import datetime

import streamlit as st

from ..audit import (
    check_db_health,
    export_execution_json,
    export_execution_markdown,
    export_execution_pdf,
    export_executions_json_zip,
    export_executions_markdown_zip,
    export_executions_pdf_zip,
    get_execution,
    list_executions,
    load_diagram_bytes,
)
from ..config import audit_enabled
from ..core.schemas import StrideReport
from ..exporters.json_exporter import export_json
from ..exporters.markdown_exporter import export_markdown, render_markdown
from ..exporters.pdf_exporter import export_pdf


def _report_label(analysis_id: str, filename: str, generated_at, risk: float) -> str:
    ts = generated_at.strftime("%Y-%m-%d %H:%M")
    return f"{ts} — {filename} — risco {risk:.1f} ({analysis_id})"


def _session_report_option() -> tuple[str, StrideReport] | None:
    report = st.session_state.get("report")
    if isinstance(report, StrideReport):
        return ("__session__", report)
    return None


def render() -> None:
    st.header("Report")
    st.caption("Selecione um relatório persistido ou exporte todos de uma vez.")

    session_opt = _session_report_option()
    summaries = list_executions() if audit_enabled() and check_db_health() else []

    if not summaries and session_opt is None:
        if not audit_enabled():
            st.warning("Configure `DATABASE_URL` e execute análises para persistir relatórios.")
        elif not check_db_health():
            st.error("PostgreSQL indisponível — não há relatórios para exportar.")
        else:
            st.info("Nenhum relatório persistido. Conclua uma análise na aba **Analisar**.")
        return

    options: list[str] = []
    id_by_label: dict[str, str] = {}

    if session_opt:
        sid, sreport = session_opt
        label = _report_label(
            sreport.analysis_id,
            str(st.session_state.get("last_analysis", {}).get("filename", "diagrama")),
            sreport.generated_at,
            sreport.overall_risk_score,
        )
        label = f"[sessão atual] {label}"
        options.append(label)
        id_by_label[label] = sid

    for s in summaries:
        label = _report_label(s.analysis_id, s.filename, s.generated_at, s.overall_risk_score)
        options.append(label)
        id_by_label[label] = s.analysis_id

    selected_label = st.selectbox("Relatório", options, key="report_select_label")
    selected_id = id_by_label[selected_label]

    if selected_id == "__session__":
        report = session_opt[1]  # type: ignore[index]
        summary = None
        diagram_bytes = st.session_state.get("last_upload_bytes")
        diagram_ct = None
    else:
        loaded = get_execution(selected_id)
        if loaded is None:
            st.error("Relatório não encontrado.")
            return
        summary, report = loaded
        diagram_bytes = load_diagram_bytes(summary) if summary else None
        diagram_ct = summary.diagram_content_type if summary else None

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Risco", f"{report.overall_risk_score:.1f}")
    m2.metric("Band", report.risk_band.upper())
    m3.metric("Componentes", len(report.components))
    m4.metric("Ameaças", len(report.vulnerabilities))

    if diagram_bytes and (diagram_ct or "").startswith("image/"):
        st.image(diagram_bytes, caption="Diagrama analisado", use_column_width=True)

    st.markdown("#### Exportar relatório selecionado")
    c1, c2, c3 = st.columns(3)

    if selected_id == "__session__":
        pdf_data = export_pdf(report)
        json_data = export_json(report)
        md_data = export_markdown(report)
    else:
        pdf_data = export_execution_pdf(selected_id) or b""
        json_data = export_execution_json(selected_id) or b""
        md_data = export_execution_markdown(selected_id) or b""

    with c1:
        st.download_button(
            "PDF (com diagrama quando disponível)",
            data=pdf_data,
            file_name=f"{report.analysis_id}.pdf",
            mime="application/pdf",
            use_container_width=True,
        )
    with c2:
        st.download_button(
            "JSON",
            data=json_data,
            file_name=f"{report.analysis_id}.json",
            mime="application/json",
            use_container_width=True,
        )
    with c3:
        st.download_button(
            "Markdown",
            data=md_data,
            file_name=f"{report.analysis_id}.md",
            mime="text/markdown",
            use_container_width=True,
        )

    if summaries:
        st.divider()
        st.markdown("#### Exportar todos os relatórios persistidos")
        st.caption(f"{len(summaries)} relatório(s) no banco de auditoria.")
        all_ids = [s.analysis_id for s in summaries]
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        b1, b2, b3 = st.columns(3)
        with b1:
            st.download_button(
                "Todos — PDF (ZIP)",
                data=export_executions_pdf_zip(all_ids),
                file_name=f"reports_{stamp}.pdf.zip",
                mime="application/zip",
                use_container_width=True,
            )
        with b2:
            st.download_button(
                "Todos — JSON (ZIP)",
                data=export_executions_json_zip(all_ids),
                file_name=f"reports_{stamp}.json.zip",
                mime="application/zip",
                use_container_width=True,
            )
        with b3:
            st.download_button(
                "Todos — Markdown (ZIP)",
                data=export_executions_markdown_zip(all_ids),
                file_name=f"reports_{stamp}.md.zip",
                mime="application/zip",
                use_container_width=True,
            )

    with st.expander("Pré-visualização Markdown", expanded=False):
        st.markdown(render_markdown(report))


__all__ = ["render"]
