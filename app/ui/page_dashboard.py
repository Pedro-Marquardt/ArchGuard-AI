"""Page: Dashboard — Plotly visualizations over the current StrideReport.

Per PROMPT_MASTER_ARCHGUARD.md Tarefa 8.4: distribution by STRIDE category,
by severity, and a component × category heatmap, plus an overall risk gauge.
"""
from __future__ import annotations

from typing import Optional

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from ..core.schemas import StrideReport
from .theme import risk_color, severity_color

_TRANSPARENT_LAYOUT = dict(paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", font_color="#e6edf3")


def render() -> None:
    st.header("📈 Dashboard de Risco")

    report: Optional[StrideReport] = st.session_state.get("report")
    if report is None:
        st.info(
            "Nenhuma análise na sessão. Execute uma análise na aba **Analisar** — "
            "o relatório permanece ao trocar de aba até uma nova análise."
        )
        return

    _render_risk_gauge(report)

    col1, col2 = st.columns(2)
    with col1:
        _render_category_chart(report)
    with col2:
        _render_severity_chart(report)

    _render_component_heatmap(report)


def _render_risk_gauge(report: StrideReport) -> None:
    band = report.risk_band
    fig = go.Figure(
        go.Indicator(
            mode="gauge+number",
            value=report.overall_risk_score,
            number={"suffix": " / 10"},
            title={"text": f"Pontuação Geral de Risco ({band.upper()})"},
            gauge={
                "axis": {"range": [0, 10]},
                "bar": {"color": risk_color(band)},
                "steps": [
                    {"range": [0, 2.5], "color": "#1b5e20"},
                    {"range": [2.5, 5], "color": "#f9a825"},
                    {"range": [5, 7.5], "color": "#e65100"},
                    {"range": [7.5, 10], "color": "#b71c1c"},
                ],
            },
        )
    )
    fig.update_layout(height=280, margin=dict(l=20, r=20, t=50, b=20), **_TRANSPARENT_LAYOUT)
    st.plotly_chart(fig, use_container_width=True)


def _render_category_chart(report: StrideReport) -> None:
    st.markdown("##### Ameaças por Categoria STRIDE")
    if not report.stride_matrix or not any(report.stride_matrix.values()):
        st.caption("Sem dados.")
        return
    df = pd.DataFrame(
        [{"Categoria": k.replace("_", " ").title(), "Contagem": v} for k, v in report.stride_matrix.items()]
    )
    fig = px.bar(df, x="Categoria", y="Contagem", color="Categoria")
    fig.update_layout(showlegend=False, **_TRANSPARENT_LAYOUT)
    st.plotly_chart(fig, use_container_width=True)


def _render_severity_chart(report: StrideReport) -> None:
    st.markdown("##### Ameaças por Severidade")
    if not report.vulnerabilities:
        st.caption("Sem dados.")
        return
    counts: dict[str, int] = {}
    for v in report.vulnerabilities:
        counts[v.severity.value] = counts.get(v.severity.value, 0) + 1
    df = pd.DataFrame([{"Severidade": k.title(), "Contagem": v} for k, v in counts.items()])
    color_map = {k.title(): severity_color(k) for k in counts}
    fig = px.pie(df, names="Severidade", values="Contagem", color="Severidade", color_discrete_map=color_map)
    fig.update_layout(**_TRANSPARENT_LAYOUT)
    st.plotly_chart(fig, use_container_width=True)


def _render_component_heatmap(report: StrideReport) -> None:
    st.markdown("##### Heatmap: Componente × Categoria STRIDE")
    if not report.vulnerabilities:
        st.caption("Sem dados suficientes para o heatmap.")
        return

    component_names = {c.id: c.name for c in report.components}
    # Include any affected_component_id referenced only by a vulnerability
    # (e.g. a dangling reference) so no finding is silently dropped from view.
    comp_ids = list(component_names.keys())
    for v in report.vulnerabilities:
        if v.affected_component_id not in comp_ids:
            comp_ids.append(v.affected_component_id)

    categories = sorted({v.category.value for v in report.vulnerabilities})
    if not comp_ids or not categories:
        st.caption("Sem dados suficientes para o heatmap.")
        return

    comp_index = {cid: i for i, cid in enumerate(comp_ids)}
    cat_index = {cat: i for i, cat in enumerate(categories)}
    matrix = [[0 for _ in categories] for _ in comp_ids]

    for v in report.vulnerabilities:
        row = comp_index.get(v.affected_component_id)
        col = cat_index.get(v.category.value)
        if row is None or col is None:
            continue
        matrix[row][col] += 1

    comp_labels = [component_names.get(cid, cid) for cid in comp_ids]
    cat_labels = [c.replace("_", " ").title() for c in categories]

    fig = go.Figure(data=go.Heatmap(z=matrix, x=cat_labels, y=comp_labels, colorscale="Reds", showscale=True))
    fig.update_layout(height=max(300, 60 * len(comp_ids)), **_TRANSPARENT_LAYOUT)
    st.plotly_chart(fig, use_container_width=True)


__all__ = ["render"]
