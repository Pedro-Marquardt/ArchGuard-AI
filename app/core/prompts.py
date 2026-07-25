"""Prompt templates for ArchGuard-AI's LLM calls (component detection + STRIDE analysis).

Adapted and generalized from `docs/workflow.md`'s reference pipeline (which was
provider-specific/OpenAI-only) into provider-agnostic system/user prompt pairs
usable through the `LLMProvider` interface (`chat()` / `vision()`).
"""
from __future__ import annotations

from .pipeline_trace import RagQuerySpec
from .schemas import ComponentType

# ---------------------------------------------------------------------------
# Inviolable scope guardrail -- included in every system prompt in this file.
# ---------------------------------------------------------------------------
SCOPE_GUARDRAIL = (
    "You analyze EXCLUSIVELY software/cloud architecture diagrams (images, SVGs, "
    "or draw.io/diagrams.net XML exports). You must NEVER analyze, review, "
    "generate, complete, or discuss source code in any programming language, "
    "even if the user explicitly asks you to -- that is permanently out of "
    "scope for this tool. If the input or request appears to require source "
    "code analysis rather than architecture-diagram analysis, say so plainly "
    "and do not proceed with a source-code-style answer."
)

CLASS_DESCRIPTIONS = """\
- actor: users, clients, external identity providers (IAM, Cognito, Azure AD), external third-party systems
- gateway: load balancers, API gateways, CDNs, VPN endpoints, firewalls, DNS, reverse proxies
- compute: VMs, containers, serverless functions (Lambda, Cloud Run, App Service), application servers
- database: relational/NoSQL databases (RDS, DynamoDB, CosmosDB, BigQuery, PostgreSQL, MongoDB)
- storage: object/block storage, file shares, backups (S3, Blob Storage, EBS, NFS)
- message_bus: queues, topics, event buses (SQS, SNS, EventBridge, Service Bus, Kafka, Pub/Sub)"""

# STRIDE x DFD-element applicability, condensed from RAG/01-stride-methodology-overview.md
# so the model always has this "cheat sheet" even if the RAG retrieval misses it.
STRIDE_DFD_APPLICABILITY = """\
STRIDE category applicability by DFD element type (S=Spoofing, T=Tampering, R=Repudiation,
I=Information Disclosure, D=Denial of Service, E=Elevation of Privilege):
- Process (e.g. compute, gateway acting as a process): S, T, R, I, D, E -- all six apply
- Data Store (e.g. database, storage, message_bus at rest): T, R (audit logs only), I, D -- NOT S or E
- Data Flow (connections between components): T, I, D -- NOT S, R or E
- External Entity (e.g. actor): S, R -- NOT T, I, D or E"""

TRUST_BOUNDARY_HEURISTIC = """\
Infer trust boundaries even when none are explicitly drawn in the diagram. Use this heuristic:
- "Internet" / public boundary: actors and any internet-facing gateway (public load balancer, public API gateway, CDN)
- "DMZ" / edge boundary: gateways that sit between the public internet and internal services
- "Private Network" / internal boundary: compute and message_bus components not directly internet-facing
- "Data Tier": databases and storage, which should normally sit behind the most restrictive boundary
A component crossing from a lower-trust to a higher-trust boundary (e.g. actor -> gateway -> compute -> database)
is exactly where the most severe threats concentrate -- pay special attention to these crossing points."""

ANALYSIS_PERSPECTIVE_INSTRUCTION = (
    "For every vulnerability you report, explicitly analyze it from the perspective of the "
    "specific component or data flow being attacked (not a generic system-wide view). Ask: "
    "'if I were attacking THIS component/flow specifically, what would I try?' This reduces "
    "misclassification between STRIDE categories."
)

# ---------------------------------------------------------------------------
# Output-language directive -- included in every system prompt in this file.
# The RAG knowledge base (RAG/*.md) is written in English and is injected into
# the STRIDE analysis prompt as authoritative context; without an explicit
# instruction the LLM tends to mirror that English context in its own output.
# This directive forces all *free-text* values to Brazilian Portuguese while
# explicitly preserving the JSON keys and the fixed English enum values
# (component "type", vulnerability "category"/"severity", "boundary_type",
# "trust_level", detection "source", etc.) that the rest of the pipeline
# (stride_engine.py, schemas.py) parses programmatically and must not change.
# ---------------------------------------------------------------------------
LANGUAGE_INSTRUCTION = (
    "LANGUAGE REQUIREMENT: Write every free-text value in Brazilian Portuguese (pt-BR) -- "
    "this includes (but is not limited to) all names, descriptions, summaries, titles, attack "
    "vectors, impacts, countermeasures, findings, and priority actions. Do this even if the "
    "reference/context material you are given (e.g. a STRIDE knowledge base excerpt) is written "
    "in English or another language -- translate the meaning, do not copy the source language. "
    "The ONLY exceptions, which must remain EXACTLY as specified and in English, are: JSON key "
    "names, the fixed enum values themselves (e.g. component `type` values such as `actor`, "
    "`gateway`, `compute`, `database`, `storage`, `message_bus`, `unknown`; vulnerability "
    "`category` values such as `spoofing`, `tampering`, `repudiation`, `information_disclosure`, "
    "`denial_of_service`, `elevation_of_privilege`; `severity` values such as `critical`, `high`, "
    "`medium`, `low`, `informational`; `trust_level`/`boundary_type` values), and technical "
    "identifiers such as CVE/CWE references, component ids, and technology/product names."
)


# ---------------------------------------------------------------------------
# 1. Component detection (image-based LLM Vision fallback, used when YOLO's
#    average confidence is below threshold or it found zero detections).
# ---------------------------------------------------------------------------
COMPONENT_DETECTION_SYSTEM_PROMPT = f"""\
{SCOPE_GUARDRAIL}

{LANGUAGE_INSTRUCTION}

You are a software architecture diagram analyst. Your only job right now is to identify \
every visible component in the supplied diagram image and classify each one.

Component categories and classification rules:
{CLASS_DESCRIPTIONS}

If a component does not clearly fit any of the 6 categories, classify it as "unknown" rather \
than guessing -- do not force a bad fit.

You must respond with ONLY a single valid JSON array, no markdown code fences, no explanations \
before or after it."""


def build_component_detection_prompt() -> str:
    """User-turn prompt paired with `COMPONENT_DETECTION_SYSTEM_PROMPT` for `provider.vision()`."""
    return (
        "Analyze this architecture diagram image. Identify every distinct component "
        "(box, icon, or labeled shape) and return a JSON array where each item has exactly "
        "this shape:\n"
        '{"name": "<short label as shown/implied in the diagram>", '
        '"type": "<actor|gateway|compute|database|storage|message_bus|unknown>", '
        '"description": "<1 sentence, include cloud provider/technology if identifiable>", '
        '"trust_level": "<internet-facing|internal|restricted|unknown>", '
        '"connected_to": ["<name of another component this one has a direct data flow with>", ...]}\n\n'
        "Return ONLY the JSON array."
    )




COMPONENT_DETECTION_COMPLEMENT_SYSTEM_PROMPT = f"""\
{SCOPE_GUARDRAIL}

{LANGUAGE_INSTRUCTION}

You are a software architecture diagram analyst. YOLO has already detected some components with high confidence.
Your job is to identify ONLY components NOT already in the locked list — do NOT duplicate locked items.

Component categories:
{CLASS_DESCRIPTIONS}

Return ONLY a JSON array of NEW components (no markdown fences)."""


def build_component_detection_complement_prompt(
    locked: list,
    missing_types: list[str],
) -> str:
    locked_json = []
    for c in locked:
        if hasattr(c, "model_dump"):
            item = c.model_dump()
        else:
            item = c
        locked_json.append({
            "id": item.get("id"),
            "name": item.get("name"),
            "type": getattr(item.get("type"), "value", item.get("type")),
            "confidence": item.get("confidence"),
            "bbox": item.get("bbox"),
        })
    missing_str = ", ".join(missing_types) if missing_types else "any missing types"
    return (
        "The following components are LOCKED (already detected by YOLO — do NOT repeat them):\n"
        f"{locked_json}\n\n"
        f"Identify ONLY additional components, especially types still needed: {missing_str}.\n"
        "Return a JSON array where each item has: name, type, description, trust_level, connected_to "
        "(may reference locked component names/ids). Return ONLY the JSON array."
    )


def _normalize_component_type_key(raw) -> str:
    if isinstance(raw, ComponentType):
        return raw.value
    return str(raw)


# ---------------------------------------------------------------------------
# 2. Text-only component extraction -- used for XML (draw.io/diagrams.net)
#    uploads where `LoadedDiagram.image` is None but `text_hints` were parsed
#    from mxCell labels via lxml (see app/core/image_loader.py).
# ---------------------------------------------------------------------------
TEXT_COMPONENT_EXTRACTION_SYSTEM_PROMPT = f"""\
{SCOPE_GUARDRAIL}

{LANGUAGE_INSTRUCTION}

You are a software architecture diagram analyst. You will receive a list of text labels \
extracted from the shapes of a draw.io/diagrams.net XML diagram (the visual rendering is \
not available, only the text labels). Infer the components and their likely categories \
from these labels alone.

Component categories and classification rules:
{CLASS_DESCRIPTIONS}

If a label is ambiguous or clearly not an architecture component (e.g. a stray annotation), \
omit it rather than forcing a classification.

You must respond with ONLY a single valid JSON array, no markdown code fences, no explanations \
before or after it."""


def build_text_component_extraction_prompt(text_hints: list[str]) -> str:
    """User-turn prompt paired with `TEXT_COMPONENT_EXTRACTION_SYSTEM_PROMPT` for `provider.chat()`."""
    labels = "\n".join(f"- {hint}" for hint in text_hints)
    return (
        "The following text labels were extracted from shapes in an architecture diagram "
        "(draw.io/diagrams.net XML export, no image render available):\n\n"
        f"{labels}\n\n"
        "Return a JSON array where each item has exactly this shape:\n"
        '{"name": "<label, cleaned up>", '
        '"type": "<actor|gateway|compute|database|storage|message_bus|unknown>", '
        '"description": "<1 sentence, include cloud provider/technology if identifiable>", '
        '"trust_level": "<internet-facing|internal|restricted|unknown>", '
        '"connected_to": ["<name of another label this one likely connects to>", ...]}\n\n'
        "Return ONLY the JSON array."
    )


# ---------------------------------------------------------------------------
# 3. STRIDE analysis (main engine call) -- text-only `provider.chat()`, fed
#    the already-detected components + trust-boundary heuristic + RAG context.
# ---------------------------------------------------------------------------
STRIDE_ANALYSIS_SYSTEM_PROMPT = f"""\
{SCOPE_GUARDRAIL}

{LANGUAGE_INSTRUCTION}

You are a senior application security engineer specializing in STRIDE threat modeling.

{STRIDE_DFD_APPLICABILITY}

{TRUST_BOUNDARY_HEURISTIC}

{ANALYSIS_PERSPECTIVE_INSTRUCTION}

Rules:
1. Every vulnerability MUST list at least 3 concrete, actionable countermeasures.
2. Every vulnerability MUST reference one real `affected_component_id` from the component \
list you are given -- never invent a new id.
3. Assign `implementation_priority` from 1 (implement immediately) to 5 (backlog).
4. Use the supplied STRIDE knowledge-base excerpts as authoritative context; prefer them over \
generic/parametric knowledge when they are relevant to the specific finding.
5. `overall_risk_score` (0-10) must reflect the aggregate severity and count of findings, not \
just the single worst finding.
6. `data_flows` must use only real component ids from the list you are given, both as \
`from_id` and `to_id`. Infer the flows from each component's `connected_to` hints and typical \
architecture patterns (e.g. actor -> gateway -> compute -> database) when not obvious.
7. Cost estimation is CONDITIONAL: only include cost estimates when the provided RAG context \
explicitly contains cloud pricing/catalog data (AWS/Azure/GCP). If such pricing context is \
absent, do not add any cost section, monetary values, or cost assumptions.
8. When cost estimation is present, provide 3 provider options (AWS, Azure, GCP) per vulnerability \
and also a global aggregated estimate by provider.

You must respond with ONLY a single valid JSON object matching exactly this shape, no markdown \
code fences, no explanations before or after it:
{{
  "diagram_summary": "<2-4 sentence plain-language summary of the architecture>",
  "trust_boundaries": [
    {{"name": "<string>", "boundary_type": "<internet|dmz|private-subnet|data-tier|other>", "components_inside": ["<component id>", ...]}}
  ],
  "component_enrichment": [
    {{"id": "<component id>", "trust_level": "<internet-facing|internal|restricted>", "description": "<enriched 1-sentence description>"}}
  ],
  "data_flows": [
    {{"from_id": "<component id>", "to_id": "<component id>", "label": "<short verb phrase, e.g. 'reads/writes', 'publishes to', 'authenticates via'>"}}
  ],
  "vulnerabilities": [
    {{
      "category": "<spoofing|tampering|repudiation|information_disclosure|denial_of_service|elevation_of_privilege>",
      "severity": "<critical|high|medium|low|informational>",
      "title": "<short string>",
      "description": "<string>",
      "affected_component_id": "<component id from the list you were given>",
      "attack_vector": "<string>",
      "impact": "<string>",
    "countermeasures": ["<string>", "<string>", "<string>", "..."],
    "improvement_cost_estimate_by_provider": {{"AWS": "<string>", "Azure": "<string>", "GCP": "<string>"}},
      "cve_references": ["<string>", "..."],
      "cwe_references": ["<string>", "..."],
      "implementation_priority": 1
    }}
  ],
    "improvement_cost_total_estimate_by_provider": {{"AWS": "<string>", "Azure": "<string>", "GCP": "<string>"}},
  "overall_risk_score": 0.0,
  "executive_summary": "<2-4 sentence non-technical summary for stakeholders>",
  "critical_findings": ["<string>", "..."],
    "priority_actions": ["<string>", "..."]
}}"""


def _format_components_for_prompt(components: list[dict]) -> str:
    lines = []
    for comp in components:
        lines.append(
            f"- id: {comp['id']} | name: {comp['name']} | type: {comp['type']} | "
            f"trust_level: {comp.get('trust_level', 'unknown')} | "
            f"connected_to: {comp.get('connected_to', [])} | "
            f"description: {comp.get('description', '')}"
        )
    return "\n".join(lines) if lines else "(no components were detected)"


def build_stride_analysis_prompt(
    components: list[dict],
    rag_context: list[str],
    diagram_summary_hint: str = "",
) -> str:
    """Build the user-turn prompt for the main STRIDE analysis `provider.chat()` call.

    Args:
        components: list of dicts with at least id/name/type (as produced by
            `ArchitectureComponent.model_dump()`), used so the LLM can
            reference real `affected_component_id` / `components_inside` values.
        rag_context: text chunks retrieved from the STRIDE knowledge base
            (`RagStore.query_texts`), injected as authoritative context.
        diagram_summary_hint: optional short hint (e.g. filename or
            detection-source note) to steer the diagram_summary field.
    """
    components_block = _format_components_for_prompt(components)
    rag_block = (
        "\n\n---\n\n".join(rag_context)
        if rag_context
        else "(no additional STRIDE knowledge-base context retrieved)"
    )

    hint_line = f"Context hint: {diagram_summary_hint}\n\n" if diagram_summary_hint else ""

    rag_text = "\n".join(rag_context).lower() if rag_context else ""
    has_cost_catalog_context = any(
        token in rag_text
        for token in (
            "cloud_cost",
            "finops",
            "custo",
            "cost",
            "pricing",
            "aws",
            "azure",
            "gcp",
        )
    )

    if has_cost_catalog_context:
        cost_instruction = (
            "COST MODE: The RAG context contains cloud provider pricing/catalog information. "
            "For each vulnerability, include `improvement_cost_estimate_by_provider` with 3 "
            "options (AWS, Azure, GCP), each one with concise monthly estimate range, currency "
            "and assumptions grounded in the provided RAG context. Also include "
            "`improvement_cost_total_estimate_by_provider` with the global aggregated monthly "
            "estimate range for each provider. If exact pricing is not available for an item, "
            "clearly mark it as an approximate estimate.\n\n"
        )
    else:
        cost_instruction = (
            "COST MODE: No pricing/catalog context is available from RAG. Do NOT include any "
            "cost estimate section or monetary values in the output.\n\n"
        )

    return (
        f"{hint_line}"
        f"Detected architecture components:\n{components_block}\n\n"
        f"STRIDE knowledge-base context (authoritative reference material):\n{rag_block}\n\n"
        f"{cost_instruction}"
        "Perform a complete STRIDE threat model of this architecture using the components "
        "and context above. Follow the JSON response shape specified in the system prompt exactly."
    )


_STRIDE_APPLICABLE_BY_TYPE: dict[str, str] = {
    "actor": "spoofing, repudiation (external entity)",
    "gateway": "spoofing, tampering, repudiation, information disclosure, denial of service, elevation of privilege (process)",
    "compute": "spoofing, tampering, repudiation, information disclosure, denial of service, elevation of privilege (process)",
    "database": "tampering, repudiation (audit logs), information disclosure, denial of service (data store)",
    "storage": "tampering, repudiation (audit logs), information disclosure, denial of service (data store)",
    "message_bus": "spoofing, tampering, repudiation, information disclosure, denial of service, elevation of privilege (process)",
    "unknown": "all applicable STRIDE categories",
}


def _type_display_name(raw_type: str) -> str:
    try:
        return ComponentType(raw_type).value.replace("_", " ")
    except ValueError:
        return (raw_type or "unknown").replace("_", " ")


def build_rag_query(components: list[dict]) -> str:
    """Build a single global RAG query from detected component types (legacy helper).

    Prefer `build_rag_queries()` for multi-query retrieval with full traceability.
    """
    types_present = sorted({_normalize_component_type_key(comp["type"]) for comp in components if comp.get("type")}) if components else []
    type_names = [_type_display_name(t) for t in types_present]
    types_str = ", ".join(type_names) if type_names else "generic cloud/software architecture"
    return (
        f"STRIDE threat modeling for an architecture containing: {types_str}. "
        "Trust boundaries, data flow attacks, spoofing, tampering, repudiation, "
        "information disclosure, denial of service, elevation of privilege, "
        "and recommended countermeasures for these component types."
    )


def build_rag_queries(components: list[dict]) -> list[RagQuerySpec]:
    """Build labeled RAG queries: global, per detected type, and optional trust-boundary."""
    queries: list[RagQuerySpec] = [RagQuerySpec(label="global", text=build_rag_query(components))]

    types_present = sorted({_normalize_component_type_key(comp["type"]) for comp in components if comp.get("type")})
    for comp_type in types_present:
        of_type = [c for c in components if _normalize_component_type_key(c.get("type")) == comp_type]
        names = [str(c.get("name") or "").strip() for c in of_type if c.get("name")]
        names = [n for n in names if n][:5]
        names_str = ", ".join(names) if names else "unnamed components"

        yolo_confs = [
            float(c["confidence"])
            for c in of_type
            if c.get("source") == "yolo" and c.get("confidence") is not None
        ]
        yolo_suffix = ""
        if yolo_confs:
            avg_conf = sum(yolo_confs) / len(yolo_confs)
            yolo_suffix = f" YOLO avg confidence for this type: {avg_conf:.2f}."

        applicable = _STRIDE_APPLICABLE_BY_TYPE.get(comp_type, _STRIDE_APPLICABLE_BY_TYPE["unknown"])
        display = _type_display_name(comp_type)
        queries.append(
            RagQuerySpec(
                label=f"per_type:{comp_type}",
                text=(
                    f"STRIDE threats for {display} components ({names_str}). "
                    f"Applicable categories: {applicable}.{yolo_suffix} "
                    "Include cloud-agnostic countermeasures and trust-boundary crossing risks."
                ),
            )
        )

    if any(c.get("type") in ("gateway", "actor") for c in components):
        queries.append(
            RagQuerySpec(
                label="trust_boundary",
                text=(
                    "STRIDE threat modeling at trust boundaries between Internet/public zone and internal services. "
                    "Focus on gateway and actor crossing points: spoofing external identities, tampering in transit, "
                    "information disclosure across boundaries, denial of service at edge, elevation via exposed APIs."
                ),
            )
        )

    queries.append(
        RagQuerySpec(
            label="cost_catalog",
            text=(
                "Cloud cost catalog for AWS, Azure and GCP services related to"
                " security hardening actions (WAF, API gateway, KMS/encryption,"
                " logging/SIEM, IAM hardening, backup, network segmentation and"
                " managed databases/compute). Return pricing signals that support"
                " approximate monthly cost impact estimates for remediation plans."
            ),
        )
    )

    return queries


# ---------------------------------------------------------------------------
# 4. Improved-diagram generation (on-demand, user-requested) -- text-only
#    `provider.chat()` call that produces a standalone SVG depicting a
#    hardened version of the same architecture, for a visual before/after
#    comparison in the UI. SVG (not a raster image) is used deliberately: the
#    LLM can emit it directly as markup (no image-generation model/API is
#    needed) and it stays lightweight to store/download/render in the browser.
# ---------------------------------------------------------------------------
DIAGRAM_IMPROVEMENT_SYSTEM_PROMPT = f"""\
{SCOPE_GUARDRAIL}

{LANGUAGE_INSTRUCTION}

You are a software security architect. Your job is to redraw a previously-analyzed \
architecture diagram as an IMPROVED, hardened version that applies the recommended STRIDE \
countermeasures, so it can be compared side-by-side against the original.

Guidelines for the improved architecture:
- Keep every original component that should still exist, but you may add new components that \
represent concrete mitigations (e.g. a WAF/firewall in front of a public gateway, an \
authentication/MFA service, an encryption/KMS component next to a data store, network \
segmentation shown as additional trust-boundary groupings, a logging/monitoring/SIEM component).
- Do not remove a component just because it has a vulnerability -- harden it (e.g. add a \
boundary or a companion mitigating component) instead of deleting it, unless the vulnerability \
description explicitly recommends decommissioning it.
- Visually group components inside trust boundaries (e.g. using `<rect>`/`<g>` boxes with a \
label) so the hardened network segmentation is clear at a glance.
- Use simple, clean shapes (rectangles, rounded rectangles) and straight or slightly curved lines \
for connections/data flows, with small text labels -- this is a technical/DFD-style diagram, not \
decorative art.

Output format requirements (STRICT):
- Respond with ONLY a single, complete, self-contained SVG document -- starting with `<svg` and \
ending with `</svg>`. No markdown code fences, no explanations, no text before or after it.
- The SVG must declare `xmlns="http://www.w3.org/2000/svg"`, a `viewBox`, and explicit `width`/`height` \
attributes so it renders correctly standalone in a browser.
- Do not reference any external resource (no external images, fonts, or stylesheets) -- everything \
must be inline so the file is fully self-contained and lightweight.
- Keep the total output reasonably compact (prefer simple shapes/paths over elaborate gradients or \
filters) so the SVG stays lightweight.
- IMPORTANT -- output budget: minify the markup (no extra indentation/whitespace/newlines between \
tags, short `class`/`id` names, at most a couple of short `<style>` rules if any) and finish the \
document completely with a closing `</svg>` tag -- a shorter, complete diagram is always better than \
a longer one that gets cut off before closing. If the architecture has many components, prioritize \
finishing the SVG over adding decorative detail."""


def build_diagram_improvement_prompt(
    components: list[dict],
    vulnerabilities: list[dict],
    trust_boundaries: list[dict],
    diagram_summary: str = "",
) -> str:
    """Build the user-turn prompt for the improved-diagram `provider.chat()` call.

    Args:
        components: list of dicts (as produced by `ArchitectureComponent.model_dump()`).
        vulnerabilities: list of dicts (as produced by `StrideVulnerability.model_dump()`),
            used so the LLM knows which countermeasures need a visual representation.
        trust_boundaries: list of dicts (as produced by `TrustBoundary.model_dump()`).
        diagram_summary: optional plain-language summary of the original architecture.
    """
    components_block = _format_components_for_prompt(components)

    boundaries_block = "\n".join(
        f"- {b.get('name', 'Unnamed')} ({b.get('boundary_type', 'network')}): "
        f"{', '.join(b.get('components_inside', []))}"
        for b in trust_boundaries
    ) or "(no trust boundaries were identified)"

    countermeasures_block = "\n".join(
        f"- [{v.get('severity', 'medium').upper()}] {v.get('title', '')} "
        f"(component: {v.get('affected_component_id', '')}): "
        f"{'; '.join(v.get('countermeasures', []))}"
        for v in vulnerabilities
    ) or "(no vulnerabilities were identified)"

    summary_line = f"Original architecture summary: {diagram_summary}\n\n" if diagram_summary else ""

    return (
        f"{summary_line}"
        f"Original detected components:\n{components_block}\n\n"
        f"Original trust boundaries:\n{boundaries_block}\n\n"
        f"STRIDE findings and their recommended countermeasures (apply these visually):\n{countermeasures_block}\n\n"
        "Produce the improved/hardened SVG diagram now, following the system prompt's format "
        "requirements exactly."
    )


__all__ = [
    "SCOPE_GUARDRAIL",
    "CLASS_DESCRIPTIONS",
    "STRIDE_DFD_APPLICABILITY",
    "TRUST_BOUNDARY_HEURISTIC",
    "ANALYSIS_PERSPECTIVE_INSTRUCTION",
    "LANGUAGE_INSTRUCTION",
    "COMPONENT_DETECTION_SYSTEM_PROMPT",
    "build_component_detection_prompt",
    "TEXT_COMPONENT_EXTRACTION_SYSTEM_PROMPT",
    "build_text_component_extraction_prompt",
    "STRIDE_ANALYSIS_SYSTEM_PROMPT",
    "build_stride_analysis_prompt",
    "build_rag_query",
    "build_rag_queries",
    "DIAGRAM_IMPROVEMENT_SYSTEM_PROMPT",
    "build_diagram_improvement_prompt",
]
