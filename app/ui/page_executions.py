"""Page: Executions — audit history with expandable rows and PDF export."""
from __future__ import annotations

from datetime import datetime
from typing import Sequence

import streamlit as st

from ..audit import (
    ExecutionSummary,
    check_db_health,
    distinct_llm_providers,
    export_execution_json,
    export_execution_markdown,
    export_execution_pdf,
    export_executions_combined_pdf,
    export_executions_pdf_zip,
    get_execution,
    list_executions,
    load_diagram_artifact,
    load_diagram_bytes,
    load_diagram_text,
    restore_execution_to_session,
)
from ..config import audit_enabled
from ..exporters.markdown_exporter import render_markdown
from ..storage import DIAGRAMA_APRIMORADO, DIAGRAMA_FLOW_DATA, DIAGRAMA_OFICIAL
from .mermaid_view import render_mermaid


def _restore_session_callback(analysis_id: str) -> None:
    """on_click handler — runs before widgets render (works inside collapsed expanders)."""
    if restore_execution_to_session(analysis_id):
        st.session_state["exec_restore_notice"] = ("success", analysis_id)
        st.session_state["exec_expanded_id"] = analysis_id
    else:
        st.session_state["exec_restore_notice"] = ("error", analysis_id)


def _show_restore_notice() -> None:
    notice = st.session_state.pop("exec_restore_notice", None)
    if not notice:
        return
    kind, analysis_id = notice
    if kind == "success":
        st.success(
            f"Sessão restaurada (`{analysis_id}`) — abra **Analisar** ou **Dashboard**."
        )
    else:
        st.error(f"Não foi possível restaurar a execução `{analysis_id}`.")


def _expander_title(summary: ExecutionSummary) -> str:
    ts = summary.generated_at.strftime("%Y-%m-%d %H:%M")
    return (
        f"{ts} · {summary.filename} · risco {summary.overall_risk_score:.1f} "
        f"({summary.risk_band}) · {summary.llm_provider} · {summary.execution_source}"
    )


def apply_execution_filters(
    summaries: Sequence[ExecutionSummary],
    *,
    name_query: str = "",
    component_count: int = 0,
) -> list[ExecutionSummary]:
    """Filter executions by diagram filename (substring) and exact component count."""
    result = list(summaries)
    query = name_query.strip().lower()
    if query:
        result = [s for s in result if query in s.filename.lower()]
    if component_count > 0:
        result = [s for s in result if s.component_count == component_count]
    return result


def _render_mermaid_preview(caption: str, source: str | None) -> None:
    if not source or not source.strip():
        st.caption(f"{caption}: não disponível.")
        return
    try:
        render_mermaid(source, height=360)
    except Exception:
        st.warning(f"Não foi possível renderizar {caption.lower()}.")
        st.code(source.strip(), language="text")


def render() -> None:
    st.header("Execuções")
    st.markdown(
        "Histórico de análises STRIDE persistidas no PostgreSQL. Cada execução guarda no "
        "**MinIO (S3)** o diagrama oficial enviado, o fluxo **Mermaid** gerado e o diagrama "
        "**aprimorado** (quando solicitado na análise). "
        "Use **Restaurar sessão** para carregar relatório e diagrama original na sessão atual — "
        "disponível nas abas **Analisar** (ver resultado ou reexecutar STRIDE) e **Dashboard**."
    )

    if not audit_enabled():
        st.info("Auditoria desabilitada — configure `DATABASE_URL` no `.env`.")
        return

    if not check_db_health():
        st.error("PostgreSQL indisponível. Suba o stack com `./scripts/docker-up.sh`.")
        return

    _show_restore_notice()

    providers = ["(todos)"] + distinct_llm_providers()
    bands = ["(todos)", "critical", "high", "medium", "low"]

    fcol1, fcol2 = st.columns(2)
    with fcol1:
        provider_filter = st.selectbox("Filtrar por LLM", providers, key="exec_filter_llm")
    with fcol2:
        band_filter = st.selectbox("Filtrar por risco", bands, key="exec_filter_band")

    scol1, scol2 = st.columns(2)
    with scol1:
        name_query = st.text_input(
            "Buscar diagrama",
            placeholder="Nome do arquivo (ex.: architecture.png)",
            key="exec_filter_name",
        )
    with scol2:
        component_count = st.number_input(
            "Componentes",
            min_value=0,
            value=0,
            step=1,
            help="0 = qualquer quantidade; N > 0 = match exato",
            key="exec_filter_components",
        )

    llm = None if provider_filter == "(todos)" else provider_filter
    band = None if band_filter == "(todos)" else band_filter
    all_summaries = list_executions(llm_provider=llm, risk_band_filter=band)
    summaries = apply_execution_filters(
        all_summaries,
        name_query=name_query,
        component_count=int(component_count),
    )

    if not all_summaries:
        st.info("Nenhuma execução registrada ainda. Conclua uma análise na aba **Analisar**.")
        return

    if not summaries:
        st.warning("Nenhuma execução corresponde aos filtros atuais.")
        return

    filtered_ids = [s.analysis_id for s in summaries]
    stamp = datetime.now().strftime("%Y%m%d_%H%M")

    exp1, exp2 = st.columns(2)
    with exp1:
        st.download_button(
            "Exportar todos — PDFs separados (ZIP)",
            data=export_executions_pdf_zip(filtered_ids),
            file_name=f"executions_{stamp}.zip",
            mime="application/zip",
            use_container_width=True,
            key="exec_export_zip",
        )
    with exp2:
        st.download_button(
            "Exportar todos — PDF único",
            data=export_executions_combined_pdf(filtered_ids),
            file_name=f"executions_{stamp}.pdf",
            mime="application/pdf",
            use_container_width=True,
            key="exec_export_combined",
        )

    if len(summaries) < len(all_summaries):
        st.caption(
            f"{len(summaries)} de {len(all_summaries)} execução(ões) — clique para expandir."
        )
    else:
        st.caption(f"{len(summaries)} execução(ões) — clique para expandir.")
    st.divider()

    for summary in summaries:
        expanded = st.session_state.get("exec_expanded_id") == summary.analysis_id
        with st.expander(_expander_title(summary), expanded=expanded):
            loaded = get_execution(summary.analysis_id)
            if loaded is None:
                st.error("Dados indisponíveis.")
                continue

            _, report = loaded

            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Risco", f"{summary.overall_risk_score:.1f}")
            m2.metric("Band", summary.risk_band.upper())
            m3.metric("Componentes", summary.component_count)
            m4.metric("Ameaças", summary.vulnerability_count)

            st.caption(
                f"`{summary.analysis_id}` · embedding: "
                f"`{summary.embedding_provider}` / `{summary.embedding_model}` · "
                f"origem: `{summary.execution_source}` · "
                f"conf. detecção: {summary.detection_confidence_avg * 100:.0f}%"
            )

            diagram_bytes = load_diagram_artifact(summary, DIAGRAMA_OFICIAL) or load_diagram_bytes(
                summary
            )
            official_ct = (summary.diagrams_s3 or {}).get(DIAGRAMA_OFICIAL, {}).get(
                "content_type"
            ) or summary.diagram_content_type
            if diagram_bytes and (
                (official_ct or "").startswith("image/") or official_ct == "image/svg+xml"
            ):
                st.image(diagram_bytes, caption="Diagrama oficial", use_column_width=True)
            elif summary.diagram_s3_key or (summary.diagrams_s3 or {}).get(DIAGRAMA_OFICIAL):
                st.caption("Diagrama oficial: referência S3 presente (preview indisponível).")

            pdf_bytes = export_execution_pdf(summary.analysis_id)
            json_bytes = export_execution_json(summary.analysis_id)
            md_bytes = export_execution_markdown(summary.analysis_id)

            g1, g2, g3, g4 = st.columns(4)
            with g1:
                st.button(
                    "Restaurar sessão",
                    key=f"exec_load_{summary.analysis_id}",
                    use_container_width=True,
                    on_click=_restore_session_callback,
                    kwargs={"analysis_id": summary.analysis_id},
                    help=(
                        "Carrega o relatório STRIDE e o diagrama original na sessão atual. "
                        "Use a aba Analisar para ver o resultado ou reexecutar a análise; "
                        "use Dashboard para os gráficos."
                    ),
                )
            with g2:
                st.download_button(
                    "PDF",
                    data=pdf_bytes or b"",
                    file_name=f"{summary.analysis_id}.pdf",
                    mime="application/pdf",
                    disabled=pdf_bytes is None,
                    key=f"exec_pdf_{summary.analysis_id}",
                    use_container_width=True,
                )
            with g3:
                st.download_button(
                    "JSON",
                    data=json_bytes or b"",
                    file_name=f"{summary.analysis_id}.json",
                    mime="application/json",
                    disabled=json_bytes is None,
                    key=f"exec_json_{summary.analysis_id}",
                    use_container_width=True,
                )
            with g4:
                st.download_button(
                    "MD",
                    data=md_bytes or b"",
                    file_name=f"{summary.analysis_id}.md",
                    mime="text/markdown",
                    disabled=md_bytes is None,
                    key=f"exec_md_{summary.analysis_id}",
                    use_container_width=True,
                )

            flow_mermaid = load_diagram_text(summary, DIAGRAMA_FLOW_DATA) or report.mermaid_diagram
            improved_mermaid = (
                load_diagram_text(summary, DIAGRAMA_APRIMORADO) or report.improved_mermaid_diagram
            )

            st.subheader("Fluxo de dados (Mermaid)")
            _render_mermaid_preview("Fluxo de dados", flow_mermaid)

            st.subheader("Diagrama aprimorado")
            _render_mermaid_preview("Diagrama aprimorado", improved_mermaid)

            tab_json, tab_md = st.tabs(["Preview JSON", "Preview Markdown"])
            with tab_json:
                st.json(report.model_dump(mode="json"))
            with tab_md:
                st.markdown(render_markdown(report))


__all__ = ["apply_execution_filters", "render"]
