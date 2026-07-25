"""Central STRIDE pipeline orchestrator.

Pipeline (per PROMPT_MASTER_ARCHGUARD.md Fase 5):
    1. Normalize the uploaded diagram (image_loader.load_diagram).
    2. Run YOLO detection (if available and the diagram has a raster image).
    3. If YOLO's average confidence is below threshold (or found nothing, or
       there is no image at all -- e.g. XML-only uploads), fall back to an
       LLM provider call (vision if an image exists, text-only chat over
       extracted XML label hints otherwise).
    4. Query the RAG knowledge base for STRIDE context relevant to the
       detected component types.
    5. Run the main STRIDE analysis LLM chat call, injecting components,
       trust-boundary heuristics and RAG context.
    6. Parse/validate the LLM's JSON response into schema objects, tolerating
       common LLM formatting quirks without crashing the whole analysis.
    7. Generate the Mermaid DFD from the (possibly enriched) components.
    8. Return a fully validated `StrideReport`.
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional, cast

from loguru import logger

from ..config import (
    agents_enabled,
    rag_chunks_per_type,
    rag_max_chunks,
    rag_min_relevance,
)
from ..llm.base import LLMProvider
from .agents.criticality_agent import run_criticality_agent
from .agents.hardened_diagram_agent import run_hardened_diagram_agent
from .agents.rag_query_agent import run_rag_query_agent
from .agents.stride_analysis_agent import run_stride_analysis_agent
from .detection_fusion import DetectionFusionError, run_detection_fusion
from .image_loader import LoadedDiagram, load_diagram
from .mermaid_generator import (
    generate_hardened_mermaid_dfd,
    generate_mermaid_dfd,
)
from .pipeline_trace import (
    PipelinePhaseCallback,
    PipelineTrace,
    log_pipeline_event,
    pipeline_phase_label,
)
from .prompts import (
    COMPONENT_DETECTION_SYSTEM_PROMPT,
    DIAGRAM_IMPROVEMENT_SYSTEM_PROMPT,
    STRIDE_ANALYSIS_SYSTEM_PROMPT,
    TEXT_COMPONENT_EXTRACTION_SYSTEM_PROMPT,
    build_component_detection_prompt,
    build_diagram_improvement_prompt,
    build_rag_queries,
    build_stride_analysis_prompt,
    build_text_component_extraction_prompt,
)
from .rag_store import EmbedFn, RagStore
from .risk_rubric import build_risk_assessment
from .schemas import (
    ArchitectureComponent,
    ComponentType,
    DetectionFusionMeta,
    DetectionSource,
    SeverityLevel,
    StrideCategory,
    StrideReport,
    StrideVulnerability,
    TrustBoundary,
)
from .vision_detector import DEFAULT_CONFIDENCE_THRESHOLD, Detection, YoloDetector

# LLM-sourced components have no numeric detector confidence; this neutral
# placeholder keeps `detection_confidence_avg` meaningful without implying
# false precision.
_LLM_COMPONENT_CONFIDENCE = 0.75

# The STRIDE analysis response schema is large (per-vulnerability description,
# attack_vector, impact, >=3 countermeasures, CVE/CWE refs, ...); 4096 tokens
# is often not enough for diagrams with many components and gets the response
# cut off mid-JSON. 8192 comfortably covers realistic multi-component diagrams
# while staying within what every supported provider/model accepts.
_STRIDE_ANALYSIS_MAX_TOKENS = 8192

# The improved-diagram SVG has no nested JSON vulnerability schema, but real
# LLM responses (e.g. with <defs>/<style> blocks and per-component labels for
# hardened multi-component architectures) can still run long -- a prior 4096
# budget was observed truncating mid-<style> block. Use the same generous
# budget as the STRIDE analysis call to avoid truncation in practice.
_IMPROVED_DIAGRAM_MAX_TOKENS = 8192

_GENERIC_FILLER_COUNTERMEASURES = [
    "Aplique o princípio do menor privilégio ao componente afetado.",
    "Habilite logging centralizado e monitoramento/alertas para atividades anômalas neste componente.",
    "Revise e siga as melhores práticas de segurança do provedor de nuvem/fornecedor para este tipo de componente.",
]

_TYPE_ALIASES = {"message bus": "message_bus", "messagebus": "message_bus"}
_CATEGORY_ALIASES = {
    "information disclosure": "information_disclosure",
    "denial of service": "denial_of_service",
    "elevation of privilege": "elevation_of_privilege",
}

_COST_RULES: list[tuple[tuple[str, ...], tuple[int, int], str]] = [
    (
        ("waf", "firewall", "api gateway"),
        (50, 300),
        "WAF/firewall/processamento de tráfego",
    ),
    (
        ("mfa", "token", "autentica", "iam", "identity"),
        (20, 120),
        "autenticação, MFA e IAM",
    ),
    (
        ("monitor", "log", "siem", "observability", "auditoria"),
        (80, 600),
        "monitoramento, SIEM e retenção de logs",
    ),
    (
        ("kms", "encrypt", "criptograf", "key management"),
        (10, 150),
        "KMS e operações criptográficas",
    ),
    (
        ("backup", "snapshot", "restore", "disaster recovery"),
        (30, 300),
        "backup, snapshot e retenção",
    ),
    (
        ("rate limit", "throttle", "dos", "ddos"),
        (40, 250),
        "proteção de borda e mitigação de DoS",
    ),
]

_COST_PROVIDER_FACTORS: dict[str, float] = {
    "AWS": 1.00,
    "Azure": 1.08,
    "GCP": 0.95,
}

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)

# Matches a fenced ```svg / ```xml / ``` block, same tolerance rationale as
# _JSON_FENCE_RE: LLMs sometimes wrap output in a fence despite being told
# not to.
_SVG_FENCE_RE = re.compile(r"```(?:svg|xml)?\s*(.*?)\s*```", re.DOTALL)
_SVG_TAG_RE = re.compile(r"<svg[\s\S]*?</svg>", re.IGNORECASE)


class StrideEngineError(Exception):
    """Raised when the pipeline cannot produce a usable STRIDE report at all."""


def _emit_phase(on_phase: PipelinePhaseCallback | None, phase_key: str) -> None:
    if on_phase is not None:
        on_phase(pipeline_phase_label(phase_key))


# ---------------------------------------------------------------------------
# JSON extraction (tolerant of markdown fences / leading-trailing prose that
# LLMs sometimes add despite explicit "JSON only" instructions).
# ---------------------------------------------------------------------------
_JSON_DECODER = json.JSONDecoder()


def _extract_json(text: str) -> Any:
    text = (text or "").strip()

    # Fenced content is tried first: it's the most reliable candidate when the
    # LLM wraps its answer in ```json ... ``` despite being told not to.
    candidates = []
    fence_match = _JSON_FENCE_RE.search(text)
    if fence_match:
        candidates.append(fence_match.group(1).strip())
    candidates.append(text)

    for open_ch, close_ch in (("{", "}"), ("[", "]")):
        start, end = text.find(open_ch), text.rfind(close_ch)
        if start != -1 and end != -1 and end > start:
            candidates.append(text[start : end + 1])
    candidates = [c.strip() for c in candidates if c and c.strip()]

    last_error: Optional[Exception] = None

    # Pass 1 (strict): try every candidate with plain `json.loads`. This is
    # tried across *all* candidates before falling back to anything tolerant,
    # so a well-formed later candidate (e.g. the outermost "[...]" match) is
    # never shadowed by a premature partial parse of an earlier one.
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError as exc:
            last_error = exc

    # Pass 2 (tolerant): only reached if nothing parsed strictly. `raw_decode`
    # returns the first complete JSON value and ignores anything left over
    # afterwards -- this recovers cases where the LLM appended trailing
    # prose/duplicate content after an otherwise well-formed object, exactly
    # the "Extra data" class of failures that `json.loads` treats as fatal.
    for candidate in candidates:
        try:
            value, _end = _JSON_DECODER.raw_decode(candidate)
            return value
        except json.JSONDecodeError as exc:
            last_error = exc

    truncation_hint = ""
    if text.startswith("```") and "```" not in text[3:]:
        truncation_hint = (
            " The response has an opening ```json fence but no closing fence, which usually means "
            "the LLM's output was cut off by the max_tokens limit before it finished writing the JSON -- "
            "try increasing max_tokens for this call."
        )
    raise ValueError(
        f"Could not parse JSON from LLM response (last error: {last_error}).{truncation_hint} "
        f"Raw snippet: {text[:300]!r}"
    )


def _extract_svg(text: str) -> str:
    """Extract a standalone `<svg>...</svg>` document from an LLM response,
    tolerating a markdown fence and/or leading/trailing prose around it
    despite the system prompt explicitly asking for SVG-only output."""
    text = (text or "").strip()

    candidates = []
    fence_match = _SVG_FENCE_RE.search(text)
    if fence_match:
        candidates.append(fence_match.group(1).strip())
    candidates.append(text)
    candidates = [c.strip() for c in candidates if c and c.strip()]

    for candidate in candidates:
        tag_match = _SVG_TAG_RE.search(candidate)
        if tag_match:
            return tag_match.group(0)

    truncation_hint = ""
    if "<svg" in text.lower() and "</svg>" not in text.lower():
        truncation_hint = (
            " An opening <svg> tag was found but no closing </svg>, which usually means the "
            "LLM's output was cut off by the max_tokens limit -- try increasing max_tokens for this call."
        )
    raise ValueError(
        f"Could not find a complete <svg>...</svg> document in the LLM response.{truncation_hint} "
        f"Raw snippet: {text[:300]!r}"
    )


def _clamp_float(value: Any, lo: float, hi: float, default: Optional[float] = None) -> float:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return default if default is not None else (lo + hi) / 2
    return max(lo, min(hi, value))


def _clamp_int(value: Any, lo: int, hi: int, default: Optional[int] = None) -> int:
    try:
        value = int(value)
    except (TypeError, ValueError):
        return default if default is not None else (lo + hi) // 2
    return max(lo, min(hi, value))


# ---------------------------------------------------------------------------
# Component detection (YOLO + LLM fallback/hybrid)
# ---------------------------------------------------------------------------
def _coerce_component_type(raw: str) -> ComponentType:
    normalized = (raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    normalized = _TYPE_ALIASES.get((raw or "").strip().lower(), normalized)
    try:
        return ComponentType(normalized)
    except ValueError:
        return ComponentType.UNKNOWN


_YOLO_CLASS_DISPLAY_NAMES_PT = {
    "actor": "Ator",
    "gateway": "Gateway",
    "compute": "Computação",
    "database": "Banco de Dados",
    "storage": "Armazenamento",
    "message_bus": "Barramento de Mensagens",
}


def _yolo_detection_to_component(detection: Detection) -> ArchitectureComponent:
    display_name = _YOLO_CLASS_DISPLAY_NAMES_PT.get(
        detection.class_name, detection.class_name.replace("_", " ").title()
    )
    return ArchitectureComponent(
        name=display_name,
        type=_coerce_component_type(detection.class_name),
        bbox=detection.bbox_xyxy,
        confidence=detection.confidence,
        source=DetectionSource.YOLO,
    )


def _dict_to_component(item: dict, source: DetectionSource) -> ArchitectureComponent:
    name = str(item.get("name") or "Componente sem nome").strip() or "Componente sem nome"
    return ArchitectureComponent(
        name=name,
        type=_coerce_component_type(item.get("type", "")),
        description=str(item.get("description") or ""),
        trust_level=str(item.get("trust_level") or "unknown"),
        connected_to=[str(x) for x in (item.get("connected_to") or []) if x],
        confidence=_LLM_COMPONENT_CONFIDENCE,
        source=source,
    )


def _llm_detect_components(diagram: LoadedDiagram, provider: LLMProvider) -> list[ArchitectureComponent]:
    """Detect components via the LLM: vision if an image render exists, else
    text-only chat over the XML label hints extracted by image_loader."""
    if diagram.has_image:
        raw = provider.vision(
            system=COMPONENT_DETECTION_SYSTEM_PROMPT,
            prompt=build_component_detection_prompt(),
            image_bytes=diagram.to_png_bytes(),
            media_type="image/png",
        )
    elif diagram.text_hints:
        raw = provider.chat(
            system=TEXT_COMPONENT_EXTRACTION_SYSTEM_PROMPT,
            prompt=build_text_component_extraction_prompt(diagram.text_hints),
        )
    else:
        raise StrideEngineError("Diagram has neither a renderable image nor text hints to analyze.")

    def _coerce_component_list(value: Any) -> list[dict[str, Any]]:
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
        if isinstance(value, dict):
            for key in ("components", "items", "data", "result"):
                nested = value.get(key)
                if isinstance(nested, list):
                    return [item for item in nested if isinstance(item, dict)]
            # Tolerate a single component object returned instead of an array.
            if any(k in value for k in ("name", "type", "description", "trust_level", "connected_to")):
                return [value]
        return []

    try:
        parsed = _extract_json(raw)
    except ValueError as exc:
        raise StrideEngineError(f"LLM component detection did not return valid JSON: {exc}") from exc

    parsed_list = _coerce_component_list(parsed)
    if not parsed_list:
        repair_prompt = (
            "Your previous answer did not follow the required output format. "
            "Convert the previous answer into exactly one valid JSON array of components. "
            "Each array item must be an object with keys: name, type, description, trust_level, connected_to. "
            "Return only JSON array, no markdown/code fences and no extra text.\n\n"
            "Previous answer to convert:\n"
            f"{raw}"
        )
        repaired_raw = provider.chat(
            system=COMPONENT_DETECTION_SYSTEM_PROMPT,
            prompt=repair_prompt,
            temperature=0.0,
            max_tokens=2048,
        )
        try:
            repaired_parsed = _extract_json(repaired_raw)
        except ValueError as exc:
            raise StrideEngineError(f"LLM component detection did not return valid JSON: {exc}") from exc
        parsed_list = _coerce_component_list(repaired_parsed)

    if not parsed_list:
        raise StrideEngineError("LLM component detection JSON was not a list as required.")

    return [
        _dict_to_component(item, source=DetectionSource.LLM_VISION)
        for item in parsed_list
    ]


def _detect_components(
    diagram: LoadedDiagram,
    provider: LLMProvider,
    yolo: Optional[YoloDetector],
    conf_threshold: float,
) -> tuple[list[ArchitectureComponent], float, DetectionSource, dict[str, Any]]:
    """Returns (components, detection_confidence_avg, overall_detection_source, trace_payload)."""
    yolo_components: list[ArchitectureComponent] = []
    yolo_avg_conf = 0.0
    yolo_ran = False
    yolo_detections_log: list[dict[str, Any]] = []
    needs_fallback: Optional[bool] = None
    llm_component_count = 0

    if yolo is not None and diagram.has_image:
        result = yolo.detect(diagram.to_numpy_bgr(), conf_threshold=conf_threshold)
        yolo_ran = True
        yolo_avg_conf = result.avg_confidence
        needs_fallback = result.needs_llm_fallback
        yolo_detections_log = [
            {
                "class": d.class_name,
                "confidence": round(float(d.confidence), 4),
                "bbox": list(d.bbox_xyxy),
            }
            for d in result.detections
        ]
        yolo_components = [_yolo_detection_to_component(d) for d in result.detections]

        if not result.needs_llm_fallback:
            logger.info(f"YOLO detection confident ({yolo_avg_conf:.2f} >= {conf_threshold}); no LLM fallback needed.")
            meta = {
                "source": DetectionSource.YOLO.value,
                "yolo_detections": yolo_detections_log,
                "yolo_avg_conf": round(yolo_avg_conf, 4),
                "threshold": conf_threshold,
                "needs_fallback": needs_fallback,
                "llm_component_count": 0,
                "component_count": len(yolo_components),
            }
            return yolo_components, yolo_avg_conf, DetectionSource.YOLO, meta

        logger.info(
            f"YOLO confidence {yolo_avg_conf:.2f} below threshold {conf_threshold} "
            f"(or 0 detections); falling back to LLM component detection."
        )
    else:
        logger.info("YOLO unavailable or diagram has no raster image; using LLM component detection directly.")

    llm_components = _llm_detect_components(diagram, provider)
    llm_component_count = len(llm_components)

    if yolo_ran and yolo_components:
        for comp in llm_components:
            comp.source = DetectionSource.HYBRID
        merged = yolo_components + llm_components
        combined_conf = (yolo_avg_conf + _LLM_COMPONENT_CONFIDENCE) / 2 if llm_components else yolo_avg_conf
        meta = {
            "source": DetectionSource.HYBRID.value,
            "yolo_detections": yolo_detections_log,
            "yolo_avg_conf": round(yolo_avg_conf, 4),
            "threshold": conf_threshold,
            "needs_fallback": needs_fallback,
            "llm_component_count": llm_component_count,
            "component_count": len(merged),
        }
        return merged, combined_conf, DetectionSource.HYBRID, meta

    avg_conf = _LLM_COMPONENT_CONFIDENCE if llm_components else 0.0
    meta = {
        "source": DetectionSource.LLM_VISION.value,
        "yolo_detections": yolo_detections_log,
        "yolo_avg_conf": round(yolo_avg_conf, 4),
        "threshold": conf_threshold,
        "needs_fallback": needs_fallback,
        "llm_component_count": llm_component_count,
        "component_count": len(llm_components),
    }
    return llm_components, avg_conf, DetectionSource.LLM_VISION, meta


def _merge_data_flows_into_components(
    components: list[ArchitectureComponent],
    flows: Optional[list[dict]],
) -> None:
    """Populate connected_to from STRIDE data_flows when YOLO left topology empty."""
    if not flows:
        return
    lookup: dict[str, ArchitectureComponent] = {}
    for comp in components:
        lookup[comp.id] = comp
        lookup.setdefault(comp.name, comp)
    for flow in flows:
        if not isinstance(flow, dict):
            continue
        source_ref = flow.get("from_id") or flow.get("from") or flow.get("source") or ""
        target_ref = flow.get("to_id") or flow.get("to") or flow.get("target") or ""
        source = lookup.get(str(source_ref))
        target = lookup.get(str(target_ref))
        if source is None or target is None or source.id == target.id:
            continue
        if target.id not in source.connected_to:
            source.connected_to.append(target.id)


# ---------------------------------------------------------------------------
# RAG context
# ---------------------------------------------------------------------------
def _query_rag_context(
    components: list[ArchitectureComponent],
    rag: Optional[RagStore],
    embed_fn: Optional[EmbedFn],
    k_per_query: int,
    analysis_id: str,
    provider: Optional[LLMProvider] = None,
    diagram_hint: str = "",
) -> tuple[list[str], dict[str, Any]]:
    empty_meta: dict[str, Any] = {
        "queries": [],
        "chunks": [],
        "k_per_query": k_per_query,
        "max_total": rag_max_chunks(),
        "min_relevance": rag_min_relevance(),
        "total_chunks_after_dedupe": 0,
        "chunks_filtered_out": 0,
        "chunks_in_prompt": 0,
        "avg_relevance": 0.0,
        "embedding_provider": "none",
    }
    if rag is None or embed_fn is None:
        logger.warning("No RAG store/embed_fn configured; proceeding without knowledge-base context.")
        return [], empty_meta

    rationale = ""
    if provider is not None and agents_enabled():
        queries, rationale = run_rag_query_agent(provider, components, diagram_hint=diagram_hint)
    else:
        queries = build_rag_queries([c.model_dump() for c in components])
    query_dicts = [q.to_dict() for q in queries]
    comp_types = sorted({c.type.value for c in components})
    queried_types = sorted({q.label.split(":", 1)[1] for q in queries if q.label.startswith("per_type:")})
    log_pipeline_event(
        "rag_queries_built",
        analysis_id,
        queries=query_dicts,
        rationale=rationale,
        component_types=comp_types,
        queried_types=queried_types,
        type_coverage_ok=set(comp_types) <= set(queried_types) or not comp_types,
    )

    min_rel = rag_min_relevance()
    max_total = rag_max_chunks()
    index_meta = rag.get_index_metadata()

    try:
        rag_result = rag.query_multi(
            queries,
            embed_fn,
            k_per_query=k_per_query,
            max_total=max_total,
            min_relevance=min_rel,
            per_type_quota=rag_chunks_per_type(),
        )
    except Exception as exc:  # noqa: BLE001 - RAG being unavailable must not break the pipeline
        logger.warning(f"RAG query failed ({exc!r}); proceeding without knowledge-base context.")
        return [], empty_meta

    all_chunk_dicts = [h.to_dict() for h in rag_result.all_hits]
    log_pipeline_event(
        "rag_chunks_retrieved",
        analysis_id,
        chunks=all_chunk_dicts,
        total_chunks_after_dedupe=len(rag_result.all_hits),
        k_per_query=k_per_query,
    )

    prompt_hits = rag_result.prompt_hits
    prompt_chunk_dicts = [h.to_dict() for h in prompt_hits]
    log_pipeline_event(
        "rag_context_injected",
        analysis_id,
        chunks=prompt_chunk_dicts,
        chunks_in_prompt=len(prompt_hits),
        chunks_filtered_out=rag_result.chunks_filtered_out,
        avg_relevance=round(rag_result.avg_relevance, 4),
    )

    meta = {
        "queries": query_dicts,
        "chunks": all_chunk_dicts,
        "k_per_query": k_per_query,
        "max_total": max_total,
        "min_relevance": min_rel,
        "total_chunks_after_dedupe": len(rag_result.all_hits),
        "chunks_filtered_out": rag_result.chunks_filtered_out,
        "chunks_in_prompt": len(prompt_hits),
        "avg_relevance": round(rag_result.avg_relevance, 4),
        "embedding_provider": index_meta.get("embedding_provider") or "unknown",
        "component_types": comp_types,
        "queried_types": queried_types,
        "rag_coherent": bool(prompt_hits) and rag_result.avg_relevance >= min_rel,
    }
    return [h.formatted_for_prompt() for h in prompt_hits], meta


# ---------------------------------------------------------------------------
# Main STRIDE analysis call
# ---------------------------------------------------------------------------
def _run_stride_analysis(
    components: list[ArchitectureComponent],
    rag_context: list[str],
    provider: LLMProvider,
    diagram_hint: str,
) -> dict:
    prompt = build_stride_analysis_prompt(
        [c.model_dump() for c in components], rag_context, diagram_summary_hint=diagram_hint
    )
    raw = provider.chat(
        system=STRIDE_ANALYSIS_SYSTEM_PROMPT,
        prompt=prompt,
        temperature=0.2,
        max_tokens=_STRIDE_ANALYSIS_MAX_TOKENS,
    )

    try:
        parsed = _extract_json(raw)
    except ValueError:
        # Some models ignore JSON-only instructions and answer in markdown.
        # Ask for a strict JSON reformat using the exact previous output.
        repair_prompt = (
            "Your previous answer did not follow the required output format. "
            "Convert the previous answer into exactly one valid JSON object that "
            "matches the schema requested in the system prompt. "
            "Return only JSON, with no markdown/code fences and no extra text.\n\n"
            "Previous answer to convert:\n"
            f"{raw}"
        )
        repaired_raw = provider.chat(
            system=STRIDE_ANALYSIS_SYSTEM_PROMPT,
            prompt=repair_prompt,
            temperature=0.0,
            max_tokens=_STRIDE_ANALYSIS_MAX_TOKENS,
        )
        try:
            parsed = _extract_json(repaired_raw)
        except ValueError as exc:
            raise StrideEngineError(f"LLM STRIDE analysis did not return valid JSON: {exc}") from exc

    if not isinstance(parsed, dict):
        raise StrideEngineError("LLM STRIDE analysis JSON was not an object as required.")
    return parsed


def _apply_component_enrichment(components: list[ArchitectureComponent], enrichment: list[dict]) -> None:
    """Mutates `components` in place with the LLM's trust_level/description refinements."""
    by_id = {c.id: c for c in components}
    for item in enrichment or []:
        if not isinstance(item, dict):
            continue
        comp_id = str(item.get("id") or "").strip()
        comp = by_id.get(comp_id) if comp_id else None
        if comp is None:
            continue
        if item.get("trust_level"):
            comp.trust_level = str(item["trust_level"])
        if item.get("description"):
            comp.description = str(item["description"])


def _parse_trust_boundaries(raw_list: list[dict], valid_component_ids: set[str]) -> list[TrustBoundary]:
    boundaries: list[TrustBoundary] = []
    for item in raw_list or []:
        if not isinstance(item, dict):
            continue
        members = [cid for cid in (item.get("components_inside") or []) if cid in valid_component_ids]
        if not members:
            continue  # boundary referencing no real components isn't useful to render/keep
        boundaries.append(
            TrustBoundary(
                name=str(item.get("name") or "Unnamed boundary").strip() or "Unnamed boundary",
                boundary_type=str(item.get("boundary_type") or "network"),
                components_inside=members,
            )
        )
    return boundaries


def _coerce_category(raw: str) -> Optional[StrideCategory]:
    normalized = (raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    normalized = _CATEGORY_ALIASES.get((raw or "").strip().lower(), normalized)
    try:
        return StrideCategory(normalized)
    except ValueError:
        return None


def _coerce_severity(raw: str) -> SeverityLevel:
    try:
        return SeverityLevel((raw or "").strip().lower())
    except ValueError:
        return SeverityLevel.MEDIUM  # never silently drop a finding just for a bad severity label


def _coerce_countermeasures(raw: Any) -> list[str]:
    # `if c` first discards None/empty entries themselves, before str(c) would
    # otherwise turn a stray None into the literal (truthy) text "None".
    countermeasures = [str(c).strip() for c in (raw or []) if c and str(c).strip()]
    for filler in _GENERIC_FILLER_COUNTERMEASURES:
        if len(countermeasures) >= 3:
            break
        if filler not in countermeasures:
            countermeasures.append(filler)
    return countermeasures


def _has_cost_rag_context(rag_context: list[str]) -> bool:
    if not rag_context:
        return False
    text = "\n".join(rag_context).lower()
    return any(
        token in text
        for token in ("cloud_cost", "finops", "pricing", "custo", "catalogo", "catálogo")
    )


def _normalize_provider_cost_map(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    normalized: dict[str, str] = {}
    for key, value in raw.items():
        provider = str(key or "").strip().upper()
        if provider not in {"AWS", "AZURE", "GCP"}:
            continue
        provider_name = "Azure" if provider == "AZURE" else provider
        text = str(value or "").strip()
        if text:
            normalized[provider_name] = text
    return normalized


def _estimate_cost_from_countermeasures(countermeasures: list[str]) -> tuple[str, dict[str, str]]:
    text = " ".join(countermeasures).lower()
    matched: list[tuple[int, int, str]] = []
    for keywords, (base_min, base_max), reason in _COST_RULES:
        if any(k in text for k in keywords):
            matched.append((base_min, base_max, reason))

    if not matched:
        matched = [(20, 200, "mapeamento de SKU/serviço")]

    base_min = sum(item[0] for item in matched)
    base_max = sum(item[1] for item in matched)
    reasons = ", ".join(dict.fromkeys(item[2] for item in matched))

    by_provider: dict[str, str] = {}
    for provider, factor in _COST_PROVIDER_FACTORS.items():
        p_min = int(round(base_min * factor))
        p_max = int(round(base_max * factor))
        by_provider[provider] = (
            f"US$ {_format_usd_int(p_min)}-{_format_usd_int(p_max)}/mês "
            f"(baseado em: {reasons})."
        )

    combined = " ".join(f"{provider}: {value}" for provider, value in by_provider.items())
    return combined, by_provider


def _attach_cost_estimates(
    vulnerabilities: list[StrideVulnerability],
    rag_context: list[str],
) -> None:
    """Populate per-vulnerability cost estimate when cost RAG context exists.

    If there is no pricing/catalog context in RAG, keep the field empty so the
    UI/PDF can omit this section entirely.
    """
    if not _has_cost_rag_context(rag_context):
        return

    for vuln in vulnerabilities:
        existing_by_provider = _normalize_provider_cost_map(
            vuln.improvement_cost_estimate_by_provider
        )
        if existing_by_provider:
            vuln.improvement_cost_estimate_by_provider = existing_by_provider
            if not vuln.improvement_cost_estimate.strip():
                vuln.improvement_cost_estimate = " ".join(
                    f"{provider}: {value}" for provider, value in existing_by_provider.items()
                )
            continue

        combined, by_provider = _estimate_cost_from_countermeasures(vuln.countermeasures)
        vuln.improvement_cost_estimate = combined
        vuln.improvement_cost_estimate_by_provider = by_provider


_USD_RANGE_RE = re.compile(r"US\$\s*([0-9][0-9\.,]*)\s*(?:-\s*([0-9][0-9\.,]*))?")


def _parse_usd_amount(raw: str) -> int | None:
    cleaned = (raw or "").strip()
    if not cleaned:
        return None
    # Keep it simple: in current estimates values are integer-like; remove
    # separators and parse as whole USD units.
    cleaned = cleaned.replace(".", "").replace(",", "")
    try:
        value = int(cleaned)
    except ValueError:
        return None
    return value if value >= 0 else None


def _format_usd_int(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def _build_total_cost_estimate(vulnerabilities: list[StrideVulnerability]) -> str:
    min_total = 0
    max_total = 0
    parsed_items = 0

    for vuln in vulnerabilities:
        estimate = (vuln.improvement_cost_estimate or "").strip()
        if not estimate:
            continue
        match = _USD_RANGE_RE.search(estimate)
        if not match:
            continue
        lo = _parse_usd_amount(match.group(1) or "")
        hi = _parse_usd_amount(match.group(2) or "")
        if lo is None:
            continue
        if hi is None:
            hi = lo
        if hi < lo:
            lo, hi = hi, lo
        min_total += lo
        max_total += hi
        parsed_items += 1

    if parsed_items == 0:
        return ""

    if min_total == max_total:
        amount = _format_usd_int(min_total)
        return (
            f"US$ {amount}/mês (somatório estimado com base em {parsed_items} "
            "vulnerabilidade(s) com custo estimável)."
        )

    lo_s = _format_usd_int(min_total)
    hi_s = _format_usd_int(max_total)
    return (
        f"US$ {lo_s}-{hi_s}/mês (somatório estimado com base em {parsed_items} "
        "vulnerabilidade(s) com custo estimável)."
    )


def _build_total_cost_estimate_by_provider(
    vulnerabilities: list[StrideVulnerability],
) -> dict[str, str]:
    totals: dict[str, dict[str, int]] = {
        "AWS": {"min": 0, "max": 0, "count": 0},
        "Azure": {"min": 0, "max": 0, "count": 0},
        "GCP": {"min": 0, "max": 0, "count": 0},
    }

    for vuln in vulnerabilities:
        provider_map = _normalize_provider_cost_map(vuln.improvement_cost_estimate_by_provider)
        for provider, estimate in provider_map.items():
            match = _USD_RANGE_RE.search(estimate)
            if not match:
                continue
            lo = _parse_usd_amount(match.group(1) or "")
            hi = _parse_usd_amount(match.group(2) or "")
            if lo is None:
                continue
            if hi is None:
                hi = lo
            if hi < lo:
                lo, hi = hi, lo
            totals[provider]["min"] += lo
            totals[provider]["max"] += hi
            totals[provider]["count"] += 1

    rendered: dict[str, str] = {}
    for provider in ("AWS", "Azure", "GCP"):
        data = totals[provider]
        if data["count"] == 0:
            continue
        lo_amount = _format_usd_int(data["min"])
        hi_amount = _format_usd_int(data["max"])
        rendered[provider] = (
            f"US$ {lo_amount}-{hi_amount}/mês (somatório de {data['count']} vulnerabilidade(s) com custo estimável)."
        )
    return rendered


def _parse_vulnerabilities(raw_list: list[dict], components: list[ArchitectureComponent]) -> list[StrideVulnerability]:
    valid_ids = [c.id for c in components]
    fallback_id = valid_ids[0] if valid_ids else None
    vulnerabilities: list[StrideVulnerability] = []

    for item in raw_list or []:
        if not isinstance(item, dict):
            continue

        category = _coerce_category(item.get("category", ""))
        if category is None:
            logger.warning(f"Skipping vulnerability with unrecognized STRIDE category: {item.get('category')!r}")
            continue

        title = str(item.get("title") or "").strip()
        if not title:
            logger.warning("Skipping vulnerability with no title.")
            continue

        affected_id = item.get("affected_component_id")
        if affected_id not in valid_ids:
            if fallback_id is None:
                logger.warning(f"Skipping vulnerability '{title}': no components to attach it to.")
                continue
            affected_id = fallback_id

        try:
            vulnerabilities.append(
                StrideVulnerability(
                    category=category,
                    severity=_coerce_severity(item.get("severity", "")),
                    title=title,
                    description=str(item.get("description") or ""),
                    affected_component_id=affected_id,
                    attack_vector=str(item.get("attack_vector") or ""),
                    impact=str(item.get("impact") or ""),
                    countermeasures=_coerce_countermeasures(item.get("countermeasures")),
                    cve_references=[str(x) for x in (item.get("cve_references") or []) if x],
                    cwe_references=[str(x) for x in (item.get("cwe_references") or []) if x],
                    improvement_cost_estimate=str(item.get("improvement_cost_estimate") or ""),
                    improvement_cost_estimate_by_provider=_normalize_provider_cost_map(
                        item.get("improvement_cost_estimate_by_provider")
                    ),
                    implementation_priority=_clamp_int(item.get("implementation_priority"), 1, 5, default=3),
                )
            )
        except Exception as exc:  # noqa: BLE001 - one malformed finding must not abort the whole report
            logger.warning(f"Skipping unparseable vulnerability '{title}': {exc!r}")
            continue

    return vulnerabilities


# ---------------------------------------------------------------------------
# Public entrypoint
# ---------------------------------------------------------------------------
def run_pipeline(
    file_bytes: bytes,
    filename: str,
    provider: LLMProvider,
    yolo: Optional[YoloDetector] = None,
    rag: Optional[RagStore] = None,
    embed_fn: Optional[EmbedFn] = None,
    conf_threshold: Optional[float] = None,
    rag_top_k: int = 5,
    on_phase: PipelinePhaseCallback | None = None,
) -> StrideReport:
    """Run the full ArchGuard-AI STRIDE pipeline end-to-end.

    Args:
        file_bytes: raw uploaded file content.
        filename: original filename (used for extension detection + as a hint).
        provider: the active `LLMProvider` (selected by the user in the sidebar).
        yolo: optional `YoloDetector`; if None, detection goes straight to the LLM.
        rag: optional `RagStore`; if None (together with embed_fn), the STRIDE
            analysis proceeds without knowledge-base context.
        embed_fn: embedding function paired with `rag` (see rag_store.embed_fn_from_provider).
        conf_threshold: YOLO confidence threshold; defaults to the detector's
            own default if a detector is provided, else the module default.
        rag_top_k: number of knowledge-base chunks to retrieve.

    Returns:
        A fully validated `StrideReport`.

    Raises:
        StrideEngineError: if the diagram cannot be analyzed at all (e.g. no
            image and no text hints, or the LLM never returns parseable JSON).
    """
    threshold = conf_threshold
    if threshold is None:
        threshold = yolo.conf_threshold if yolo is not None else DEFAULT_CONFIDENCE_THRESHOLD

    trace = PipelineTrace.new(filename=filename)

    _emit_phase(on_phase, "image_load")
    with trace.phase("image_load") as image_phase:
        diagram = load_diagram(file_bytes, filename)
        shape = None
        if diagram.has_image and diagram.image is not None:
            shape = [diagram.image.height, diagram.image.width, len(diagram.image.getbands())]
        image_phase.payload = {
            "source_format": diagram.source_format,
            "has_image": diagram.has_image,
            "shape": shape,
            "warnings": diagram.warnings,
        }

    fusion_meta: Optional[DetectionFusionMeta] = None
    _emit_phase(on_phase, "detection_fusion")
    with trace.phase("detection_fusion") as detection_phase:
        try:
            components, detection_confidence_avg, detection_source, fusion_meta, detection_meta = (
                run_detection_fusion(diagram, provider, yolo, threshold)
            )
        except DetectionFusionError as exc:
            raise StrideEngineError(str(exc)) from exc
        detection_phase.payload = detection_meta

    _emit_phase(on_phase, "rag")
    with trace.phase("rag") as rag_phase:
        rag_context, rag_meta = _query_rag_context(
            components,
            rag,
            embed_fn,
            rag_top_k,
            trace.analysis_id,
            provider=provider,
            diagram_hint=filename,
        )
        rag_phase.payload = rag_meta

    _emit_phase(on_phase, "stride_llm")
    with trace.phase("stride_llm") as stride_phase:
        analysis = run_stride_analysis_agent(
            provider,
            components,
            rag_context,
            diagram_hint=filename,
            max_tokens=_STRIDE_ANALYSIS_MAX_TOKENS,
        )
        stride_phase.payload = {
            "provider": provider.name,
            "components_in": len(components),
            "rag_chunks_in": len(rag_context),
            "max_tokens": _STRIDE_ANALYSIS_MAX_TOKENS,
        }

    _apply_component_enrichment(components, analysis.get("component_enrichment", []))

    valid_ids = {c.id for c in components}
    trust_boundaries = _parse_trust_boundaries(analysis.get("trust_boundaries", []), valid_ids)
    vulnerabilities = _parse_vulnerabilities(analysis.get("vulnerabilities", []), components)
    _attach_cost_estimates(vulnerabilities, rag_context)
    improvement_cost_total_estimate_by_provider = _build_total_cost_estimate_by_provider(vulnerabilities)
    improvement_cost_total_estimate = _build_total_cost_estimate(vulnerabilities)
    if improvement_cost_total_estimate_by_provider:
        improvement_cost_total_estimate = " ".join(
            f"{provider}: {value}"
            for provider, value in improvement_cost_total_estimate_by_provider.items()
        )

    data_flows: list[dict[str, Any]] = [f for f in (analysis.get("data_flows") or []) if isinstance(f, dict)]
    _merge_data_flows_into_components(components, data_flows)

    mermaid_diagram = generate_mermaid_dfd(
        components,
        trust_boundaries=trust_boundaries,
        flows=cast("list[tuple[Any, ...] | dict[Any, Any]] | None", data_flows or None),
    )

    diagram_summary = str(analysis.get("diagram_summary") or "").strip()
    if diagram.warnings:
        diagram_summary = "\n".join(f"Note: {w}" for w in diagram.warnings) + (
            f"\n\n{diagram_summary}" if diagram_summary else ""
        )

    stride_llm_score = _clamp_float(analysis.get("overall_risk_score"), 0.0, 10.0, default=0.0)

    from .risk_rubric import (
        compute_detection_quality,
        compute_exposure,
        compute_rag_quality,
        compute_stride_coverage,
        compute_vuln_severity,
    )

    stride_matrix_preview = {cat.value: 0 for cat in StrideCategory}
    for v in vulnerabilities:
        stride_matrix_preview[StrideCategory(v.category).value] += 1

    sub_scores = {
        "detection_quality": compute_detection_quality(components, fusion_meta),
        "rag_quality": compute_rag_quality(rag_meta, components),
        "vuln_severity": compute_vuln_severity(vulnerabilities),
        "stride_coverage": compute_stride_coverage(
            vulnerabilities, stride_matrix_preview, components
        ),
        "exposure": compute_exposure(components, data_flows, len(trust_boundaries)),
    }

    _emit_phase(on_phase, "criticality")
    with trace.phase("criticality") as crit_phase:
        crit_out = run_criticality_agent(
            provider,
            components=components,
            vulns=vulnerabilities,
            sub_scores=sub_scores,
            stride_llm_score=stride_llm_score,
            fusion=fusion_meta,
            rag_meta=rag_meta,
            diagram_hint=filename,
        )
        crit_phase.payload = {
            "sub_scores": sub_scores,
            "stride_llm_score": stride_llm_score,
        }

    critical_findings = crit_out.critical_findings_refined or [
        str(x) for x in (analysis.get("critical_findings") or []) if x
    ]
    priority_actions = crit_out.priority_actions_refined or [
        str(x) for x in (analysis.get("priority_actions") or []) if x
    ]

    risk_assessment = build_risk_assessment(
        components=components,
        vulns=vulnerabilities,
        stride_matrix=stride_matrix_preview,
        stride_llm_score=stride_llm_score,
        fusion=fusion_meta,
        rag_meta=rag_meta,
        data_flows=data_flows,
        trust_boundary_count=len(trust_boundaries),
        qualitative_adjustment=crit_out.qualitative_adjustment,
        rubric_explanation=crit_out.rubric_explanation,
        confidence_in_analysis=crit_out.confidence_in_analysis,
        critical_findings=critical_findings,
        priority_actions=priority_actions,
        analysis_warnings=crit_out.analysis_warnings,
    )

    _emit_phase(on_phase, "report")
    with trace.phase("report") as report_phase:
        report = StrideReport(
            analysis_id=trace.analysis_id,
            diagram_summary=diagram_summary,
            components=components,
            trust_boundaries=trust_boundaries,
            vulnerabilities=vulnerabilities,
            overall_risk_score=risk_assessment.overall_risk_score,
            executive_summary=str(analysis.get("executive_summary") or ""),
            critical_findings=critical_findings,
            priority_actions=priority_actions,
            improvement_cost_total_estimate=improvement_cost_total_estimate,
            improvement_cost_total_estimate_by_provider=improvement_cost_total_estimate_by_provider,
            mermaid_diagram=mermaid_diagram,
            data_flows=data_flows,
            detection_confidence_avg=_clamp_float(detection_confidence_avg, 0.0, 1.0, default=0.0),
            llm_provider_used=provider.name,
            detection_fusion=fusion_meta,
            risk_assessment=risk_assessment,
        )

        vuln_by_severity: dict[str, int] = {}
        for vuln in report.vulnerabilities:
            key = SeverityLevel(vuln.severity).value
            vuln_by_severity[key] = vuln_by_severity.get(key, 0) + 1

        report_phase.payload = {
            "vuln_count_by_severity": vuln_by_severity,
            "stride_matrix": report.stride_matrix,
            "overall_risk_score": report.overall_risk_score,
            "risk_band": report.risk_band,
            "critical_findings_count": len(report.critical_findings),
            "detection_confidence_avg": report.detection_confidence_avg,
            "detection_source": detection_source.value,
            "fusion": fusion_meta.model_dump() if fusion_meta else None,
            "risk_assessment": report.risk_assessment.model_dump() if report.risk_assessment else None,
        }

    log_pipeline_event(
        "risk_assessment_complete",
        trace.analysis_id,
        sub_scores=sub_scores,
        risk_base_0_10=risk_assessment.risk_base_0_10,
        stride_llm_score=stride_llm_score,
        qualitative_adjustment=crit_out.qualitative_adjustment,
        overall_risk_score=risk_assessment.overall_risk_score,
        confidence_in_analysis=crit_out.confidence_in_analysis,
        blend_mode=risk_assessment.blend_mode,
    )

    log_pipeline_event("pipeline_complete", trace.analysis_id, trace=trace.to_dict())
    return report


# ---------------------------------------------------------------------------
# Optional, on-demand improved-diagram generation (user-requested in the UI).
# ---------------------------------------------------------------------------
def generate_improved_mermaid_diagram(
    report: StrideReport,
    provider: Optional[LLMProvider] = None,
) -> str:
    """Build a hardened Mermaid DFD (deterministic core; optional agent enrichment)."""
    from .mermaid_generator import is_valid_mermaid_dfd, normalize_mermaid_source

    deterministic = normalize_mermaid_source(generate_hardened_mermaid_dfd(report))
    if provider is None or not agents_enabled():
        return deterministic
    try:
        spec = run_hardened_diagram_agent(report, provider)
        candidate = normalize_mermaid_source(spec.mermaid)
        if is_valid_mermaid_dfd(candidate):
            return candidate
        logger.warning("HardenedDiagramAgent returned invalid Mermaid; using deterministic diagram.")
    except Exception as exc:
        logger.warning(f"HardenedDiagramAgent failed ({exc!r}); using deterministic diagram.")
    return deterministic


def generate_improved_diagram_svg(report: StrideReport, provider: LLMProvider) -> str:
    """Ask the LLM to produce a hardened/improved SVG version of the already
    analyzed architecture, for a visual before/after comparison in the UI.

    This is intentionally NOT part of `run_pipeline`: it costs an extra LLM
    call and is only meant to run when the user explicitly opts in (per the
    checkbox in `app/ui/page_analyze.py`), so it must never block or slow
    down the main STRIDE analysis.

    Args:
        report: an already-built `StrideReport` (components/vulnerabilities/
            trust_boundaries are read from it to ground the improved diagram
            in the real findings).
        provider: the active `LLMProvider`.

    Returns:
        A standalone `<svg>...</svg>` document as a string.

    Raises:
        StrideEngineError: if the LLM response does not contain a usable SVG.
    """
    prompt = build_diagram_improvement_prompt(
        [c.model_dump() for c in report.components],
        [v.model_dump() for v in report.vulnerabilities],
        [b.model_dump() for b in report.trust_boundaries],
        diagram_summary=report.diagram_summary,
    )
    raw = provider.chat(
        system=DIAGRAM_IMPROVEMENT_SYSTEM_PROMPT,
        prompt=prompt,
        temperature=0.3,
        max_tokens=_IMPROVED_DIAGRAM_MAX_TOKENS,
    )

    try:
        return _extract_svg(raw)
    except ValueError as exc:
        raise StrideEngineError(f"LLM did not return a usable improved-diagram SVG: {exc}") from exc


__all__ = ["StrideEngineError", "run_pipeline", "generate_improved_mermaid_diagram", "generate_improved_diagram_svg"]
