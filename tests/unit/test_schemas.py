"""Unit tests for app.core.schemas — validation ranges and derived fields."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.schemas import (
    ArchitectureComponent,
    ComponentType,
    DetectionSource,
    SeverityLevel,
    StrideCategory,
    StrideReport,
    StrideVulnerability,
    TrustBoundary,
    risk_band,
    severity_weight,
)


def make_component(**overrides) -> ArchitectureComponent:
    defaults = dict(name="API Gateway", type=ComponentType.GATEWAY, confidence=0.8)
    defaults.update(overrides)
    return ArchitectureComponent(**defaults)


def make_vulnerability(**overrides) -> StrideVulnerability:
    defaults = dict(
        category=StrideCategory.SPOOFING,
        severity=SeverityLevel.HIGH,
        title="Weak authentication",
        description="Auth can be bypassed.",
        affected_component_id="comp-1",
        attack_vector="Credential stuffing",
        impact="Account takeover",
        countermeasures=["Enforce MFA", "Rate limit logins", "Use short-lived tokens"],
        implementation_priority=2,
    )
    defaults.update(overrides)
    return StrideVulnerability(**defaults)


class TestArchitectureComponent:
    def test_defaults(self):
        comp = make_component()
        assert comp.id.startswith("comp-")
        assert comp.source == DetectionSource.LLM_VISION
        assert comp.connected_to == []

    def test_confidence_out_of_range_rejected(self):
        with pytest.raises(ValidationError):
            make_component(confidence=1.5)
        with pytest.raises(ValidationError):
            make_component(confidence=-0.1)

    def test_bbox_roundtrip(self):
        comp = make_component(bbox=(1.0, 2.0, 3.0, 4.0))
        assert comp.bbox == (1.0, 2.0, 3.0, 4.0)


class TestTrustBoundary:
    def test_defaults(self):
        tb = TrustBoundary(name="Public Internet")
        assert tb.id.startswith("tb-")
        assert tb.components_inside == []


class TestStrideVulnerability:
    def test_valid_vulnerability(self):
        vuln = make_vulnerability()
        assert len(vuln.countermeasures) >= 3

    @pytest.mark.parametrize("countermeasures", [[], ["one"], ["one", "two"]])
    def test_requires_minimum_three_countermeasures(self, countermeasures):
        with pytest.raises(ValidationError):
            make_vulnerability(countermeasures=countermeasures)

    @pytest.mark.parametrize("priority", [0, 6, -1, 100])
    def test_priority_must_be_1_to_5(self, priority):
        with pytest.raises(ValidationError):
            make_vulnerability(implementation_priority=priority)

    @pytest.mark.parametrize("priority", [1, 2, 3, 4, 5])
    def test_priority_accepts_1_to_5(self, priority):
        vuln = make_vulnerability(implementation_priority=priority)
        assert vuln.implementation_priority == priority


class TestSeverityWeight:
    def test_ordering(self):
        assert severity_weight(SeverityLevel.CRITICAL) > severity_weight(SeverityLevel.HIGH)
        assert severity_weight(SeverityLevel.HIGH) > severity_weight(SeverityLevel.MEDIUM)
        assert severity_weight(SeverityLevel.MEDIUM) > severity_weight(SeverityLevel.LOW)
        assert severity_weight(SeverityLevel.LOW) > severity_weight(SeverityLevel.INFORMATIONAL)

    def test_accepts_raw_string(self):
        assert severity_weight("critical") == severity_weight(SeverityLevel.CRITICAL)


class TestRiskBand:
    @pytest.mark.parametrize(
        "score,expected",
        [(0.0, "low"), (2.4, "low"), (2.5, "medium"), (4.9, "medium"), (5.0, "high"), (7.4, "high"), (7.5, "critical"), (10.0, "critical")],
    )
    def test_bands(self, score, expected):
        assert risk_band(score) == expected


class TestStrideReport:
    def test_risk_score_bounds(self):
        with pytest.raises(ValidationError):
            StrideReport(overall_risk_score=10.1, executive_summary="e")
        with pytest.raises(ValidationError):
            StrideReport(overall_risk_score=-0.1, executive_summary="e")
        report = StrideReport(overall_risk_score=0.0, executive_summary="e")
        assert report.overall_risk_score == 0.0
        report = StrideReport(overall_risk_score=10.0, executive_summary="e")
        assert report.overall_risk_score == 10.0

    def test_detection_confidence_avg_bounds(self):
        with pytest.raises(ValidationError):
            StrideReport(overall_risk_score=1.0, executive_summary="e", detection_confidence_avg=1.1)

    def test_stride_matrix_is_derived_not_trusted(self):
        vuln = make_vulnerability(category=StrideCategory.TAMPERING)
        report = StrideReport(
            overall_risk_score=5.0,
            executive_summary="e",
            vulnerabilities=[vuln],
            stride_matrix={"garbage": 999},  # should be overwritten
        )
        assert report.stride_matrix["tampering"] == 1
        assert "garbage" not in report.stride_matrix
        assert sum(report.stride_matrix.values()) == 1

    def test_critical_findings_auto_derived_when_empty(self):
        critical_vuln = make_vulnerability(severity=SeverityLevel.CRITICAL, title="RCE via SSRF")
        low_vuln = make_vulnerability(severity=SeverityLevel.LOW, title="Verbose error message")
        report = StrideReport(
            overall_risk_score=8.0,
            executive_summary="e",
            vulnerabilities=[critical_vuln, low_vuln],
        )
        assert any("RCE via SSRF" in f for f in report.critical_findings)
        assert not any("Verbose error message" in f for f in report.critical_findings)

    def test_critical_findings_respected_when_provided(self):
        report = StrideReport(
            overall_risk_score=1.0,
            executive_summary="e",
            critical_findings=["Custom finding provided by engine"],
        )
        assert report.critical_findings == ["Custom finding provided by engine"]

    def test_risk_band_property(self):
        report = StrideReport(overall_risk_score=9.0, executive_summary="e")
        assert report.risk_band == "critical"

    def test_improved_diagram_svg_defaults_to_none(self):
        report = StrideReport(overall_risk_score=1.0, executive_summary="e")
        assert report.improved_diagram_svg is None
        assert report.improved_mermaid_diagram is None

    def test_improved_mermaid_diagram_roundtrips_through_json(self):
        mmd = 'graph LR\n    a["A"] --> b["B"]'
        report = StrideReport(overall_risk_score=1.0, executive_summary="e", improved_mermaid_diagram=mmd)
        restored = StrideReport.model_validate_json(report.model_dump_json())
        assert restored.improved_mermaid_diagram == mmd

    def test_improved_diagram_svg_roundtrips_through_json(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect/></svg>'
        report = StrideReport(overall_risk_score=1.0, executive_summary="e", improved_diagram_svg=svg)
        restored = StrideReport.model_validate_json(report.model_dump_json())
        assert restored.improved_diagram_svg == svg

    def test_json_roundtrip(self):
        comp = make_component()
        vuln = make_vulnerability(affected_component_id=comp.id)
        report = StrideReport(
            overall_risk_score=6.0,
            executive_summary="Summary",
            components=[comp],
            vulnerabilities=[vuln],
            mermaid_diagram="graph LR\nA-->B",
        )
        payload = report.model_dump_json()
        restored = StrideReport.model_validate_json(payload)
        assert restored.analysis_id == report.analysis_id
        assert restored.components[0].name == comp.name
        assert restored.vulnerabilities[0].title == vuln.title
