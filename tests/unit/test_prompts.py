"""Unit tests for app.core.prompts (LLM prompt template builders).

Pure string-building functions, no mocks needed -- verifies the inviolable
scope guardrail is present in every system prompt, that the JSON contract
documented in STRIDE_ANALYSIS_SYSTEM_PROMPT matches what stride_engine.py
actually parses (component_enrichment, data_flows, vulnerabilities, ...),
and that user-turn prompt builders correctly interpolate their inputs.
"""
from __future__ import annotations

from app.core.prompts import (
    ANALYSIS_PERSPECTIVE_INSTRUCTION,
    COMPONENT_DETECTION_SYSTEM_PROMPT,
    DIAGRAM_IMPROVEMENT_SYSTEM_PROMPT,
    LANGUAGE_INSTRUCTION,
    SCOPE_GUARDRAIL,
    STRIDE_ANALYSIS_SYSTEM_PROMPT,
    STRIDE_DFD_APPLICABILITY,
    TEXT_COMPONENT_EXTRACTION_SYSTEM_PROMPT,
    TRUST_BOUNDARY_HEURISTIC,
    build_component_detection_prompt,
    build_diagram_improvement_prompt,
    build_rag_query,
    build_stride_analysis_prompt,
    build_text_component_extraction_prompt,
)


class TestScopeGuardrail:
    def test_guardrail_mentions_source_code_prohibition(self):
        assert "source code" in SCOPE_GUARDRAIL.lower()

    def test_guardrail_present_in_component_detection_prompt(self):
        assert SCOPE_GUARDRAIL in COMPONENT_DETECTION_SYSTEM_PROMPT

    def test_guardrail_present_in_text_extraction_prompt(self):
        assert SCOPE_GUARDRAIL in TEXT_COMPONENT_EXTRACTION_SYSTEM_PROMPT

    def test_guardrail_present_in_stride_analysis_prompt(self):
        assert SCOPE_GUARDRAIL in STRIDE_ANALYSIS_SYSTEM_PROMPT

    def test_guardrail_present_in_diagram_improvement_prompt(self):
        assert SCOPE_GUARDRAIL in DIAGRAM_IMPROVEMENT_SYSTEM_PROMPT


class TestLanguageInstruction:
    def test_instruction_requires_brazilian_portuguese(self):
        assert "Brazilian Portuguese" in LANGUAGE_INSTRUCTION
        assert "pt-BR" in LANGUAGE_INSTRUCTION

    def test_instruction_preserves_fixed_english_enum_values(self):
        for enum_value in ("spoofing", "denial_of_service", "critical", "informational"):
            assert enum_value in LANGUAGE_INSTRUCTION

    def test_instruction_present_in_component_detection_prompt(self):
        assert LANGUAGE_INSTRUCTION in COMPONENT_DETECTION_SYSTEM_PROMPT

    def test_instruction_present_in_text_extraction_prompt(self):
        assert LANGUAGE_INSTRUCTION in TEXT_COMPONENT_EXTRACTION_SYSTEM_PROMPT

    def test_instruction_present_in_stride_analysis_prompt(self):
        assert LANGUAGE_INSTRUCTION in STRIDE_ANALYSIS_SYSTEM_PROMPT

    def test_instruction_present_in_diagram_improvement_prompt(self):
        assert LANGUAGE_INSTRUCTION in DIAGRAM_IMPROVEMENT_SYSTEM_PROMPT


class TestComponentDetectionPrompt:
    def test_system_prompt_requests_json_only(self):
        assert "JSON" in COMPONENT_DETECTION_SYSTEM_PROMPT

    def test_system_prompt_lists_all_six_classes(self):
        for cls in ("actor", "gateway", "compute", "database", "storage", "message_bus"):
            assert cls in COMPONENT_DETECTION_SYSTEM_PROMPT

    def test_build_component_detection_prompt_mentions_json_array(self):
        prompt = build_component_detection_prompt()
        assert "JSON array" in prompt
        assert "connected_to" in prompt


class TestTextComponentExtractionPrompt:
    def test_prompt_includes_each_hint(self):
        hints = ["Load Balancer", "App Server", "Postgres DB"]
        prompt = build_text_component_extraction_prompt(hints)
        for hint in hints:
            assert hint in prompt

    def test_prompt_requests_json_array(self):
        prompt = build_text_component_extraction_prompt(["Some Label"])
        assert "JSON array" in prompt

    def test_empty_hints_still_produces_valid_prompt(self):
        prompt = build_text_component_extraction_prompt([])
        assert isinstance(prompt, str)
        assert len(prompt) > 0


class TestStrideAnalysisSystemPrompt:
    def test_requires_minimum_three_countermeasures(self):
        assert "at least 3" in STRIDE_ANALYSIS_SYSTEM_PROMPT

    def test_documents_data_flows_field(self):
        # This field is consumed by stride_engine.run_pipeline's Mermaid
        # generation step (analysis.get("data_flows")) -- must be documented
        # in the JSON contract the LLM is asked to follow, or the model will
        # never populate it.
        assert '"data_flows"' in STRIDE_ANALYSIS_SYSTEM_PROMPT
        assert "from_id" in STRIDE_ANALYSIS_SYSTEM_PROMPT
        assert "to_id" in STRIDE_ANALYSIS_SYSTEM_PROMPT

    def test_documents_all_json_contract_fields_used_by_stride_engine(self):
        # Every key that app/core/stride_engine.py's _run_stride_analysis /
        # run_pipeline reads from the parsed JSON must appear in the schema
        # description, or the contract has silently drifted out of sync.
        expected_fields = [
            "diagram_summary",
            "trust_boundaries",
            "component_enrichment",
            "data_flows",
            "vulnerabilities",
            "overall_risk_score",
            "executive_summary",
            "critical_findings",
            "priority_actions",
        ]
        for field in expected_fields:
            assert f'"{field}"' in STRIDE_ANALYSIS_SYSTEM_PROMPT

    def test_documents_all_six_stride_categories(self):
        for cat in (
            "spoofing",
            "tampering",
            "repudiation",
            "information_disclosure",
            "denial_of_service",
            "elevation_of_privilege",
        ):
            assert cat in STRIDE_ANALYSIS_SYSTEM_PROMPT

    def test_documents_all_severity_levels(self):
        for sev in ("critical", "high", "medium", "low", "informational"):
            assert sev in STRIDE_ANALYSIS_SYSTEM_PROMPT

    def test_includes_trust_boundary_heuristic(self):
        assert TRUST_BOUNDARY_HEURISTIC in STRIDE_ANALYSIS_SYSTEM_PROMPT

    def test_includes_stride_dfd_applicability_table(self):
        assert STRIDE_DFD_APPLICABILITY in STRIDE_ANALYSIS_SYSTEM_PROMPT

    def test_includes_analysis_perspective_instruction(self):
        assert ANALYSIS_PERSPECTIVE_INSTRUCTION in STRIDE_ANALYSIS_SYSTEM_PROMPT


class TestBuildStrideAnalysisPrompt:
    def test_includes_component_details(self):
        components = [
            {"id": "comp-1", "name": "Gateway", "type": "gateway", "trust_level": "internet-facing", "connected_to": []}
        ]
        prompt = build_stride_analysis_prompt(components, [])
        assert "comp-1" in prompt
        assert "Gateway" in prompt
        assert "gateway" in prompt

    def test_no_components_uses_placeholder(self):
        prompt = build_stride_analysis_prompt([], [])
        assert "no components were detected" in prompt

    def test_includes_rag_context_chunks(self):
        prompt = build_stride_analysis_prompt([], ["Chunk about spoofing attacks."])
        assert "Chunk about spoofing attacks." in prompt

    def test_no_rag_context_uses_placeholder(self):
        prompt = build_stride_analysis_prompt([], [])
        assert "no additional STRIDE knowledge-base context" in prompt

    def test_diagram_summary_hint_included_when_provided(self):
        prompt = build_stride_analysis_prompt([], [], diagram_summary_hint="diagram.png")
        assert "diagram.png" in prompt

    def test_no_hint_omits_context_hint_line(self):
        prompt = build_stride_analysis_prompt([], [])
        assert "Context hint:" not in prompt


class TestBuildRagQuery:
    def test_includes_component_type_names(self):
        components = [{"id": "comp-1", "type": "database"}, {"id": "comp-2", "type": "message_bus"}]
        query = build_rag_query(components)
        assert "database" in query
        assert "message bus" in query  # underscores replaced with spaces for readability

    def test_empty_components_uses_generic_fallback(self):
        query = build_rag_query([])
        assert "generic cloud/software architecture" in query

    def test_deduplicates_repeated_types(self):
        components = [{"id": "comp-1", "type": "compute"}, {"id": "comp-2", "type": "compute"}]
        query = build_rag_query(components)
        assert query.count("compute") == 1

    def test_mentions_stride_categories(self):
        query = build_rag_query([{"id": "comp-1", "type": "actor"}])
        assert "spoofing" in query.lower()
        assert "denial of service" in query.lower()


class TestDiagramImprovementSystemPrompt:
    def test_requires_svg_only_output(self):
        assert "<svg" in DIAGRAM_IMPROVEMENT_SYSTEM_PROMPT
        assert "</svg>" in DIAGRAM_IMPROVEMENT_SYSTEM_PROMPT

    def test_forbids_markdown_fences_and_extra_text(self):
        assert "No markdown code fences" in DIAGRAM_IMPROVEMENT_SYSTEM_PROMPT

    def test_requires_self_contained_no_external_resources(self):
        assert "external resource" in DIAGRAM_IMPROVEMENT_SYSTEM_PROMPT

    def test_requires_viewbox_and_dimensions(self):
        assert "viewBox" in DIAGRAM_IMPROVEMENT_SYSTEM_PROMPT
        assert "width" in DIAGRAM_IMPROVEMENT_SYSTEM_PROMPT
        assert "height" in DIAGRAM_IMPROVEMENT_SYSTEM_PROMPT


class TestBuildDiagramImprovementPrompt:
    def test_includes_component_details(self):
        components = [
            {"id": "comp-1", "name": "Gateway", "type": "gateway", "trust_level": "internet-facing", "connected_to": []}
        ]
        prompt = build_diagram_improvement_prompt(components, [], [])
        assert "comp-1" in prompt
        assert "Gateway" in prompt

    def test_no_components_uses_placeholder(self):
        prompt = build_diagram_improvement_prompt([], [], [])
        assert "no components were detected" in prompt

    def test_includes_trust_boundaries(self):
        boundaries = [{"name": "DMZ", "boundary_type": "network", "components_inside": ["comp-1"]}]
        prompt = build_diagram_improvement_prompt([], [], boundaries)
        assert "DMZ" in prompt
        assert "comp-1" in prompt

    def test_no_trust_boundaries_uses_placeholder(self):
        prompt = build_diagram_improvement_prompt([], [], [])
        assert "no trust boundaries were identified" in prompt

    def test_includes_countermeasures_from_vulnerabilities(self):
        vulnerabilities = [
            {
                "severity": "high",
                "title": "SQL Injection",
                "affected_component_id": "comp-1",
                "countermeasures": ["Use parameterized queries", "Add a WAF", "Input validation"],
            }
        ]
        prompt = build_diagram_improvement_prompt([], vulnerabilities, [])
        assert "SQL Injection" in prompt
        assert "Use parameterized queries" in prompt
        assert "Add a WAF" in prompt

    def test_no_vulnerabilities_uses_placeholder(self):
        prompt = build_diagram_improvement_prompt([], [], [])
        assert "no vulnerabilities were identified" in prompt

    def test_diagram_summary_included_when_provided(self):
        prompt = build_diagram_improvement_prompt([], [], [], diagram_summary="A simple web app.")
        assert "A simple web app." in prompt

    def test_no_summary_omits_summary_line(self):
        prompt = build_diagram_improvement_prompt([], [], [])
        assert "Original architecture summary:" not in prompt
