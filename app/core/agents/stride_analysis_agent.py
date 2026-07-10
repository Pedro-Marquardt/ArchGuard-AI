"""LangChain wrapper for STRIDE analysis LLM call."""
from __future__ import annotations

from typing import Any

from loguru import logger
from pydantic import BaseModel, Field

from ...config import agents_enabled
from ...llm.base import LLMProvider
from ..prompts import STRIDE_ANALYSIS_SYSTEM_PROMPT, build_stride_analysis_prompt
from ..schemas import ArchitectureComponent
from .base import invoke_structured_or_json


class StrideLLMResponse(BaseModel):
    diagram_summary: str = ""
    executive_summary: str = ""
    overall_risk_score: float = 0.0
    critical_findings: list[str] = Field(default_factory=list)
    priority_actions: list[str] = Field(default_factory=list)
    trust_boundaries: list[dict[str, Any]] = Field(default_factory=list)
    vulnerabilities: list[dict[str, Any]] = Field(default_factory=list)
    component_enrichment: list[dict[str, Any]] = Field(default_factory=list)
    data_flows: list[dict[str, Any]] = Field(default_factory=list)


def run_stride_analysis_agent(
    provider: LLMProvider,
    components: list[ArchitectureComponent],
    rag_context: list[str],
    *,
    diagram_hint: str = "",
    max_tokens: int = 8192,
) -> dict:
    from ..stride_engine import _run_stride_analysis

    if not agents_enabled():
        return _run_stride_analysis(components, rag_context, provider, diagram_hint)

    comp_dicts = [c.model_dump() for c in components]
    prompt = build_stride_analysis_prompt(comp_dicts, rag_context, diagram_summary_hint=diagram_hint)
    try:
        result = invoke_structured_or_json(
            provider,
            STRIDE_ANALYSIS_SYSTEM_PROMPT,
            prompt,
            StrideLLMResponse,
            temperature=0.2,
            max_tokens=max_tokens,
        )
        return result.model_dump()
    except Exception as exc:
        logger.warning(f"StrideAnalysisAgent failed ({exc!r}); using legacy _run_stride_analysis.")
        return _run_stride_analysis(components, rag_context, provider, diagram_hint)
