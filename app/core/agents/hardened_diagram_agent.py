"""Hardened Mermaid diagram via LangChain structured output."""
from __future__ import annotations

from loguru import logger

from ...llm.base import LLMProvider
from ..mermaid_generator import generate_hardened_mermaid_dfd, is_valid_mermaid_dfd, normalize_mermaid_source
from ..schemas import HardenedDiagramSpec, StrideReport
from .base import invoke_structured_or_json

HARDENED_SYSTEM = """You produce hardened architecture Mermaid DFD diagrams (graph LR syntax).
Apply STRIDE countermeasures as new nodes or dashed mitigation edges.
Return valid Mermaid v10 without markdown fences."""


def run_hardened_diagram_agent(report: StrideReport, provider: LLMProvider) -> HardenedDiagramSpec:
    fallback_mermaid = normalize_mermaid_source(generate_hardened_mermaid_dfd(report))
    vuln_summary = "\n".join(
        f"- {v.title}: {', '.join(v.countermeasures[:2])}" for v in report.vulnerabilities[:15]
    )
    prompt = (
        f"Components: {[c.name + '(' + c.type.value + ')' for c in report.components]}\n"
        f"Data flows: {report.data_flows}\n"
        f"Countermeasures:\n{vuln_summary}\n"
        f"Base mermaid for reference:\n{report.mermaid_diagram[:2000]}"
    )
    try:
        spec = invoke_structured_or_json(
            provider, HARDENED_SYSTEM, prompt, HardenedDiagramSpec, temperature=0.2, max_tokens=4096
        )
        candidate = normalize_mermaid_source(spec.mermaid)
        if is_valid_mermaid_dfd(candidate):
            return HardenedDiagramSpec(mermaid=candidate, mitigation_nodes=spec.mitigation_nodes, rationale=spec.rationale)
    except Exception as exc:
        logger.warning(f"HardenedDiagramAgent failed ({exc!r}); using keyword fallback.")
    return HardenedDiagramSpec(
        mermaid=fallback_mermaid,
        mitigation_nodes=[],
        rationale="Geração determinística (fallback).",
    )
