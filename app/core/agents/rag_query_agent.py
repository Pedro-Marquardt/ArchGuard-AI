"""LangChain agent for RAG query planning."""
from __future__ import annotations

from loguru import logger

from ...llm.base import LLMProvider
from ..pipeline_trace import RagQuerySpec
from ..prompts import STRIDE_DFD_APPLICABILITY, build_rag_queries
from ..schemas import ArchitectureComponent, ComponentType, RagQueryPlan
from .base import invoke_structured_or_json

RAG_QUERY_SYSTEM = """You plan STRIDE-focused RAG search queries for an architecture threat model.
Return structured output with 3-8 labeled queries.
Labels MUST use this format:
- global
- per_type:actor | per_type:gateway | per_type:compute | per_type:database | per_type:storage | per_type:message_bus
- trust_boundary (optional)
Write rationale in Brazilian Portuguese. Query text may be English or Portuguese."""


def _components_summary(components: list[ArchitectureComponent]) -> str:
    lines = []
    for c in components[:20]:
        lines.append(
            f"- {c.name} ({c.type.value}) conf={c.confidence:.2f} source={c.source.value}"
        )
    return "\n".join(lines) or "(none)"


def _component_types_present(components: list[ArchitectureComponent]) -> set[str]:
    return {
        c.type.value
        for c in components
        if c.type != ComponentType.UNKNOWN
    }


def _normalize_agent_queries(
    agent_specs: list[RagQuerySpec],
    fallback: list[RagQuerySpec],
    comp_types: set[str],
) -> tuple[list[RagQuerySpec], str]:
    """Ensure per_type:* coverage; fall back when the agent returns generic labels."""
    if not any(s.label.startswith("per_type:") for s in agent_specs):
        return fallback, "normalized: agent labels lacked per_type — using build_rag_queries fallback"

    covered = {
        s.label.split(":", 1)[1]
        for s in agent_specs
        if s.label.startswith("per_type:")
    }
    missing = comp_types - covered
    if not missing:
        return agent_specs, ""

    fallback_by_type = {
        s.label.split(":", 1)[1]: s
        for s in fallback
        if s.label.startswith("per_type:")
    }
    merged = list(agent_specs)
    for comp_type in sorted(missing):
        extra = fallback_by_type.get(comp_type)
        if extra:
            merged.append(extra)
    if not any(s.label == "global" for s in merged):
        global_q = next((s for s in fallback if s.label == "global"), None)
        if global_q:
            merged.insert(0, global_q)
    return merged, f"normalized: added per_type queries for {sorted(missing)}"


def run_rag_query_agent(
    provider: LLMProvider,
    components: list[ArchitectureComponent],
    *,
    diagram_hint: str = "",
) -> tuple[list[RagQuerySpec], str]:
    comp_dicts = [c.model_dump() for c in components]
    fallback = build_rag_queries(comp_dicts)
    comp_types = _component_types_present(components)
    prompt = (
        f"Diagram hint: {diagram_hint}\n"
        f"Components:\n{_components_summary(components)}\n\n"
        f"STRIDE applicability cheat sheet:\n{STRIDE_DFD_APPLICABILITY}\n\n"
        "Plan queries to retrieve threat-modeling context for these components."
    )
    try:
        plan: RagQueryPlan = invoke_structured_or_json(
            provider, RAG_QUERY_SYSTEM, prompt, RagQueryPlan, temperature=0.1, max_tokens=2048
        )
        if not plan.queries:
            return fallback, plan.rationale or "fallback: empty agent plan"
        specs = [RagQuerySpec(label=q.label, text=q.text) for q in plan.queries]
        normalized, norm_note = _normalize_agent_queries(specs, fallback, comp_types)
        rationale = plan.rationale or ""
        if norm_note:
            rationale = f"{rationale} {norm_note}".strip()
        return normalized, rationale
    except Exception as exc:
        logger.warning(f"RagQueryAgent failed ({exc!r}); using build_rag_queries fallback.")
        return fallback, f"fallback: {exc!r}"
