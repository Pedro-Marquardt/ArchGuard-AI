"""Deterministic risk rubric + blend with STRIDE LLM and CriticalityAgent."""
from __future__ import annotations

import os
from typing import Any, Optional

from ..config import risk_blend_mode
from .schemas import (
    ArchitectureComponent,
    ComponentType,
    DetectionFusionMeta,
    RiskAssessment,
    SeverityLevel,
    StrideVulnerability,
    risk_band,
    severity_weight,
)

_EXPECTED_STRIDE_BY_TYPE: dict[str, set[str]] = {
    "database": {"information_disclosure", "tampering"},
    "storage": {"information_disclosure", "tampering"},
    "gateway": {"spoofing", "denial_of_service"},
    "actor": {"spoofing", "repudiation"},
    "compute": {"tampering", "elevation_of_privilege"},
    "message_bus": {"tampering", "information_disclosure"},
}


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


def compute_detection_quality(
    components: list[ArchitectureComponent],
    fusion: Optional[DetectionFusionMeta],
) -> float:
    types = {c.type.value for c in components if c.type != ComponentType.UNKNOWN}
    class_cov = min(len(types) / 6.0, 1.0)
    fused_conf = fusion.combined_avg_conf if fusion else 0.75
    mode = (fusion.vision_mode if fusion else "full").lower()
    mode_score = {"complement": 1.0, "full": 0.7}.get(mode, 0.5)
    yolo_types = set()
    vis_types = set()
    if fusion:
        yolo_types = set(fusion.types_covered) - set(fusion.types_missing_before_vision or [])
        vis_types = set(fusion.types_covered) - yolo_types
    divergence = abs(len(yolo_types) - len(vis_types)) / 6.0
    div_score = 1.0 - min(divergence, 1.0)
    score = 0.40 * class_cov + 0.30 * fused_conf + 0.15 * mode_score + 0.15 * div_score
    if len(types) == 1 and len(components) >= 3:
        score *= 0.6
    return max(0.0, min(1.0, score))


def compute_rag_quality(rag_meta: dict[str, Any], components: list[ArchitectureComponent]) -> float:
    avg_rel = float(rag_meta.get("avg_relevance") or 0.0)
    chunks_in = int(rag_meta.get("chunks_in_prompt") or 0)
    comp_types = {c.type.value for c in components}
    queried = set(rag_meta.get("queried_types") or [])
    type_cov = len(comp_types & queried) / max(len(comp_types), 1) if comp_types else 0.0
    chunk_score = min(chunks_in / 3.0, 1.0) if chunks_in else 0.0
    return max(0.0, min(1.0, 0.50 * avg_rel + 0.30 * type_cov + 0.20 * chunk_score))


def compute_vuln_severity(vulns: list[StrideVulnerability]) -> float:
    if not vulns:
        return 0.0
    weighted_sum = sum(severity_weight(v.severity) for v in vulns)
    max_possible = len(vulns) * 4
    base = min(weighted_sum / max(max_possible, 1), 1.0)
    high_count = sum(
        1 for v in vulns if severity_weight(v.severity) >= severity_weight(SeverityLevel.HIGH)
    )
    ratio = high_count / len(vulns)
    return max(0.0, min(1.0, 0.7 * base + 0.3 * ratio))


def compute_stride_coverage(
    vulns: list[StrideVulnerability],
    stride_matrix: dict[str, int],
    components: list[ArchitectureComponent],
) -> float:
    pillars_with = sum(1 for v in stride_matrix.values() if v > 0)
    pillar_score = pillars_with / 6.0
    comp_types = {c.type.value for c in components if c.type != ComponentType.UNKNOWN}
    expected: set[str] = set()
    for t in comp_types:
        expected |= _EXPECTED_STRIDE_BY_TYPE.get(t, set())
    found_cats = {v.category.value for v in vulns}
    expected_score = len(expected & found_cats) / max(len(expected), 1) if expected else 1.0
    density = min(len(vulns) / max(len(components), 1) / 2.0, 1.0)
    return max(0.0, min(1.0, 0.50 * pillar_score + 0.30 * expected_score + 0.20 * density))


def compute_exposure(
    components: list[ArchitectureComponent],
    data_flows: list[dict],
    trust_boundary_count: int,
) -> float:
    score = 0.0
    if any(c.type in (ComponentType.GATEWAY, ComponentType.ACTOR) for c in components):
        score += 0.3
    if any(c.trust_level == "internet-facing" for c in components):
        score += 0.2
    if trust_boundary_count >= 2:
        score += 0.2
    if data_flows:
        score += 0.2
    return max(0.0, min(1.0, score))


def compute_risk_base(
    detection: float,
    rag: float,
    vuln: float,
    stride_cov: float,
    exposure: float,
) -> float:
    w_vuln = _env_float("RISK_WEIGHT_VULN", 0.45)
    w_exp = _env_float("RISK_WEIGHT_EXPOSURE", 0.20)
    w_stride = 0.15
    w_det = 0.10
    w_rag = 0.10
    total_w = w_vuln + w_exp + w_stride + w_det + w_rag
    blended = (
        w_vuln * vuln + w_exp * exposure + w_stride * stride_cov + w_det * detection + w_rag * rag
    ) / total_w
    return max(0.0, min(10.0, 10.0 * blended))


def blend_overall_risk(
    risk_base_0_10: float,
    stride_llm_score: float,
    qualitative_adjustment: float,
    mode: Optional[str] = None,
) -> float:
    blend = mode or risk_blend_mode()
    qmax = _env_float("RISK_QUALITATIVE_MAX", 1.5)
    adj = max(-qmax, min(qmax, qualitative_adjustment))
    if blend == "llm_stride" or blend == "llm_only":
        final = stride_llm_score
    elif blend == "rubric_only" or blend == "deterministic" or blend == "agent_only":
        final = risk_base_0_10 + adj
    else:
        final = (
            0.55 * risk_base_0_10
            + 0.25 * stride_llm_score
            + 0.20 * (risk_base_0_10 + adj)
        )
    return max(0.0, min(10.0, final))


def build_risk_assessment(
    *,
    components: list[ArchitectureComponent],
    vulns: list[StrideVulnerability],
    stride_matrix: dict[str, int],
    stride_llm_score: float,
    fusion: Optional[DetectionFusionMeta],
    rag_meta: dict[str, Any],
    data_flows: list[dict],
    trust_boundary_count: int,
    qualitative_adjustment: float,
    rubric_explanation: str,
    confidence_in_analysis: str,
    critical_findings: list[str],
    priority_actions: list[str],
    analysis_warnings: list[str],
    blend_mode: Optional[str] = None,
) -> RiskAssessment:
    det = compute_detection_quality(components, fusion)
    rag = compute_rag_quality(rag_meta, components)
    vuln = compute_vuln_severity(vulns)
    stride_cov = compute_stride_coverage(vulns, stride_matrix, components)
    exposure = compute_exposure(components, data_flows, trust_boundary_count)
    base = compute_risk_base(det, rag, vuln, stride_cov, exposure)
    mode = blend_mode or risk_blend_mode()
    final = blend_overall_risk(base, stride_llm_score, qualitative_adjustment, mode)
    return RiskAssessment(
        detection_quality_score=round(det, 4),
        rag_quality_score=round(rag, 4),
        vuln_severity_score=round(vuln, 4),
        stride_coverage_score=round(stride_cov, 4),
        exposure_score=round(exposure, 4),
        risk_base_0_10=round(base, 2),
        stride_llm_score=round(stride_llm_score, 2),
        qualitative_adjustment=round(qualitative_adjustment, 2),
        overall_risk_score=round(final, 2),
        risk_band=risk_band(final),
        blend_mode=mode,
        rubric_explanation=rubric_explanation,
        confidence_in_analysis=confidence_in_analysis,
        critical_findings=critical_findings,
        priority_actions=priority_actions,
        analysis_warnings=analysis_warnings,
    )


__all__ = [
    "compute_detection_quality",
    "compute_rag_quality",
    "compute_vuln_severity",
    "compute_stride_coverage",
    "compute_exposure",
    "compute_risk_base",
    "blend_overall_risk",
    "build_risk_assessment",
]
