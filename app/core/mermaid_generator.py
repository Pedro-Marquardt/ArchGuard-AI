"""Generate a Mermaid.js flowchart (DFD-style) from detected architecture components.

Generalizes `docs/workflow.md`'s reference `generate_mermaid_code()` (which made a
dedicated OpenAI call just to invent node/edge syntax) into a pure, provider-agnostic
function: by the time this is called, the STRIDE analysis LLM call has already
produced trust boundaries and inferred data flows (see app/core/prompts.py's
`STRIDE_ANALYSIS_SYSTEM_PROMPT` "data_flows" field), so no extra LLM round-trip
is needed just to draw the diagram.
"""
from __future__ import annotations

import re
from typing import Optional, Sequence, Union

from .schemas import ArchitectureComponent, ComponentType, TrustBoundary

# Mermaid node shape (open, close) delimiters per component type, chosen to
# mirror classic DFD conventions: rounded stadium for external entities,
# hexagon for gateways/boundary processes, rectangle for compute processes,
# cylinder for data stores, parallelogram for message-bus/data-flow conduits.
_SHAPE_BY_TYPE: dict[ComponentType, tuple[str, str]] = {
    ComponentType.ACTOR: ("([", "])"),
    ComponentType.GATEWAY: ("{{", "}}"),
    ComponentType.COMPUTE: ("[", "]"),
    ComponentType.DATABASE: ("[(", ")]"),
    ComponentType.STORAGE: ("[(", ")]"),
    ComponentType.MESSAGE_BUS: ("[/", "/]"),
    ComponentType.UNKNOWN: ("[", "]"),
}

# A flow can be given as a (source, target) / (source, target, label) tuple,
# or as a dict with from_id/to_id(+label) or from/to(+label) keys.
FlowLike = Union[tuple, dict]


def _safe_node_id(raw_id: str) -> str:
    """Mermaid node ids must be alphanumeric/underscore; sanitize freely-formed ids."""
    sanitized = re.sub(r"[^a-zA-Z0-9_]", "_", raw_id)
    # Mermaid node ids can't start with a digit-only token in some renderers; prefix defensively.
    return f"n_{sanitized}"


def _escape_label(text: str) -> str:
    return (text or "").replace('"', "'").replace("\n", " ").strip()


def _build_lookup(components: Sequence[ArchitectureComponent]) -> dict[str, ArchitectureComponent]:
    """Lookup by both id and name, so flows/connected_to may reference either."""
    lookup: dict[str, ArchitectureComponent] = {}
    for comp in components:
        lookup[comp.id] = comp
        lookup.setdefault(comp.name, comp)
    return lookup


def _normalize_flow(flow: FlowLike) -> tuple[str, str, str]:
    if isinstance(flow, dict):
        source = flow.get("from_id") or flow.get("from") or flow.get("source") or ""
        target = flow.get("to_id") or flow.get("to") or flow.get("target") or ""
        label = flow.get("label") or flow.get("description") or ""
    else:
        source = flow[0] if len(flow) > 0 else ""
        target = flow[1] if len(flow) > 1 else ""
        label = flow[2] if len(flow) > 2 else ""
    return source, target, label


def generate_mermaid_dfd(
    components: list[ArchitectureComponent],
    trust_boundaries: Optional[list[TrustBoundary]] = None,
    flows: Optional[list[FlowLike]] = None,
) -> str:
    """Build a `graph LR` Mermaid flowchart from components, trust boundaries and flows.

    Args:
        components: detected/enriched architecture components.
        trust_boundaries: optional; rendered as `subgraph` blocks wrapping their
            member components. Components not listed in any boundary render
            at the top level.
        flows: optional explicit list of edges (source, target[, label]) or
            dicts with from_id/to_id(+label). If omitted, edges are derived
            from each component's own `connected_to` list.

    Returns:
        A Mermaid `graph LR` definition string (no ```mermaid fences).
    """
    if not components:
        return 'graph LR\n    empty["Nenhum componente detectado"]'

    lookup = _build_lookup(components)
    lines = ["graph LR"]

    boundaries = trust_boundaries or []
    componentized_ids: set[str] = set()
    for boundary in boundaries:
        members = [lookup[ref] for ref in boundary.components_inside if ref in lookup]
        if not members:
            continue
        subgraph_id = _safe_node_id(boundary.id)
        lines.append(f'    subgraph {subgraph_id} ["{_escape_label(boundary.name)}"]')
        for comp in members:
            lines.append(f"        {_render_node(comp)}")
            componentized_ids.add(comp.id)
        lines.append("    end")

    # Components not inside any trust boundary render at the top level.
    for comp in components:
        if comp.id not in componentized_ids:
            lines.append(f"    {_render_node(comp)}")

    lines.extend(_render_edges(components, lookup, flows))
    return "\n".join(lines)


def _render_node(comp: ArchitectureComponent) -> str:
    open_s, close_s = _SHAPE_BY_TYPE.get(comp.type, ("[", "]"))
    node_id = _safe_node_id(comp.id)
    label = _escape_label(comp.name)
    return f'{node_id}{open_s}"{label}"{close_s}'


def _render_edges(
    components: list[ArchitectureComponent],
    lookup: dict[str, ArchitectureComponent],
    flows: Optional[list[FlowLike]],
) -> list[str]:
    lines: list[str] = []
    seen_edges: set[tuple[str, str]] = set()

    def add_edge(source_ref: str, target_ref: str, label: str = "") -> None:
        source = lookup.get(source_ref)
        target = lookup.get(target_ref)
        if source is None or target is None or source.id == target.id:
            return  # unresolvable or self-loop reference; skip silently rather than error
        edge = (source.id, target.id)
        if edge in seen_edges:
            return
        seen_edges.add(edge)
        src_id, dst_id = _safe_node_id(source.id), _safe_node_id(target.id)
        if label:
            lines.append(f'    {src_id} -->|"{_escape_label(label)}"| {dst_id}')
        else:
            lines.append(f"    {src_id} --> {dst_id}")

    if flows:
        for flow in flows:
            source_ref, target_ref, label = _normalize_flow(flow)
            add_edge(source_ref, target_ref, label)
    else:
        for comp in components:
            for target_ref in comp.connected_to:
                add_edge(comp.id, target_ref)

    return lines


__all__ = ["generate_mermaid_dfd"]
