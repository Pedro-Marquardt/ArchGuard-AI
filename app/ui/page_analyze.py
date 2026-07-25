"""Page: Analyze — upload a diagram and run the full STRIDE pipeline."""
from __future__ import annotations

import os
from typing import Optional

import pandas as pd
import streamlit as st

from ..audit import save_execution
from ..core.image_loader import (
    SUPPORTED_EXTENSIONS,
    CairoNotAvailableError,
    UnsupportedFileError,
)
from ..core.mermaid_generator import normalize_mermaid_source
from ..core.rag_ingest import rag_store_for_embedding
from ..core.rag_store import (
    RagStoreError,
    embed_fn_from_provider,
    local_embedding_function,
)
from ..core.schemas import StrideReport
from ..core.stride_engine import (
    StrideEngineError,
    generate_improved_mermaid_diagram,
    run_pipeline,
)
from ..core.vision_detector import YoloDetector
from ..llm.base import LLMProvider
from ..llm.factory import get_provider
from ..notifications.ntfy_client import notify_report
from .dialog_utils import dismiss_embedding_dialog
from .mermaid_view import render_mermaid
from .provider_config_common import resolve_cloud_credential
from .sidebar import SidebarConfig
from .theme import severity_badge_html

_UPLOAD_TYPES = sorted(ext.lstrip(".") for ext in SUPPORTED_EXTENSIONS)
_LOCAL_PROVIDERS = frozenset({"ollama", "lmstudio"})


@st.cache_resource(show_spinner="Carregando modelo YOLO...")
def _load_yolo_detector(model_path: str) -> Optional[YoloDetector]:
    try:
        return YoloDetector(model_path)
    except Exception as exc:  # noqa: BLE001
        st.sidebar.warning(f"Modelo YOLO indisponível em '{model_path}': {exc}")
        return None


def _resolve_credential(
    provider: str,
    *,
    secret_source: str,
    secret_ref: Optional[str],
    manual_value: Optional[str],
    env_var: Optional[str],
    aws_region: str = "us-east-1",
) -> Optional[str]:
    _ = (secret_source, secret_ref, env_var, aws_region)
    if provider in _LOCAL_PROVIDERS:
        return manual_value
    resolved = resolve_cloud_credential(provider, manual_key=manual_value, kind="llm")
    return resolved.value


def _provider_kwargs(config: SidebarConfig, *, for_embedding: bool = False) -> dict:
    provider = config.embedding_provider_name if for_embedding else config.provider_name
    kwargs: dict = {}

    if provider in _LOCAL_PROVIDERS:
        kwargs["base_url"] = (
            config.embedding_base_url if for_embedding else config.base_url
        )
        kwargs["embedding_model"] = config.embedding_model
        if not for_embedding:
            kwargs["chat_model"] = config.llm_chat_model
            kwargs["vision_model"] = config.llm_vision_model
    elif provider == "anthropic":
        kwargs["model"] = config.llm_chat_model if not for_embedding else config.llm_chat_model
        if for_embedding:
            kwargs["embedding_model"] = config.embedding_model
    elif provider == "bedrock":
        kwargs["region"] = config.aws_region
        if for_embedding:
            kwargs["embedding_model"] = config.embedding_model
        else:
            kwargs["chat_model"] = config.llm_chat_model
            kwargs["vision_model"] = config.llm_vision_model
    else:
        if for_embedding:
            kwargs["embedding_model"] = config.embedding_model
        else:
            kwargs["chat_model"] = config.llm_chat_model
            kwargs["vision_model"] = config.llm_vision_model

    return kwargs


def _build_provider(config: SidebarConfig) -> LLMProvider:
    credential = _resolve_credential(
        config.provider_name,
        secret_source=config.secret_source,
        secret_ref=config.secret_ref,
        manual_value=config.api_key,
        env_var=config.env_var_for_provider,
        aws_region=config.aws_region,
    )
    return get_provider(
        config.provider_name,
        api_key=credential,
        **_provider_kwargs(config),
    )


def _build_embedding_provider(config: SidebarConfig) -> LLMProvider:
    credential = _resolve_credential(
        config.embedding_provider_name,
        secret_source=config.embedding_secret_source,
        secret_ref=config.embedding_secret_ref,
        manual_value=config.embedding_api_key,
        env_var=config.embedding_env_var,
        aws_region=config.aws_region,
    )
    return get_provider(
        config.embedding_provider_name,
        api_key=credential,
        **_provider_kwargs(config, for_embedding=True),
    )


def _build_rag(config: SidebarConfig, llm_provider: LLMProvider):
    try:
        rag = rag_store_for_embedding(
            config.embedding_provider_name,
            config.embedding_model,
            create_if_missing=False,
        )
        if config.embedding_mode == "local":
            embed_fn = local_embedding_function(config.embedding_model)
        else:
            emb_provider = _build_embedding_provider(config)
            embed_fn = embed_fn_from_provider(emb_provider, local_model_name=config.embedding_model)
        return rag, embed_fn
    except RagStoreError as exc:
        st.warning(f"RAG (ChromaDB) indisponível, prosseguindo sem contexto adicional: {exc}")
        return None, None


def render_analyze_workspace(config: SidebarConfig, *, show_header: bool = True) -> None:
    """Upload diagram, run STRIDE pipeline, and show report."""
    if show_header:
        st.header("🔍 Analisar Diagrama de Arquitetura")
        st.caption("Envie um diagrama (PNG/JPG/SVG/XML) para gerar a modelagem de ameaças STRIDE.")

    report: Optional[StrideReport] = st.session_state.get("report")
    last_meta = st.session_state.get("last_analysis")
    if report is not None and isinstance(last_meta, dict):
        st.info(
            f"Última análise: **{last_meta.get('filename', 'diagrama')}** "
            f"(`{last_meta.get('analysis_id', report.analysis_id)}`) — "
            "permanece disponível nas abas **Dashboard** e **Execuções**."
        )

    uploaded = st.file_uploader(
        "Diagrama de arquitetura",
        type=_UPLOAD_TYPES,
        key="analyze_diagram_uploader",
    )

    restored_bytes = st.session_state.get("last_upload_bytes")
    if uploaded is not None and (uploaded.type or "").startswith("image/"):
        st.image(uploaded, caption=uploaded.name, use_column_width=True)
    elif restored_bytes:
        last_name = st.session_state.get("last_upload_name", "diagrama")
        restored = (
            isinstance(last_meta, dict)
            and last_meta.get("analysis_id") == report.analysis_id
            if report is not None
            else bool(last_meta)
        )
        caption = f"{last_name} (restaurado da sessão)" if restored else last_name
        st.image(restored_bytes, caption=caption, use_column_width=True)
    elif uploaded is None and st.session_state.get("last_upload_name"):
        st.caption(f"Último arquivo enviado: `{st.session_state['last_upload_name']}`")

    if not config.is_ready:
        st.info("Configure o LLM no botão **Configurar LLM** na barra lateral.")

    rag_ok, rag_msg = config.rag_ready()
    if not rag_ok:
        st.warning(rag_msg)

    generate_improved = st.checkbox(
        "🎨 Também gerar diagrama aprimorado (Mermaid) com contramedidas recomendadas, para comparação",
        value=False,
        key="analyze_generate_improved_diagram",
        on_change=dismiss_embedding_dialog,
    )

    can_analyze = config.is_ready and rag_ok and (
        uploaded is not None or st.session_state.get("last_upload_bytes") is not None
    )
    analyze_clicked = st.button(
        "🚀 Executar Análise STRIDE",
        type="primary",
        disabled=not can_analyze,
        on_click=dismiss_embedding_dialog,
    )

    if analyze_clicked:
        if uploaded is not None:
            _run_analysis(uploaded, config, generate_improved_diagram=generate_improved)
        else:
            _run_analysis_from_session(config, generate_improved_diagram=generate_improved)

    report = st.session_state.get("report")
    if report is not None:
        _render_report(report)


def render(config: SidebarConfig) -> None:
    render_analyze_workspace(config, show_header=True)


def _run_analysis(uploaded, config: SidebarConfig, generate_improved_diagram: bool = False) -> None:
    file_bytes = uploaded.getvalue()
    st.session_state["last_upload_bytes"] = file_bytes
    st.session_state["last_upload_name"] = uploaded.name
    _execute_pipeline(file_bytes, uploaded.name, config, generate_improved_diagram)


def _run_analysis_from_session(config: SidebarConfig, generate_improved_diagram: bool = False) -> None:
    file_bytes = st.session_state.get("last_upload_bytes")
    filename = st.session_state.get("last_upload_name", "diagram.png")
    if not file_bytes:
        st.error("Nenhum diagrama em memória — envie um arquivo novamente.")
        return
    _execute_pipeline(file_bytes, str(filename), config, generate_improved_diagram)


def _execute_pipeline(
    file_bytes: bytes,
    filename: str,
    config: SidebarConfig,
    generate_improved_diagram: bool,
) -> None:
    with st.status("Iniciando análise STRIDE...", expanded=True) as status:
        try:
            provider = _build_provider(config)
            model_path = os.environ.get("YOLO_MODEL_PATH", "./models/archguard-v1.onnx")
            yolo = _load_yolo_detector(model_path)
            rag, embed_fn = _build_rag(config, provider)

            def on_phase(label: str) -> None:
                status.update(label=label)

            report = run_pipeline(
                file_bytes=file_bytes,
                filename=filename,
                provider=provider,
                yolo=yolo,
                rag=rag,
                embed_fn=embed_fn,
                conf_threshold=config.yolo_confidence_threshold,
                on_phase=on_phase,
            )

            if generate_improved_diagram:
                status.update(label="Gerando diagrama aprimorado (Mermaid)...")
                report.improved_mermaid_diagram = generate_improved_mermaid_diagram(
                    report, provider=provider
                )
                st.toast("Diagrama aprimorado gerado.", icon="🎨")

            status.update(label="Salvando execução...")
            st.session_state["report"] = report
            st.session_state["last_analysis"] = {
                "analysis_id": report.analysis_id,
                "filename": filename,
                "generated_at": report.generated_at.isoformat(),
            }
            st.session_state["last_upload_bytes"] = file_bytes
            st.session_state["last_upload_name"] = filename
            save_execution(
                report,
                llm_provider=config.provider_name,
                embedding_provider=config.embedding_provider_name,
                embedding_model=config.embedding_model,
                diagram_bytes=file_bytes,
                diagram_filename=filename,
            )

            if config.ntfy_enabled and config.ntfy_topic:
                notify_report(config.ntfy_base_url, config.ntfy_topic, report, notify_mode=config.ntfy_mode)
                st.toast("Notificação ntfy enviada.", icon="🔔")

            status.update(label="Análise concluída", state="complete")
            st.success("Análise concluída com sucesso!")

        except (UnsupportedFileError, CairoNotAvailableError) as exc:
            status.update(label="Falha na análise", state="error")
            st.error(f"Arquivo não suportado: {exc}")
        except StrideEngineError as exc:
            status.update(label="Falha na análise", state="error")
            st.error(f"Falha na análise STRIDE: {exc}")
        except ValueError as exc:
            status.update(label="Falha na análise", state="error")
            st.error(f"Configuração inválida: {exc}")
        except Exception as exc:  # noqa: BLE001
            status.update(label="Falha na análise", state="error")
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


    if report.detection_fusion:
        with st.expander("Fusão YOLO + Vision"):
            f = report.detection_fusion
            c1, c2, c3 = st.columns(3)
            c1.metric("YOLO", f.yolo_count)
            c2.metric("Vision (gaps)", f.vision_count)
            c3.metric("Combinados", f.combined_count)
            st.caption(
                f"Modo vision: **{f.vision_mode}** | "
                f"Conf. YOLO: {f.yolo_avg_conf * 100:.0f}% | "
                f"Conf. combinada: {f.combined_avg_conf * 100:.0f}% | "
                f"Tipos: {', '.join(f.types_covered) or 'n/a'}"
            )

    if report.risk_assessment:
        with st.expander("Rubrica de criticidade"):
            ra = report.risk_assessment
            st.write(ra.rubric_explanation or "—")
            st.caption(
                f"Confiança: **{ra.confidence_in_analysis}** | "
                f"Base rubrica: {ra.risk_base_0_10:.1f} | "
                f"STRIDE LLM: {ra.stride_llm_score:.1f} | "
                f"Ajuste: {ra.qualitative_adjustment:+.1f} | "
                f"Modo: {ra.blend_mode}"
            )
            if ra.analysis_warnings:
                for w in ra.analysis_warnings:
                    st.warning(w)

    if report.diagram_summary:
        st.markdown("#### 🖼️ Resumo do Diagrama")
        st.write(report.diagram_summary)

    upload_bytes = st.session_state.get("last_upload_bytes")
    if upload_bytes:
        upload_name = st.session_state.get("last_upload_name", "diagrama")
        st.markdown("#### 📎 Diagrama Original")
        st.image(upload_bytes, caption=upload_name, use_column_width=True)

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
        m_col, r_col = st.columns([5, 1])
        with m_col:
            st.markdown("#### 🗺️ Diagrama de Fluxo de Dados (Mermaid)")
        with r_col:
            if st.button(
                "↻ Atualizar",
                key=f"mermaid-refresh-base-{report.analysis_id}",
                help="Use se o diagrama não aparecer após restaurar a sessão ou trocar de aba.",
            ):
                st.rerun()
        base_mermaid = normalize_mermaid_source(report.mermaid_diagram)
        try:
            render_mermaid(base_mermaid, height=420, key=f"mermaid-base-{report.analysis_id}")
        except Exception:
            st.warning("Não foi possível renderizar o diagrama base; exibindo código Mermaid.")
            st.code(base_mermaid, language="text")

    if report.improved_mermaid_diagram:
        m_col, r_col = st.columns([5, 1])
        with m_col:
            st.markdown("#### 🎨 Diagrama Aprimorado (Comparação)")
        with r_col:
            if st.button(
                "↻ Atualizar",
                key=f"mermaid-refresh-improved-{report.analysis_id}",
                help="Use se o diagrama não aparecer após restaurar a sessão ou trocar de aba.",
            ):
                st.rerun()
        st.caption(
            "Versão endurecida com nós de contramedida (WAF, MFA, KMS, SIEM, etc.) "
            "inferidos das recomendações STRIDE."
        )
        hardened_mermaid = normalize_mermaid_source(report.improved_mermaid_diagram)
        try:
            render_mermaid(
                hardened_mermaid,
                height=480,
                key=f"mermaid-improved-{report.analysis_id}",
            )
        except Exception:
            st.warning("Não foi possível renderizar o diagrama aprimorado; exibindo código Mermaid.")
            st.code(hardened_mermaid, language="text")
        st.download_button(
            "⬇️ Baixar diagrama aprimorado (Mermaid)",
            data=hardened_mermaid.encode("utf-8"),
            file_name=f"{report.analysis_id}_aprimorado.mmd",
            mime="text/plain",
        )
    elif report.improved_diagram_svg:
        st.markdown("#### 🎨 Diagrama Aprimorado (Comparação)")
        st.caption("Versão legada em SVG (relatórios antigos).")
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
                if vuln.improvement_cost_estimate_by_provider:
                    st.write("**Estimativa de custo da melhoria por provedor:**")
                    for provider in ("AWS", "Azure", "GCP"):
                        value = vuln.improvement_cost_estimate_by_provider.get(provider)
                        if value:
                            st.markdown(f"- **{provider}:** {value}")
                elif vuln.improvement_cost_estimate:
                    st.write(f"**Estimativa de custo da melhoria:** {vuln.improvement_cost_estimate}")
                if vuln.cve_references:
                    st.write(f"**CVE:** {', '.join(vuln.cve_references)}")
                if vuln.cwe_references:
                    st.write(f"**CWE:** {', '.join(vuln.cwe_references)}")
    else:
        st.info("Nenhuma vulnerabilidade identificada.")

    if report.improvement_cost_total_estimate_by_provider or report.improvement_cost_total_estimate:
        st.markdown("#### 💰 Custo estimado de melhoria da arquitetura a partir das vulnerabilidades identificadas")
        st.caption(
            "As faixas abaixo consolidam o esforço mensal estimado para tratar as vulnerabilidades "
            "identificadas, oferecendo três cenários por provedor de nuvem para apoiar a priorização."
        )
        if report.improvement_cost_total_estimate_by_provider:
            for provider in ("AWS", "Azure", "GCP"):
                value = report.improvement_cost_total_estimate_by_provider.get(provider)
                if value:
                    st.markdown(f"- **{provider}:** {value}")
        elif report.improvement_cost_total_estimate:
            st.info(report.improvement_cost_total_estimate)

    if report.priority_actions:
        st.markdown("#### ✅ Plano de Ação Priorizado")
        for i, action in enumerate(report.priority_actions, start=1):
            st.markdown(f"{i}. {action}")


__all__ = ["render", "render_analyze_workspace"]
