"""Unit tests for app.exporters (json_exporter, markdown_exporter, pdf_exporter).

No network/mocking needed here -- these are pure, deterministic renderers over
a StrideReport. We build small "full" (multi-severity, multi-component) and
"empty" (no components/vulnerabilities) fixtures and assert on their outputs.
"""
from __future__ import annotations

import json

import pytest

from app.core.schemas import (
    ArchitectureComponent,
    ComponentType,
    DetectionSource,
    SeverityLevel,
    StrideCategory,
    StrideReport,
    StrideVulnerability,
    TrustBoundary,
)
from app.exporters.json_exporter import export_json
from app.exporters.markdown_exporter import export_markdown, render_markdown
from app.exporters.pdf_exporter import _escape, export_pdf, export_pdf_combined


def _component(comp_id: str, name: str, comp_type: ComponentType, **kwargs) -> ArchitectureComponent:
    return ArchitectureComponent(id=comp_id, name=name, type=comp_type, **kwargs)


def _vulnerability(
    severity: SeverityLevel,
    category: StrideCategory = StrideCategory.SPOOFING,
    title: str = "Sample vulnerability",
    affected_component_id: str = "comp-1",
    **kwargs,
) -> StrideVulnerability:
    defaults = dict(
        description="A sample description.",
        attack_vector="A sample attack vector.",
        impact="A sample impact.",
        countermeasures=["Do X", "Do Y", "Do Z"],
        implementation_priority=3,
    )
    defaults.update(kwargs)
    return StrideVulnerability(
        category=category,
        severity=severity,
        title=title,
        affected_component_id=affected_component_id,
        **defaults,
    )


def _full_report() -> StrideReport:
    """A report with 2 components and vulnerabilities across every severity."""
    components = [
        _component("comp-1", "Web App", ComponentType.COMPUTE, source=DetectionSource.YOLO, confidence=0.9),
        _component(
            "comp-2", "Postgres DB", ComponentType.DATABASE, source=DetectionSource.HYBRID,
            confidence=0.7, connected_to=["comp-1"],
        ),
    ]
    boundaries = [TrustBoundary(id="tb-1", name="Internet", boundary_type="internet", components_inside=["comp-1"])]
    vulnerabilities = [
        _vulnerability(SeverityLevel.CRITICAL, StrideCategory.SPOOFING, "Weak auth on Web App", "comp-1",
                        cve_references=["CVE-2023-0001"], cwe_references=["CWE-287"], implementation_priority=1),
        _vulnerability(SeverityLevel.HIGH, StrideCategory.INFORMATION_DISCLOSURE, "Unencrypted DB link", "comp-2",
                        implementation_priority=2),
        _vulnerability(SeverityLevel.MEDIUM, StrideCategory.TAMPERING, "Missing input validation", "comp-1"),
        _vulnerability(SeverityLevel.LOW, StrideCategory.REPUDIATION, "Insufficient audit logs", "comp-2"),
        _vulnerability(SeverityLevel.INFORMATIONAL, StrideCategory.DENIAL_OF_SERVICE, "No rate limiting info", "comp-1"),
    ]
    return StrideReport(
        diagram_summary="A simple 2-tier web application.",
        components=components,
        trust_boundaries=boundaries,
        vulnerabilities=vulnerabilities,
        overall_risk_score=7.8,
        executive_summary="High risk due to authentication and encryption gaps.",
        priority_actions=["Enforce MFA immediately", "Enable TLS for DB connections"],
        mermaid_diagram='graph LR\n    n_comp_1["Web App"]\n    n_comp_2[("Postgres DB")]\n    n_comp_1 --> n_comp_2',
        detection_confidence_avg=0.8,
        llm_provider_used="openai",
    )


def _empty_report() -> StrideReport:
    """A report with no components and no vulnerabilities -- the degenerate case."""
    return StrideReport(
        diagram_summary="",
        components=[],
        trust_boundaries=[],
        vulnerabilities=[],
        overall_risk_score=0.0,
        executive_summary="",
        mermaid_diagram='graph LR\n    empty["No components detected"]',
    )


class TestJsonExporter:
    def test_produces_non_empty_bytes(self):
        result = export_json(_full_report())
        assert isinstance(result, bytes)
        assert len(result) > 0

    def test_produces_valid_parseable_json(self):
        result = export_json(_full_report())
        data = json.loads(result.decode("utf-8"))
        assert data["overall_risk_score"] == 7.8
        assert len(data["components"]) == 2
        assert len(data["vulnerabilities"]) == 5

    def test_enums_serialize_as_plain_strings(self):
        data = json.loads(export_json(_full_report()).decode("utf-8"))
        assert data["components"][0]["type"] == "compute"
        assert data["components"][0]["source"] == "yolo"
        assert data["vulnerabilities"][0]["severity"] == "critical"
        assert data["vulnerabilities"][0]["category"] == "spoofing"

    def test_round_trips_into_equivalent_report(self):
        original = _full_report()
        data = json.loads(export_json(original).decode("utf-8"))
        rebuilt = StrideReport.model_validate(data)
        assert rebuilt.analysis_id == original.analysis_id
        assert rebuilt.overall_risk_score == original.overall_risk_score
        assert len(rebuilt.components) == len(original.components)
        assert len(rebuilt.vulnerabilities) == len(original.vulnerabilities)
        assert rebuilt.mermaid_diagram == original.mermaid_diagram

    def test_handles_empty_report(self):
        result = export_json(_empty_report())
        data = json.loads(result.decode("utf-8"))
        assert data["components"] == []
        assert data["vulnerabilities"] == []
        StrideReport.model_validate(data)  # must still validate cleanly


class TestMarkdownExporter:
    def test_produces_non_empty_string_and_bytes(self):
        text = render_markdown(_full_report())
        assert isinstance(text, str)
        assert len(text) > 0
        raw = export_markdown(_full_report())
        assert isinstance(raw, bytes)
        assert len(raw) > 0

    def test_export_bytes_decode_to_same_text_as_render(self):
        report = _full_report()
        assert export_markdown(report).decode("utf-8") == render_markdown(report)

    def test_contains_expected_section_headers(self):
        text = render_markdown(_full_report())
        for heading in [
            "# ArchGuard-AI",
            "## Pontuação Geral de Risco",
            "## Resumo do Diagrama",
            "## Resumo Executivo",
            "## Achados Críticos",
            "## Componentes da Arquitetura",
            "## Matriz STRIDE",
            "## Vulnerabilidades por Severidade",
            "## Plano de Ação Priorizado",
            "## Diagrama de Fluxo de Dados (Mermaid)",
        ]:
            assert heading in text, f"missing heading: {heading}"

    def test_contains_component_and_vulnerability_content(self):
        text = render_markdown(_full_report())
        assert "Web App" in text
        assert "Postgres DB" in text
        assert "Weak auth on Web App" in text
        assert "CVE-2023-0001" in text
        assert "CWE-287" in text

    def test_mermaid_diagram_embedded_in_fenced_block(self):
        text = render_markdown(_full_report())
        assert "```mermaid" in text
        assert 'n_comp_1["Web App"]' in text

    def test_severity_sections_ordered_most_to_least_severe(self):
        text = render_markdown(_full_report())
        idx_critical = text.index("### CRITICAL")
        idx_high = text.index("### HIGH")
        idx_medium = text.index("### MEDIUM")
        idx_low = text.index("### LOW")
        idx_info = text.index("### INFORMATIONAL")
        assert idx_critical < idx_high < idx_medium < idx_low < idx_info

    def test_risk_band_reflected_in_output(self):
        # 7.8 falls in the "critical" band per schemas.risk_band()
        text = render_markdown(_full_report())
        assert "(CRITICAL)" in text

    def test_empty_report_shows_placeholders(self):
        text = render_markdown(_empty_report())
        assert "Nenhum componente foi detectado." in text
        assert "Nenhuma vulnerabilidade foi identificada." in text
        assert "Nenhuma ação prioritária foi fornecida." in text
        # No severity section headers should appear since there are 0 vulns.
        assert "### CRITICAL" not in text

    def test_unresolved_component_id_falls_back_to_raw_id(self):
        report = _full_report()
        # Point a vulnerability at a component id that doesn't exist.
        report.vulnerabilities[0].affected_component_id = "comp-ghost"
        text = render_markdown(report)
        assert "comp-ghost" in text

    def test_unicode_content_round_trips_through_utf8_bytes(self):
        report = _full_report()
        report.executive_summary = "Risco crítico: exposição de dados sensíveis (café, ação)."
        raw = export_markdown(report)
        assert "Risco crítico" in raw.decode("utf-8")

    def test_template_resolves_independent_of_cwd(self, tmp_path, monkeypatch):
        # The Jinja2 loader must use an absolute path derived from __file__,
        # not a path relative to the process's current working directory.
        monkeypatch.chdir(tmp_path)
        text = render_markdown(_full_report())
        assert "# ArchGuard-AI" in text


class TestPdfExporter:
    def test_produces_pdf_magic_bytes(self):
        result = export_pdf(_full_report())
        assert isinstance(result, bytes)
        assert result[:5] == b"%PDF-"

    def test_produces_well_formed_pdf_trailer(self):
        result = export_pdf(_full_report())
        assert b"%%EOF" in result[-64:]

    def test_non_trivial_size_for_full_report(self):
        result = export_pdf(_full_report())
        assert len(result) > 1000

    def test_handles_empty_report_without_raising(self):
        result = export_pdf(_empty_report())
        assert result[:5] == b"%PDF-"
        assert len(result) > 0

    def test_handles_many_vulnerabilities_across_all_severities(self):
        report = _full_report()
        # Add a couple more per severity to exercise multi-row tables.
        report.vulnerabilities.append(
            _vulnerability(SeverityLevel.CRITICAL, StrideCategory.ELEVATION_OF_PRIVILEGE, "Second critical", "comp-2")
        )
        report.vulnerabilities.append(
            _vulnerability(SeverityLevel.HIGH, StrideCategory.DENIAL_OF_SERVICE, "Second high", "comp-1")
        )
        result = export_pdf(report)
        assert result[:5] == b"%PDF-"

    def test_html_like_special_characters_do_not_break_rendering(self):
        report = _full_report()
        report.vulnerabilities[0].title = 'XSS via <script>alert(1)</script> & friends'
        report.vulnerabilities[0].description = "Tom & Jerry <b>bold</b> not actually bold"
        report.components[0].name = "A & B <Gateway>"
        result = export_pdf(report)
        assert result[:5] == b"%PDF-"
        assert len(result) > 1000

    def test_pdf_with_diagram_bytes(self, fake_image_bytes):
        report = _full_report()
        result = export_pdf(
            report,
            diagram_bytes=fake_image_bytes,
            diagram_content_type="image/png",
        )
        assert result[:5] == b"%PDF-"
        assert len(result) > len(export_pdf(report))

    def test_handles_report_with_only_some_severities_present(self):
        # Only HIGH and LOW are present -- exercises the "skip severities with
        # zero vulnerabilities" branch for CRITICAL/MEDIUM/INFORMATIONAL.
        components = [_component("comp-1", "Web App", ComponentType.COMPUTE)]
        vulnerabilities = [
            _vulnerability(SeverityLevel.HIGH, StrideCategory.TAMPERING, "High only", "comp-1"),
            _vulnerability(SeverityLevel.LOW, StrideCategory.REPUDIATION, "Low only", "comp-1"),
        ]
        report = StrideReport(
            components=components,
            vulnerabilities=vulnerabilities,
            overall_risk_score=4.0,
            mermaid_diagram="graph LR\n    a[\"Web App\"]",
        )
        result = export_pdf(report)
        assert result[:5] == b"%PDF-"


class TestExportPdfCombined:
    def test_combined_pdf_contains_multiple_reports(self):
        report_a = _full_report()
        report_b = _full_report()
        report_b = report_b.model_copy(update={"analysis_id": "analysis-second"})
        combined = export_pdf_combined([(report_a, None, None), (report_b, None, None)])
        single = export_pdf(report_a)
        assert combined[:5] == b"%PDF-"
        assert len(combined) > len(single)


class TestEscapeHelper:
    def test_escapes_ampersand_first_to_avoid_double_escaping(self):
        assert _escape("A & B") == "A &amp; B"

    def test_escapes_angle_brackets(self):
        assert _escape("<script>") == "&lt;script&gt;"

    def test_ampersand_escaped_before_lt_gt_no_double_escape(self):
        # If '<' were escaped to '&lt;' before '&' escaping, the '&' in
        # '&lt;' would get re-escaped into '&amp;lt;'. Our implementation
        # escapes '&' first, so this must NOT happen.
        assert _escape("<") == "&lt;"
        assert "&amp;lt;" not in _escape("<")

    def test_none_input_returns_empty_string(self):
        assert _escape(None) == ""

    def test_empty_string_returns_empty_string(self):
        assert _escape("") == ""

    def test_plain_text_unchanged(self):
        assert _escape("Plain text, no markup.") == "Plain text, no markup."
