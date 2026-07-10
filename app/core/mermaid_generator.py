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
from dataclasses import dataclass
from typing import Literal, Optional, Sequence, Union

from .schemas import (
    ArchitectureComponent,
    ComponentType,
    StrideCategory,
    StrideReport,
    StrideVulnerability,
    TrustBoundary,
)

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
    """Sanitize text for Mermaid node/subgraph labels (v10+ strict parser)."""
    cleaned = (text or "").replace('"', "'").replace("\n", " ").strip()
    cleaned = cleaned.replace("#", "").replace(";", ",")
    return cleaned


def _build_lookup(components: Sequence[ArchitectureComponent]) -> dict[str, ArchitectureComponent]:
    """Lookup by both id and name, so flows/connected_to may reference either."""
    lookup: dict[str, ArchitectureComponent] = {}
    for comp in components:
        lookup[comp.id] = comp
        lookup.setdefault(comp.name, comp)
    return lookup


EdgeStyle = Literal["solid", "dotted"]


def _normalize_flow(flow: FlowLike) -> tuple[str, str, str, EdgeStyle]:
    style: EdgeStyle = "solid"
    if isinstance(flow, dict):
        source = flow.get("from_id") or flow.get("from") or flow.get("source") or ""
        target = flow.get("to_id") or flow.get("to") or flow.get("target") or ""
        label = flow.get("label") or flow.get("description") or ""
        raw_style = flow.get("style") or flow.get("edge_style") or "solid"
        style = "dotted" if raw_style == "dotted" else "solid"
    else:
        source = flow[0] if len(flow) > 0 else ""
        target = flow[1] if len(flow) > 1 else ""
        label = flow[2] if len(flow) > 2 else ""
        if len(flow) > 3 and flow[3] == "dotted":
            style = "dotted"
    return source, target, label, style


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
    node_id = _safe_node_id(comp.id)
    label = _escape_label(comp.name)
    if comp.type == ComponentType.MESSAGE_BUS:
        safe = label.replace("/", " ")
        return f"{node_id}[/{safe}/]"
    open_s, close_s = _SHAPE_BY_TYPE.get(comp.type, ("[", "]"))
    return f'{node_id}{open_s}"{label}"{close_s}'


def _render_edges(
    components: list[ArchitectureComponent],
    lookup: dict[str, ArchitectureComponent],
    flows: Optional[list[FlowLike]],
) -> list[str]:
    lines: list[str] = []
    seen_edges: set[tuple[str, str]] = set()

    def add_edge(
        source_ref: str,
        target_ref: str,
        label: str = "",
        *,
        style: EdgeStyle = "solid",
    ) -> None:
        source = lookup.get(source_ref)
        target = lookup.get(target_ref)
        if source is None or target is None or source.id == target.id:
            return  # unresolvable or self-loop reference; skip silently rather than error
        edge = (source.id, target.id)
        if edge in seen_edges:
            return
        seen_edges.add(edge)
        src_id, dst_id = _safe_node_id(source.id), _safe_node_id(target.id)
        arrow = "-.->" if style == "dotted" else "-->"
        if label:
            lines.append(f'    {src_id} {arrow}|"{_escape_label(label)}"| {dst_id}')
        else:
            lines.append(f"    {src_id} {arrow} {dst_id}")

    if flows:
        for flow in flows:
            source_ref, target_ref, label, style = _normalize_flow(flow)
            add_edge(source_ref, target_ref, label, style=style)
    else:
        for comp in components:
            for target_ref in comp.connected_to:
                add_edge(comp.id, target_ref)

    return lines


# ---------------------------------------------------------------------------
# Hardened DFD — mitigation nodes inferred from STRIDE countermeasures (LLM)
# ---------------------------------------------------------------------------

Placement = Literal["inline_before", "adjacent", "global_sink"]

_INLINE_ORDER = ("waf", "fw", "ratelimit", "auth", "idps")


@dataclass(frozen=True)
class _MitigationRule:
    key: str
    pattern: re.Pattern[str]
    component_type: ComponentType
    label: str
    placement: Placement
    edge_label: str = ""


_MITIGATION_RULES: tuple[_MitigationRule, ...] = (
    _MitigationRule(
        "waf",
        re.compile(
            r"\bwaf\b|web application firewall|application firewall|"
            r"aplica[cç][aã]o web|firewall de aplica",
            re.I,
        ),
        ComponentType.GATEWAY,
        "WAF",
        "inline_before",
    ),
    _MitigationRule(
        "fw",
        re.compile(r"firewall|ngfw|next.?gen firewall|perimeter|corta.?fogo|filtragem de rede", re.I),
        ComponentType.GATEWAY,
        "Firewall",
        "inline_before",
    ),
    _MitigationRule(
        "ratelimit",
        re.compile(
            r"rate.?limit|throttl|quota|api gateway protection|"
            r"limite de taxa|limita[cç][aã]o de taxa|anti.?ddos",
            re.I,
        ),
        ComponentType.GATEWAY,
        "Rate Limiting",
        "inline_before",
    ),
    _MitigationRule(
        "auth",
        re.compile(
            r"\bmfa\b|multi.?factor|autentica|authentication|oauth|sso|\biam\b|"
            r"identity provider|dois fatores|2fa|controle de acesso",
            re.I,
        ),
        ComponentType.COMPUTE,
        "Autenticação / MFA",
        "inline_before",
    ),
    _MitigationRule(
        "idps",
        re.compile(
            r"\bidps\b|intrusion detection|ips\b|threat detection|"
            r"detec[cç][aã]o de intrus|preven[cç][aã]o de intrus",
            re.I,
        ),
        ComponentType.GATEWAY,
        "IDPS",
        "inline_before",
    ),
    _MitigationRule(
        "kms",
        re.compile(
            r"\bkms\b|criptograf|encrypt|tls|https|cmk|key management|"
            r"gerenciamento de chaves|chave(s)? de criptografia|em repouso",
            re.I,
        ),
        ComponentType.COMPUTE,
        "KMS / Criptografia",
        "adjacent",
        "at rest",
    ),
    _MitigationRule(
        "siem",
        re.compile(
            r"\bsiem\b|monitor|logging|auditor|cloudwatch|sentinel|splunk|"
            r"monitoramento|centralizado|alertas",
            re.I,
        ),
        ComponentType.COMPUTE,
        "SIEM / Monitoramento",
        "global_sink",
        "logs",
    ),
)

_RULE_BY_KEY: dict[str, _MitigationRule] = {rule.key: rule for rule in _MITIGATION_RULES}

# When countermeasure text is generic (pt-BR fillers) or misses English keywords,
# still insert a sensible control from STRIDE category + component type.
_CATEGORY_FALLBACK_KEYS: dict[tuple[StrideCategory, ComponentType], str] = {
    (StrideCategory.SPOOFING, ComponentType.GATEWAY): "waf",
    (StrideCategory.SPOOFING, ComponentType.ACTOR): "auth",
    (StrideCategory.SPOOFING, ComponentType.COMPUTE): "auth",
    (StrideCategory.TAMPERING, ComponentType.GATEWAY): "waf",
    (StrideCategory.TAMPERING, ComponentType.DATABASE): "kms",
    (StrideCategory.TAMPERING, ComponentType.STORAGE): "kms",
    (StrideCategory.INFORMATION_DISCLOSURE, ComponentType.DATABASE): "kms",
    (StrideCategory.INFORMATION_DISCLOSURE, ComponentType.STORAGE): "kms",
    (StrideCategory.DENIAL_OF_SERVICE, ComponentType.GATEWAY): "ratelimit",
    (StrideCategory.DENIAL_OF_SERVICE, ComponentType.COMPUTE): "ratelimit",
    (StrideCategory.ELEVATION_OF_PRIVILEGE, ComponentType.COMPUTE): "auth",
    (StrideCategory.REPUDIATION, ComponentType.GATEWAY): "siem",
    (StrideCategory.REPUDIATION, ComponentType.COMPUTE): "siem",
}


def _mitigation_node_id(rule_key: str, target_id: str) -> str:
    safe = re.sub(r"[^a-zA-Z0-9_]", "_", target_id)
    return f"mit_{rule_key}_{safe}"


def _global_mitigation_id(rule_key: str) -> str:
    return f"mit_{rule_key}_global"


def _countermeasures_blob(vuln: StrideVulnerability) -> str:
    return " ".join(vuln.countermeasures)


def _infer_mitigations(
    vulnerabilities: Sequence[StrideVulnerability],
    component_by_id: dict[str, ArchitectureComponent],
) -> dict[tuple[str, str], _MitigationRule]:
    """Map (rule_key, target_component_id) -> rule for deduplicated mitigations."""
    applicable: dict[str, frozenset[ComponentType]] = {
        "waf": frozenset({ComponentType.GATEWAY}),
        "fw": frozenset({ComponentType.GATEWAY}),
        "ratelimit": frozenset({ComponentType.GATEWAY}),
        "idps": frozenset({ComponentType.GATEWAY}),
        "auth": frozenset({ComponentType.GATEWAY, ComponentType.COMPUTE, ComponentType.ACTOR}),
        "kms": frozenset({ComponentType.DATABASE, ComponentType.STORAGE, ComponentType.COMPUTE}),
    }
    found: dict[tuple[str, str], _MitigationRule] = {}

    def _slot_for(rule: _MitigationRule, target_key: str) -> tuple[str, str]:
        if rule.key == "siem":
            return rule.key, _global_mitigation_id(rule.key)
        return rule.key, target_key

    def _try_add(rule: _MitigationRule, target_key: str) -> None:
        if rule.key != "siem":
            target = component_by_id.get(target_key)
            if target is None:
                return
            allowed = applicable.get(rule.key)
            if allowed is not None and target.type not in allowed:
                return
        slot = _slot_for(rule, target_key)
        found.setdefault(slot, rule)

    def _effective_target_id(vuln: StrideVulnerability, target: ArchitectureComponent) -> str:
        """Route controls to the right hop (e.g. actor threats -> edge gateway)."""
        if vuln.category == StrideCategory.SPOOFING and target.type == ComponentType.ACTOR:
            gateway = next(
                (c for c in component_by_id.values() if c.type == ComponentType.GATEWAY),
                None,
            )
            if gateway is not None:
                return gateway.id
        return target.id

    for vuln in vulnerabilities:
        target = component_by_id.get(vuln.affected_component_id)
        if target is None:
            continue
        effective_id = _effective_target_id(vuln, target)
        text = _countermeasures_blob(vuln)
        matched_any = False
        for rule in _MITIGATION_RULES:
            if rule.pattern.search(text):
                _try_add(rule, effective_id)
                matched_any = True
        if not matched_any:
            fallback_key = _CATEGORY_FALLBACK_KEYS.get((vuln.category, target.type))
            if fallback_key:
                _try_add(_RULE_BY_KEY[fallback_key], effective_id)
    return found


def _edges_from_flows(
    components: Sequence[ArchitectureComponent],
    flows: Optional[list[FlowLike]],
) -> list[tuple[str, str, str, EdgeStyle]]:
    if not flows:
        return []
    lookup = _build_lookup(components)
    edges: list[tuple[str, str, str, EdgeStyle]] = []
    seen: set[tuple[str, str]] = set()
    for flow in flows:
        source_ref, target_ref, label, style = _normalize_flow(flow)
        source = lookup.get(source_ref)
        target = lookup.get(target_ref)
        if source is None or target is None or source.id == target.id:
            continue
        key = (source.id, target.id)
        if key in seen:
            continue
        seen.add(key)
        edges.append((source.id, target.id, label, style))
    return edges


def _base_edges(components: Sequence[ArchitectureComponent]) -> list[tuple[str, str, str, EdgeStyle]]:
    lookup = _build_lookup(components)
    edges: list[tuple[str, str, str, EdgeStyle]] = []
    seen: set[tuple[str, str]] = set()
    for comp in components:
        for target_ref in comp.connected_to:
            source = lookup.get(comp.id)
            target = lookup.get(target_ref)
            if source is None or target is None or source.id == target.id:
                continue
            key = (source.id, target.id)
            if key in seen:
                continue
            seen.add(key)
            edges.append((source.id, target.id, "", "solid"))
    return edges


def _insert_inline_mitigations(
    edges: list[tuple[str, str, str, EdgeStyle]],
    target_id: str,
    mit_ids: list[str],
) -> None:
    """Rewrite incoming edges to *target_id* so traffic passes through *mit_ids* in order."""
    if not mit_ids:
        return
    incoming = [(i, e) for i, e in enumerate(edges) if e[1] == target_id]
    for idx, (src, _tgt, label, style) in reversed(incoming):
        edges.pop(idx)
        prev = src
        for mit_id in mit_ids:
            edges.append((prev, mit_id, "", "solid"))
            prev = mit_id
        edges.append((prev, target_id, label, style))


def _build_hardened_flows(
    components: Sequence[ArchitectureComponent],
    mitigations: dict[tuple[str, str], _MitigationRule],
    flows: Optional[list[FlowLike]] = None,
) -> list[dict[str, str]]:
    edges = _edges_from_flows(components, flows)
    if not edges:
        edges = _base_edges(components)

    inline_by_target: dict[str, list[str]] = {}
    for (rule_key, target_key), rule in mitigations.items():
        if rule.placement != "inline_before":
            continue
        if target_key.startswith("mit_"):
            continue
        mit_id = _mitigation_node_id(rule_key, target_key)
        inline_by_target.setdefault(target_key, []).append((rule_key, mit_id))

    for target_id, items in inline_by_target.items():
        ordered = sorted(items, key=lambda x: _INLINE_ORDER.index(x[0]) if x[0] in _INLINE_ORDER else 99)
        _insert_inline_mitigations(edges, target_id, [mit_id for _, mit_id in ordered])

    flows: list[dict[str, str]] = [
        {"from_id": src, "to_id": tgt, "label": label, "style": style}
        for src, tgt, label, style in edges
    ]

    for (rule_key, target_key), rule in mitigations.items():
        if rule.placement == "adjacent":
            mit_id = _mitigation_node_id(rule_key, target_key)
            flows.append(
                {
                    "from_id": mit_id,
                    "to_id": target_key,
                    "label": rule.edge_label,
                    "style": "dotted",
                }
            )
        elif rule.placement == "global_sink":
            mit_id = _global_mitigation_id(rule_key)
            for comp in components:
                if comp.type in (ComponentType.COMPUTE, ComponentType.GATEWAY):
                    flows.append(
                        {
                            "from_id": comp.id,
                            "to_id": mit_id,
                            "label": rule.edge_label,
                            "style": "dotted",
                        }
                    )

    return flows


def _mitigation_components(
    mitigations: dict[tuple[str, str], _MitigationRule],
) -> list[ArchitectureComponent]:
    nodes: list[ArchitectureComponent] = []
    for (rule_key, target_key), rule in mitigations.items():
        if rule.placement == "global_sink":
            node_id = _global_mitigation_id(rule_key)
        else:
            node_id = _mitigation_node_id(rule_key, target_key)
        nodes.append(
            ArchitectureComponent(
                id=node_id,
                name=rule.label,
                type=rule.component_type,
                description="Contramedida sugerida pela análise STRIDE",
                trust_level="security-control",
            )
        )
    return nodes


def generate_hardened_mermaid_dfd(report: StrideReport) -> str:
    """Build a hardened Mermaid DFD from STRIDE countermeasures (no extra LLM call).

    Original components and trust boundaries are preserved; mitigation nodes
    (WAF, MFA, KMS, SIEM, etc.) are inferred from countermeasure text via
    keyword rules and inserted into the data-flow graph.
    """
    if not report.components:
        return generate_mermaid_dfd([], report.trust_boundaries)

    comp_by_id = {c.id: c for c in report.components}
    mitigations = _infer_mitigations(report.vulnerabilities, comp_by_id)
    mit_nodes = _mitigation_components(mitigations)
    all_components = list(report.components) + mit_nodes

    boundaries = list(report.trust_boundaries)
    inline_mit_ids = [
        _mitigation_node_id(rule_key, target_key)
        for (rule_key, target_key), rule in mitigations.items()
        if rule.placement == "inline_before" and not target_key.startswith("mit_")
    ]
    if inline_mit_ids:
        boundaries.append(
            TrustBoundary(
                id="tb-mitigation-layer",
                name="Camada de Proteção — contramedidas",
                boundary_type="dmz",
                components_inside=inline_mit_ids,
            )
        )

    flows = _build_hardened_flows(report.components, mitigations, flows=report.data_flows or None)
    diagram = generate_mermaid_dfd(all_components, boundaries, flows)

    if mit_nodes:
        mit_ids = ",".join(_safe_node_id(n.id) for n in mit_nodes)
        diagram += (
            "\n    classDef mitigation fill:#e8f5e9,stroke:#2e7d32,stroke-width:2px;"
            f"\n    class {mit_ids} mitigation;"
        )
    return diagram




_MERMAID_FENCE_RE = re.compile(r"```(?:mermaid)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)


def normalize_mermaid_source(raw: str) -> str:
    """Strip fences/JSON wrappers and normalize newlines for streamlit-mermaid."""
    text = (raw or "").strip()
    if not text:
        return 'graph LR\n    empty["Diagrama vazio"]'

    if text.startswith("{"):
        try:
            import json
            parsed = json.loads(text)
            if isinstance(parsed, dict) and parsed.get("mermaid"):
                text = str(parsed["mermaid"])
        except json.JSONDecodeError:
            pass

    fence = _MERMAID_FENCE_RE.search(text)
    if fence:
        text = fence.group(1).strip()

    text = text.replace("\\n", "\n")
    lines = [ln.rstrip() for ln in text.splitlines()]
    # drop empty leading lines
    while lines and not lines[0].strip():
        lines.pop(0)
    if not lines:
        return 'graph LR\n    empty["Diagrama vazio"]'

    if not lines[0].lower().startswith("graph "):
        # find first graph line if LLM prefixed prose
        for i, ln in enumerate(lines):
            if ln.strip().lower().startswith("graph "):
                lines = lines[i:]
                break

    return "\n".join(lines).strip()


def is_valid_mermaid_dfd(diagram: str) -> bool:
    """Heuristic validation before handing to streamlit-mermaid."""
    text = normalize_mermaid_source(diagram)
    lower = text.lower()
    if not lower.startswith("graph "):
        return False
    if "-->" not in text and "-.->" not in text and "[" not in text:
        return False
    if text.count('"') % 2 != 0:
        return False
    return True


__all__ = ["generate_mermaid_dfd", "generate_hardened_mermaid_dfd", "normalize_mermaid_source", "is_valid_mermaid_dfd"]
