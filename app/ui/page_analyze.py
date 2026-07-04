"""Page: Analyze — upload a diagram and run the full STRIDE pipeline.

Per PROMPT_MASTER_ARCHGUARD.md Tarefa 8.3. Wires together the sidebar config
(app.ui.sidebar) with the core pipeline (app.core.stride_engine.run_pipeline)
and the ntfy notification trigger rules (app.notifications.ntfy_client).
"""
from __future__ import annotations

import os
from typing import Optional

import pandas as pd
import streamlit as st
from streamlit_mermaid import st_mermaid

from ..core.image_loader import CairoNotAvailableError, SUPPORTED_EXTENSIONS, UnsupportedFileError
from ..core.rag_store import RagStore, RagStoreError, embed_fn_from_provider
from ..core.schemas import StrideReport
from ..core.stride_engine import StrideEngineError, generate_improved_diagram_svg, run_pipeline
from ..core.vision_detector import YoloDetector
from ..llm.base import LLMProvider
from ..llm.factory import get_provider
from ..notifications.ntfy_client import notify_report
from .sidebar import SidebarConfig
from .theme import severity_badge_html

_UPLOAD_TYPES = sorted(ext.lstrip(".") for ext in SUPPORTED_EXTENSIONS)


@st.cache_resource(show_spinner="Carregando modelo YOLO...")
def _load_yolo_detector(model_path: str) -> Optional[YoloDetector]:
    """Load the ONNX YOLO detector once per Streamlit server process.

    No secrets are involved (just a local file path), so caching here is
    safe and avoids reloading the ONNX Runtime session on every analysis.
    Returns None (graceful degradation to LLM-vision-only) if the model file
    is missing or fails to load.
    """
    try:
        return YoloDetector(model_path)
    except Exception as exc:  # noqa: BLE001 - degrade gracefully to LLM-vision-only
        st.sidebar.warning(f"Modelo YOLO indisponível em '{model_path}': {exc}")
        return None


def _build_provider(config: SidebarConfig) -> LLMProvider:
    """Construct a fresh LLMProvider for this run. Never cached: it embeds the
    user's API key, which per the master prompt's security rules must live
    only in st.session_state, not in any process-wide cache."""
    kwargs = {}
    if config.provider_name == "ollama":
        kwargs["base_url"] = config.ollama_base_url
    elif config.provider_name == "anthropic":
        kwargs["model"] = config.anthropic_model
    return get_provider(config.provider_name, api_key=config.api_key, **kwargs)


def _build_rag(config: SidebarConfig, provider: LLMProvider):
    """Construct a RagStore + embed_fn pair, or (None, None) if RAG is
    disabled or ChromaDB is unreachable -- never blocks the pipeline."""
    if not config.rag_enabled:
        return None, None
    try:
        rag = RagStore(host=config.chroma_host, port=config.chroma_port, token=config.chroma_token)
        embed_fn = embed_fn_from_provider(provider)
        return rag, embed_fn
    except RagStoreError as exc:
        st.warning(f"RAG (ChromaDB) indisponível, prosseguindo sem contexto adicional: {exc}")
        return None, None


def render(config: SidebarConfig) -> None:
    st.header("🔍 Analisar Diagrama de Arquitetura")
    st.caption("Envie um diagrama (PNG/JPG/SVG/XML) para gerar a modelagem de ameaças STRIDE.")

    uploaded = st.file_uploader("Diagrama de arquitetura", type=_UPLOAD_TYPES)

    if uploaded is not None and (uploaded.type or "").startswith("image/"):
        st.image(uploaded, caption=uploaded.name, use_column_width=True)

    if not config.is_ready:
        st.info("Configure uma API key válida na barra lateral para habilitar a análise (ou selecione Ollama).")

    generate_improved = st.checkbox(
        "🎨 Também gerar um diagrama aprimorado (SVG) com as melhorias recomendadas, para comparação",
        value=False,
        key="analyze_generate_improved_diagram",
        help="Faz uma chamada extra ao LLM para desenhar uma versão da arquitetura já com as "
        "contramedidas aplicadas (ex.: WAF, MFA, segmentação de rede), em formato SVG (leve).",
    )

    analyze_clicked = st.button(
        "🚀 Executar Análise STRIDE",
        type="primary",
        disabled=uploaded is None or not config.is_ready,
    )

    if analyze_clicked and uploaded is not None:
        _run_analysis(uploaded, config, generate_improved_diagram=generate_improved)

    report: Optional[StrideReport] = st.session_state.get("report")
    if report is not None:
        _render_report(report)


def _run_analysis(uploaded, config: SidebarConfig, generate_improved_diagram: bool = False) -> None:
    file_bytes = uploaded.getvalue()
    with st.spinner("Executando pipeline STRIDE (detecção → RAG → LLM)..."):
        try:
            provider = _build_provider(config)
            model_path = os.environ.get("YOLO_MODEL_PATH", "./models/archguard-v1.onnx")
            yolo = _load_yolo_detector(model_path)
            rag, embed_fn = _build_rag(config, provider)

            report = run_pipeline(
                file_bytes=file_bytes,
                filename=uploaded.name,
                provider=provider,
                yolo=yolo,
                rag=rag,
                embed_fn=embed_fn,
                conf_threshold=config.yolo_confidence_threshold,
            )
            st.session_state["report"] = report
            st.success("Análise concluída com sucesso!")

            if generate_improved_diagram:
                with st.spinner("Gerando diagrama aprimorado (SVG)..."):
                    try:
                        report.improved_diagram_svg = generate_improved_diagram_svg(report, provider)
                        st.toast("Diagrama aprimorado gerado.", icon="🎨")
                    except StrideEngineError as exc:
                        # Never let this optional extra step break the main analysis result.
                        st.warning(f"Não foi possível gerar o diagrama aprimorado: {exc}")

            if config.ntfy_enabled and config.ntfy_topic:
                notify_report(config.ntfy_base_url, config.ntfy_topic, report, notify_mode=config.ntfy_mode)
                st.toast("Notificação ntfy enviada.", icon="🔔")

        except (UnsupportedFileError, CairoNotAvailableError) as exc:
            st.error(f"Arquivo não suportado: {exc}")
        except StrideEngineError as exc:
            st.error(f"Falha na análise STRIDE: {exc}")
        except ValueError as exc:
            st.error(f"Configuração inválida: {exc}")
        except Exception as exc:  # noqa: BLE001 - never let the UI crash on an unexpected error
            st.error(f"Erro inesperado durante a análise: {exc}")


def _render_report(report: StrideReport) -> None:
    st.divider()
    st.subheader("📊 Resultado da Análise")

    band = report.risk_band
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Pontuação de Risco", f"{report.overall_risk_score:.1f} / 10")
    col2.metric("Nível de Risco", band.upper())
    col3.metric("Componentes", len(report.components))
    col4.metric("Ameaças", len(report.vulnerabilities))

    st.markdown(
        f"**Provedor LLM:** {report.llm_provider_used or 'n/a'}  |  "
        f"**Confiança média de detecção:** {report.detection_confidence_avg * 100:.0f}%"
    )

    if report.diagram_summary:
        st.markdown("#### 🖼️ Resumo do Diagrama")
        st.write(report.diagram_summary)

    if report.executive_summary:
        st.markdown("#### 📝 Resumo Executivo")
        st.write(report.executive_summary)

    if report.critical_findings:
        st.markdown("#### 🔥 Achados Críticos")
        for finding in report.critical_findings:
            st.markdown(f"- {finding}")

    if report.components:
        st.markdown("#### 🧩 Componentes Detectados")
        df = pd.DataFrame(
            [
                {
                    "Nome": c.name,
                    "Tipo": c.type.value,
                    "Confiança": f"{c.confidence * 100:.0f}%",
                    "Fonte": c.source.value,
                    "Nível de Confiança": c.trust_level,
                }
                for c in report.components
            ]
        )
        st.dataframe(df, use_container_width=True, hide_index=True)

    if report.mermaid_diagram:
        st.markdown("#### 🗺️ Diagrama de Fluxo de Dados (Mermaid)")
        try:
            st_mermaid(report.mermaid_diagram, height="420px")
        except Exception:
            st.code(report.mermaid_diagram, language="text")

    if report.improved_diagram_svg:
        st.markdown("#### 🎨 Diagrama Aprimorado (Comparação)")
        st.caption("Versão da arquitetura com as contramedidas recomendadas aplicadas, gerada pelo LLM em SVG.")
        st.markdown(report.improved_diagram_svg, unsafe_allow_html=True)
        st.download_button(
            "⬇️ Baixar diagrama aprimorado (SVG)",
            data=report.improved_diagram_svg.encode("utf-8"),
            file_name=f"{report.analysis_id}_aprimorado.svg",
            mime="image/svg+xml",
        )

    if report.vulnerabilities:
        st.markdown("#### ⚠️ Ameaças (STRIDE)")
        ordered = sorted(report.vulnerabilities, key=lambda v: v.implementation_priority)
        for vuln in ordered:
            with st.expander(f"[{vuln.category.value}] {vuln.title}"):
                st.markdown(severity_badge_html(vuln.severity.value), unsafe_allow_html=True)
                st.write(f"**Descrição:** {vuln.description}")
                st.write(f"**Vetor de ataque:** {vuln.attack_vector}")
                st.write(f"**Impacto:** {vuln.impact}")
                st.write(f"**Prioridade de implementação:** {vuln.implementation_priority}/5")
                st.write("**Contramedidas:**")
                for cm in vuln.countermeasures:
                    st.markdown(f"- {cm}")
                if vuln.cve_references:
                    st.write(f"**CVE:** {', '.join(vuln.cve_references)}")
                if vuln.cwe_references:
                    st.write(f"**CWE:** {', '.join(vuln.cwe_references)}")
    else:
        st.info("Nenhuma vulnerabilidade identificada.")

    if report.priority_actions:
        st.markdown("#### ✅ Plano de Ação Priorizado")
        for i, action in enumerate(report.priority_actions, start=1):
            st.markdown(f"{i}. {action}")


__all__ = ["render"]
