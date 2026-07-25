"""YOLO-first detection fused with complement LLM vision."""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from loguru import logger

from ..config import yolo_lock_threshold
from ..llm.base import LLMProvider
from .image_loader import LoadedDiagram
from .prompts import (
    COMPONENT_DETECTION_COMPLEMENT_SYSTEM_PROMPT,
    COMPONENT_DETECTION_SYSTEM_PROMPT,
    TEXT_COMPONENT_EXTRACTION_SYSTEM_PROMPT,
    build_component_detection_complement_prompt,
    build_component_detection_prompt,
    build_text_component_extraction_prompt,
)
from .schemas import (
    ArchitectureComponent,
    ComponentType,
    DetectionFusionMeta,
    DetectionSource,
)
from .vision_detector import YoloDetector

_LLM_COMPONENT_CONFIDENCE = 0.75
_ALL_TYPES = frozenset(
    {"actor", "gateway", "compute", "database", "storage", "message_bus"}
)
_TYPE_ALIASES = {"message bus": "message_bus", "messagebus": "message_bus"}
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)
_JSON_DECODER = json.JSONDecoder()

_YOLO_CLASS_DISPLAY_NAMES_PT = {
    "actor": "Ator",
    "gateway": "Gateway",
    "compute": "Computação",
    "database": "Banco de Dados",
    "storage": "Armazenamento",
    "message_bus": "Barramento de Mensagens",
}


class DetectionFusionError(Exception):
    """Raised when fused detection cannot produce components."""


def _extract_json(text: str) -> Any:
    text = (text or "").strip()
    candidates: list[str] = []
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
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError as exc:
            last_error = exc
    for candidate in candidates:
        try:
            value, _end = _JSON_DECODER.raw_decode(candidate)
            return value
        except json.JSONDecodeError as exc:
            last_error = exc
    raise ValueError(f"Could not parse JSON from LLM response (last error: {last_error}).")


def _coerce_component_type(raw: str) -> ComponentType:
    normalized = (raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    normalized = _TYPE_ALIASES.get((raw or "").strip().lower(), normalized)
    try:
        return ComponentType(normalized)
    except ValueError:
        return ComponentType.UNKNOWN


def _yolo_to_component(detection) -> ArchitectureComponent:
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


def _bbox_iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def _vision_detect(
    diagram: LoadedDiagram,
    provider: LLMProvider,
    *,
    complement_locked: list[ArchitectureComponent] | None = None,
    missing_types: list[str] | None = None,
    full: bool = False,
) -> list[ArchitectureComponent]:
    if diagram.has_image:
        if full or not complement_locked:
            raw = provider.vision(
                system=COMPONENT_DETECTION_SYSTEM_PROMPT,
                prompt=build_component_detection_prompt(),
                image_bytes=diagram.to_png_bytes(),
                media_type="image/png",
            )
        else:
            raw = provider.vision(
                system=COMPONENT_DETECTION_COMPLEMENT_SYSTEM_PROMPT,
                prompt=build_component_detection_complement_prompt(complement_locked, missing_types or []),
                image_bytes=diagram.to_png_bytes(),
                media_type="image/png",
            )
    elif diagram.text_hints:
        raw = provider.chat(
            system=TEXT_COMPONENT_EXTRACTION_SYSTEM_PROMPT,
            prompt=build_text_component_extraction_prompt(diagram.text_hints),
        )
    else:
        raise DetectionFusionError("Diagram has neither image nor text hints.")

    try:
        parsed = _extract_json(raw)
    except ValueError as exc:
        raise DetectionFusionError(f"LLM component detection did not return valid JSON: {exc}") from exc
    if not isinstance(parsed, list):
        raise DetectionFusionError("LLM component detection JSON was not a list.")
    source = DetectionSource.LLM_VISION if full or not complement_locked else DetectionSource.HYBRID
    return [_dict_to_component(item, source=source) for item in parsed if isinstance(item, dict)]


def _dedupe_vision_against_yolo(
    yolo_components: list[ArchitectureComponent],
    vision_components: list[ArchitectureComponent],
) -> list[ArchitectureComponent]:
    kept: list[ArchitectureComponent] = []
    for vis in vision_components:
        if vis.bbox is None:
            dup = any(
                y.type == vis.type and y.bbox is None for y in yolo_components
            )
            if dup and len([y for y in yolo_components if y.type == vis.type]) >= 1:
                continue
            kept.append(vis)
            continue
        overlap = False
        for y in yolo_components:
            if y.bbox is None:
                continue
            if _bbox_iou(vis.bbox, y.bbox) >= 0.5:
                overlap = True
                break
        if not overlap:
            kept.append(vis)
    return kept


def run_detection_fusion(
    diagram: LoadedDiagram,
    provider: LLMProvider,
    yolo: Optional[YoloDetector],
    conf_threshold: float,
) -> tuple[list[ArchitectureComponent], float, DetectionSource, DetectionFusionMeta, dict[str, Any]]:
    """YOLO first, then vision complement for gaps; merge into one component list."""
    lock_thr = yolo_lock_threshold()
    yolo_components: list[ArchitectureComponent] = []
    yolo_avg_conf = 0.0
    vision_mode = "full"
    vision_components: list[ArchitectureComponent] = []

    if yolo is not None and diagram.has_image:
        result = yolo.detect(diagram.to_numpy_bgr(), conf_threshold=conf_threshold)
        yolo_avg_conf = result.avg_confidence
        yolo_components = [_yolo_to_component(d) for d in result.detections]
        locked = [c for c in yolo_components if c.confidence >= lock_thr]
        types_present = {c.type.value for c in yolo_components if c.type != ComponentType.UNKNOWN}
        missing = sorted(_ALL_TYPES - types_present)

        if locked and missing:
            vision_mode = "complement"
            try:
                vision_components = _vision_detect(
                    diagram=diagram,
                    provider=provider,
                    complement_locked=locked,
                    missing_types=missing,
                )
                vision_components = _dedupe_vision_against_yolo(yolo_components, vision_components)
                if not vision_components and missing:
                    logger.info("Vision complement returned empty; retrying full detection once.")
                    vision_mode = "full"
                    vision_components = _vision_detect(diagram=diagram, provider=provider, full=True)
                    vision_components = _dedupe_vision_against_yolo(yolo_components, vision_components)
            except (ValueError, DetectionFusionError) as exc:
                logger.warning(f"Vision complement failed ({exc}); falling back to full vision.")
                vision_mode = "full"
                vision_components = _vision_detect(diagram=diagram, provider=provider, full=True)
        elif not yolo_components:
            vision_mode = "full"
            vision_components = _vision_detect(diagram=diagram, provider=provider, full=True)
        elif missing:
            vision_mode = "complement"
            vision_components = _vision_detect(
                diagram=diagram,
                provider=provider,
                complement_locked=yolo_components,
                missing_types=missing,
            )
            vision_components = _dedupe_vision_against_yolo(yolo_components, vision_components)
    else:
        vision_mode = "full"
        vision_components = _vision_detect(diagram=diagram, provider=provider, full=True)

    if yolo_components and vision_components:
        components = yolo_components + vision_components
        source = DetectionSource.HYBRID
    elif yolo_components:
        components = yolo_components
        source = DetectionSource.YOLO
    else:
        components = vision_components
        source = DetectionSource.LLM_VISION

    if not components:
        raise DetectionFusionError("No components detected after YOLO + vision fusion.")

    yolo_confs = [c.confidence for c in yolo_components]
    vis_confs = [c.confidence for c in vision_components]
    combined_conf = (
        (sum(yolo_confs) + sum(vis_confs)) / len(components) if components else 0.0
    )

    types_covered = sorted({c.type.value for c in components if c.type != ComponentType.UNKNOWN})
    types_before = sorted({c.type.value for c in yolo_components if c.type != ComponentType.UNKNOWN})
    meta = DetectionFusionMeta(
        yolo_count=len(yolo_components),
        vision_count=len(vision_components),
        combined_count=len(components),
        yolo_avg_conf=round(yolo_avg_conf, 4),
        vision_avg_conf=round(sum(vis_confs) / len(vis_confs), 4) if vis_confs else 0.0,
        combined_avg_conf=round(combined_conf, 4),
        yolo_lock_threshold=lock_thr,
        locked_yolo_count=len([c for c in yolo_components if c.confidence >= lock_thr]),
        vision_mode=vision_mode,
        types_covered=types_covered,
        types_missing_before_vision=sorted(_ALL_TYPES - set(types_before)),
    )
    trace_payload = {
        "source": source.value,
        "vision_mode": vision_mode,
        "yolo_count": meta.yolo_count,
        "vision_count": meta.vision_count,
        "combined_count": meta.combined_count,
        "yolo_avg_conf": meta.yolo_avg_conf,
        "combined_avg_conf": meta.combined_avg_conf,
        "locked_yolo_count": meta.locked_yolo_count,
        "types_covered": types_covered,
    }
    return components, combined_conf, source, meta, trace_payload


__all__ = ["DetectionFusionError", "run_detection_fusion"]
