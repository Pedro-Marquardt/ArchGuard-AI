"""Unit tests for hybrid risk rubric."""
from __future__ import annotations

from app.core.risk_rubric import (
    blend_overall_risk,
    build_risk_assessment,
    compute_detection_quality,
)
from app.core.schemas import (
    ArchitectureComponent,
    ComponentType,
    DetectionFusionMeta,
    DetectionSource,
    SeverityLevel,
    StrideCategory,
    StrideVulnerability,
)


def _vuln(sev: SeverityLevel = SeverityLevel.HIGH) -> StrideVulnerability:
    return StrideVulnerability(
        category=StrideCategory.SPOOFING,
        severity=sev,
        title="Test",
        description="d",
        affected_component_id="c1",
        attack_vector="a",
        impact="i",
        countermeasures=["m1", "m2", "m3"],
        implementation_priority=1,
    )


def test_monoclasse_penalty_lowers_detection_quality():
    comps = [
        ArchitectureComponent(name=f"A{i}", type=ComponentType.ACTOR, confidence=0.9, source=DetectionSource.YOLO)
        for i in range(4)
    ]
    fusion = DetectionFusionMeta(yolo_count=4, combined_count=4, combined_avg_conf=0.9, vision_mode="complement")
    score = compute_detection_quality(comps, fusion)
    assert score < 0.5


def test_blend_hybrid_between_base_and_stride():
    final = blend_overall_risk(4.8, 7.0, -0.5, mode="hybrid")
    assert 4.5 < final < 7.0


def test_build_risk_assessment_populates_fields():
    comps = [ArchitectureComponent(name="GW", type=ComponentType.GATEWAY, confidence=0.9, source=DetectionSource.YOLO)]
    vulns = [_vuln()]
    ra = build_risk_assessment(
        components=comps,
        vulns=vulns,
        stride_matrix={c.value: 0 for c in StrideCategory} | {"spoofing": 1},
        stride_llm_score=7.0,
        fusion=None,
        rag_meta={"avg_relevance": 0.6, "chunks_in_prompt": 2, "queried_types": ["gateway"]},
        data_flows=[],
        trust_boundary_count=1,
        qualitative_adjustment=0.0,
        rubric_explanation="ok",
        confidence_in_analysis="medium",
        critical_findings=[],
        priority_actions=[],
        analysis_warnings=[],
    )
    assert 0 <= ra.overall_risk_score <= 10
    assert ra.stride_llm_score == 7.0
