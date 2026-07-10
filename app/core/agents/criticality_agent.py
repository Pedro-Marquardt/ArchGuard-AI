"""CriticalityAgent — qualitative adjustment on top of deterministic rubric."""
from __future__ import annotations

from typing import Any, Optional

from loguru import logger
from pydantic import BaseModel, Field

from ...config import agents_enabled
from ...llm.base import LLMProvider
from ..schemas import ArchitectureComponent, DetectionFusionMeta, StrideVulnerability
from .base import invoke_structured_or_json

CRITICALITY_SYSTEM = """You are a STRIDE threat-modeling quality auditor.
You receive pre-computed numeric sub-scores (0-1). Do NOT recalculate them.
Return qualitative_adjustment between -1.5 and +1.5 and explanation in Brazilian Portuguese.
If detection_quality_score < 0.5 OR rag_quality_score < 0.5, set confidence_in_analysis to low and add a warning.
If stride_coverage_score < 0.4, mention sparse STRIDE coverage in rubric_explanation."""


class CriticalityAgentOutput(BaseModel):
    qualitative_adjustment: float = Field(default=0.0, ge=-1.5, le=1.5)
    confidence_in_analysis: str = "medium"
    rubric_explanation: str = ""
    critical_findings_refined: list[str] = Field(default_factory=list)
    priority_actions_refined: list[str] = Field(default_factory=list)
    analysis_warnings: list[str] = Field(default_factory=list)


def run_criticality_agent(
    provider: LLMProvider,
    *,
    components: list[ArchitectureComponent],
    vulns: list[StrideVulnerability],
    sub_scores: dict[str, float],
    stride_llm_score: float,
    fusion: Optional[DetectionFusionMeta],
    rag_meta: dict[str, Any],
    diagram_hint: str = "",
) -> CriticalityAgentOutput:
    if not agents_enabled():
        warnings = []
        if sub_scores.get("detection_quality", 1.0) < 0.5:
            warnings.append("Detecção com baixa qualidade — interpretar achados com cautela.")
        if sub_scores.get("rag_quality", 1.0) < 0.5:
            warnings.append("Contexto RAG fraco — validar contramedidas com fontes externas.")
        if sub_scores.get("stride_coverage", 1.0) < 0.4:
            warnings.append("Cobertura STRIDE baixa — ameaças podem estar incompletas.")
        return CriticalityAgentOutput(
            qualitative_adjustment=0.0,
            confidence_in_analysis='low' if warnings else 'medium',
            rubric_explanation='Rubrica determinística (agentes desabilitados).',
            analysis_warnings=warnings,
        )

    vuln_lines = [f"- [{v.severity.value}] {v.title} ({v.category.value})" for v in vulns[:12]]
    prompt = (
        f"Diagram: {diagram_hint}\n"
        f"Sub-scores: {sub_scores}\n"
        f"STRIDE LLM preliminary score: {stride_llm_score}\n"
        f"Detection fusion: {fusion.model_dump() if fusion else {}}\n"
        f"RAG meta: avg_relevance={rag_meta.get('avg_relevance')}, chunks={rag_meta.get('chunks_in_prompt')}\n"
        f"Vulnerabilities:\n" + "\n".join(vuln_lines)
    )
    try:
        return invoke_structured_or_json(
            provider, CRITICALITY_SYSTEM, prompt, CriticalityAgentOutput, temperature=0.1, max_tokens=2048
        )
    except Exception as exc:
        logger.warning(f"CriticalityAgent failed ({exc!r}); using neutral adjustment.")
        warnings = []
        if sub_scores.get("detection_quality", 1.0) < 0.5:
            warnings.append("Detecção com baixa qualidade — interpretar achados com cautela.")
        if sub_scores.get("rag_quality", 1.0) < 0.5:
            warnings.append("Contexto RAG fraco — validar contramedidas com fontes externas.")
        if sub_scores.get("stride_coverage", 1.0) < 0.4:
            warnings.append("Cobertura STRIDE baixa — ameaças podem estar incompletas.")
        return CriticalityAgentOutput(
            qualitative_adjustment=0.0,
            confidence_in_analysis="low" if warnings else "medium",
            rubric_explanation="Avaliação automática (agente indisponível).",
            analysis_warnings=warnings,
        )
