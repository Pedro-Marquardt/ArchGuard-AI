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
from typing import Any, Optional

from loguru import logger

from ..llm.base import LLMProvider
from .image_loader import LoadedDiagram, load_diagram
from .mermaid_generator import generate_mermaid_dfd
from .prompts import (
    COMPONENT_DETECTION_SYSTEM_PROMPT,
    DIAGRAM_IMPROVEMENT_SYSTEM_PROMPT,
    STRIDE_ANALYSIS_SYSTEM_PROMPT,
    TEXT_COMPONENT_EXTRACTION_SYSTEM_PROMPT,
    build_component_detection_prompt,
    build_diagram_improvement_prompt,
    build_rag_query,
    build_stride_analysis_prompt,
    build_text_component_extraction_prompt,
)
from .rag_store import EmbedFn, RagStore
from .schemas import (
    ArchitectureComponent,
    ComponentType,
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

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)

# Matches a fenced ```svg / ```xml / ``` block, same tolerance rationale as
# _JSON_FENCE_RE: LLMs sometimes wrap output in a fence despite being told
# not to.
_SVG_FENCE_RE = re.compile(r"```(?:svg|xml)?\s*(.*?)\s*```", re.DOTALL)
_SVG_TAG_RE = re.compile(r"<svg[\s\S]*?</svg>", re.IGNORECASE)


class StrideEngineError(Exception):
    """Raised when the pipeline cannot produce a usable STRIDE report at all."""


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

    try:
        parsed = _extract_json(raw)
    except ValueError as exc:
        raise StrideEngineError(f"LLM component detection did not return valid JSON: {exc}") from exc

    if not isinstance(parsed, list):
        raise StrideEngineError("LLM component detection JSON was not a list as required.")

    return [_dict_to_component(item, source=DetectionSource.LLM_VISION) for item in parsed if isinstance(item, dict)]


def _detect_components(
    diagram: LoadedDiagram,
    provider: LLMProvider,
    yolo: Optional[YoloDetector],
    conf_threshold: float,
) -> tuple[list[ArchitectureComponent], float, DetectionSource]:
    """Returns (components, detection_confidence_avg, overall_detection_source)."""
    yolo_components: list[ArchitectureComponent] = []
    yolo_avg_conf = 0.0
    yolo_ran = False

    if yolo is not None and diagram.has_image:
        result = yolo.detect(diagram.to_numpy_bgr(), conf_threshold=conf_threshold)
        yolo_ran = True
        yolo_avg_conf = result.avg_confidence
        yolo_components = [_yolo_detection_to_component(d) for d in result.detections]

        if not result.needs_llm_fallback:
            logger.info(f"YOLO detection confident ({yolo_avg_conf:.2f} >= {conf_threshold}); no LLM fallback needed.")
            return yolo_components, yolo_avg_conf, DetectionSource.YOLO

        logger.info(
            f"YOLO confidence {yolo_avg_conf:.2f} below threshold {conf_threshold} "
            f"(or 0 detections); falling back to LLM component detection."
        )
    else:
        logger.info("YOLO unavailable or diagram has no raster image; using LLM component detection directly.")

    llm_components = _llm_detect_components(diagram, provider)

    if yolo_ran and yolo_components:
        # YOLO found *something* but below threshold: tag the LLM-sourced
        # additions as HYBRID (per PROMPT_MASTER_ARCHGUARD.md Fase 5.1 step 3).
        for comp in llm_components:
            comp.source = DetectionSource.HYBRID
        merged = yolo_components + llm_components
        combined_conf = (yolo_avg_conf + _LLM_COMPONENT_CONFIDENCE) / 2 if llm_components else yolo_avg_conf
        return merged, combined_conf, DetectionSource.HYBRID

    # YOLO found nothing at all (or didn't run): pure LLM_VISION path.
    avg_conf = _LLM_COMPONENT_CONFIDENCE if llm_components else 0.0
    return llm_components, avg_conf, DetectionSource.LLM_VISION


# ---------------------------------------------------------------------------
# RAG context
# ---------------------------------------------------------------------------
def _query_rag_context(
    components: list[ArchitectureComponent],
    rag: Optional[RagStore],
    embed_fn: Optional[EmbedFn],
    k: int,
) -> list[str]:
    if rag is None or embed_fn is None:
        logger.warning("No RAG store/embed_fn configured; proceeding without knowledge-base context.")
        return []

    query = build_rag_query([c.model_dump() for c in components])
    try:
        return rag.query_texts(query, embed_fn, k=k)
    except Exception as exc:  # noqa: BLE001 - RAG being unavailable must not break the pipeline
        logger.warning(f"RAG query failed ({exc!r}); proceeding without knowledge-base context.")
        return []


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
        comp = by_id.get(item.get("id"))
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

    diagram = load_diagram(file_bytes, filename)

    components, detection_confidence_avg, _detection_source = _detect_components(diagram, provider, yolo, threshold)

    rag_context = _query_rag_context(components, rag, embed_fn, rag_top_k)

    analysis = _run_stride_analysis(components, rag_context, provider, diagram_hint=filename)

    _apply_component_enrichment(components, analysis.get("component_enrichment", []))

    valid_ids = {c.id for c in components}
    trust_boundaries = _parse_trust_boundaries(analysis.get("trust_boundaries", []), valid_ids)
    vulnerabilities = _parse_vulnerabilities(analysis.get("vulnerabilities", []), components)

    mermaid_diagram = generate_mermaid_dfd(
        components, trust_boundaries=trust_boundaries, flows=analysis.get("data_flows")
    )

    diagram_summary = str(analysis.get("diagram_summary") or "").strip()
    if diagram.warnings:
        diagram_summary = "\n".join(f"Note: {w}" for w in diagram.warnings) + (
            f"\n\n{diagram_summary}" if diagram_summary else ""
        )

    return StrideReport(
        diagram_summary=diagram_summary,
        components=components,
        trust_boundaries=trust_boundaries,
        vulnerabilities=vulnerabilities,
        overall_risk_score=_clamp_float(analysis.get("overall_risk_score"), 0.0, 10.0, default=0.0),
        executive_summary=str(analysis.get("executive_summary") or ""),
        critical_findings=[str(x) for x in (analysis.get("critical_findings") or []) if x],
        priority_actions=[str(x) for x in (analysis.get("priority_actions") or []) if x],
        mermaid_diagram=mermaid_diagram,
        detection_confidence_avg=_clamp_float(detection_confidence_avg, 0.0, 1.0, default=0.0),
        llm_provider_used=provider.name,
    )


# ---------------------------------------------------------------------------
# Optional, on-demand improved-diagram generation (user-requested in the UI).
# ---------------------------------------------------------------------------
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


__all__ = ["StrideEngineError", "run_pipeline", "generate_improved_diagram_svg"]
