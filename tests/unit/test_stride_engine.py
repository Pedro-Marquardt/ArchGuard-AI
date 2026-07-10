"""Unit tests for app.core.stride_engine (the central STRIDE pipeline orchestrator).

Everything is mocked/stubbed: no real network calls, no real ONNX inference, no
real ChromaDB server. Covers the 3 required detection paths from the Phase 5
checkpoint (YOLO-confident / LLM fallback / hybrid) plus the XML text-only path,
RAG-context injection/resilience, and the tolerant JSON/enum parsing helpers.
"""
from __future__ import annotations

import io
import json
import re
from typing import Any, Callable, Optional, Union
from unittest.mock import MagicMock

import pytest
from PIL import Image

from app.core.image_loader import LoadedDiagram
from app.core.schemas import (
    ArchitectureComponent,
    ComponentType,
    DetectionSource,
    SeverityLevel,
    StrideCategory,
    StrideReport,
)
from app.core.pipeline_trace import PIPELINE_PHASE_LABELS, RagChunkHit, RagMultiQueryResult
from app.core.stride_engine import (
    StrideEngineError,
    _apply_component_enrichment,
    _clamp_float,
    _clamp_int,
    _coerce_category,
    _coerce_component_type,
    _coerce_countermeasures,
    _coerce_severity,
    _detect_components,
    _extract_json,
    _extract_svg,
    _llm_detect_components,
    _parse_trust_boundaries,
    _parse_vulnerabilities,
    generate_improved_diagram_svg,
    generate_improved_mermaid_diagram,
    run_pipeline,
)
from app.core.vision_detector import Detection, DetectionResult
from app.llm.base import LLMProvider

ChatOrVisionResponse = Union[str, Callable[[str, str], str]]


def _png_bytes(width: int = 800, height: int = 600) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=(255, 255, 255)).save(buf, format="PNG")
    return buf.getvalue()


class FakeProvider(LLMProvider):
    """Minimal LLMProvider stub with canned/callable responses + call tracking."""

    def __init__(
        self,
        provider_name: str = "fake",
        chat_response: ChatOrVisionResponse = "[]",
        vision_response: ChatOrVisionResponse = "[]",
    ):
        self._name = provider_name
        self.chat_response = chat_response
        self.vision_response = vision_response
        self.chat_calls: list[dict] = []
        self.vision_calls: list[dict] = []

    def chat(self, system: str, prompt: str, temperature: float = 0.2, max_tokens: int = 4096) -> str:
        self.chat_calls.append({"system": system, "prompt": prompt, "temperature": temperature, "max_tokens": max_tokens})
        return self.chat_response(system, prompt) if callable(self.chat_response) else self.chat_response

    def vision(self, system: str, prompt: str, image_bytes: bytes, media_type: str = "image/png") -> str:
        self.vision_calls.append(
            {"system": system, "prompt": prompt, "image_bytes": image_bytes, "media_type": media_type}
        )
        return self.vision_response(system, prompt) if callable(self.vision_response) else self.vision_response

    def embeddings(self, texts: list[str]) -> list[list[float]]:
        return [[0.0, 0.0, 0.0] for _ in texts]

    @property
    def name(self) -> str:
        return self._name


def _make_yolo_result(detections=None, avg_confidence: float = 0.0, needs_llm_fallback: bool = True) -> DetectionResult:
    return DetectionResult(detections=detections or [], avg_confidence=avg_confidence, needs_llm_fallback=needs_llm_fallback)


def _make_yolo_mock(result: DetectionResult, conf_threshold: float = 0.4) -> MagicMock:
    yolo = MagicMock()
    yolo.conf_threshold = conf_threshold
    yolo.detect.return_value = result
    return yolo


VALID_STRIDE_JSON = {
    "diagram_summary": "A web app with a gateway, compute and database tier.",
    "trust_boundaries": [{"name": "Internet", "boundary_type": "internet", "components_inside": []}],
    "component_enrichment": [],
    "data_flows": [],
    "vulnerabilities": [
        {
            "category": "spoofing",
            "severity": "high",
            "title": "Weak gateway auth",
            "description": "desc",
            "affected_component_id": "",
            "attack_vector": "vector",
            "impact": "impact",
            "countermeasures": ["Use mTLS", "Rotate tokens", "Enforce MFA"],
            "cve_references": [],
            "cwe_references": ["CWE-287"],
            "implementation_priority": 1,
        }
    ],
    "overall_risk_score": 6.5,
    "executive_summary": "Moderate risk overall.",
    "critical_findings": [],
    "priority_actions": ["Fix gateway auth"],
}

_COMPONENT_ID_IN_PROMPT_RE = re.compile(r"id: (comp-[0-9a-f]+)")


def _first_component_id_from_prompt(prompt: str) -> Optional[str]:
    match = _COMPONENT_ID_IN_PROMPT_RE.search(prompt)
    return match.group(1) if match else None


def _stride_response_for(component_id: str) -> str:
    payload = json.loads(json.dumps(VALID_STRIDE_JSON))
    payload["vulnerabilities"][0]["affected_component_id"] = component_id
    payload["trust_boundaries"][0]["components_inside"] = [component_id]
    return json.dumps(payload)


def make_full_pipeline_provider(
    detection_components: Optional[list[dict]] = None, provider_name: str = "openai"
) -> FakeProvider:
    """Provider whose chat() serves the main STRIDE analysis call (detected via a
    system-prompt fingerprint) and whose chat()/vision() both serve component
    detection calls (text-only / image fallback) with the same canned payload."""

    def responder(system: str, prompt: str) -> str:
        if "senior application security engineer" in system:
            comp_id = _first_component_id_from_prompt(prompt) or "comp-unknown"
            return _stride_response_for(comp_id)
        return json.dumps(detection_components or [])

    return FakeProvider(provider_name=provider_name, chat_response=responder, vision_response=responder)


# ---------------------------------------------------------------------------
# _extract_json
# ---------------------------------------------------------------------------
class TestExtractJson:
    def test_plain_json_object(self):
        assert _extract_json('{"a": 1}') == {"a": 1}

    def test_plain_json_array(self):
        assert _extract_json('[{"a": 1}]') == [{"a": 1}]

    def test_json_wrapped_in_fenced_code_block_with_language_tag(self):
        assert _extract_json('```json\n{"a": 1}\n```') == {"a": 1}

    def test_json_wrapped_in_plain_fence_without_language_tag(self):
        assert _extract_json('```\n{"a": 1}\n```') == {"a": 1}

    def test_json_object_with_leading_and_trailing_prose(self):
        text = 'Here is the result:\n{"a": 1}\nHope this helps!'
        assert _extract_json(text) == {"a": 1}

    def test_json_array_with_leading_prose(self):
        text = 'Sure thing, here you go:\n[{"a": 1}, {"b": 2}]'
        assert _extract_json(text) == [{"a": 1}, {"b": 2}]

    def test_unparseable_text_raises_value_error(self):
        with pytest.raises(ValueError):
            _extract_json("this is not json at all")

    def test_empty_string_raises_value_error(self):
        with pytest.raises(ValueError):
            _extract_json("")

    def test_trailing_extra_data_after_fenced_json_is_tolerated(self):
        # Regression test: LLM ignored the "JSON only" instruction and added
        # prose after a complete, well-formed object. json.loads alone raises
        # "Extra data"; raw_decode should recover the first complete value.
        text = '```json\n{"a": 1, "b": [1, 2]}\n```\nHope this analysis helps!'
        assert _extract_json(text) == {"a": 1, "b": [1, 2]}

    def test_trailing_extra_data_without_any_fence_is_tolerated(self):
        text = '{"a": 1}\nSome trailing commentary the model was not asked for.'
        assert _extract_json(text) == {"a": 1}

    def test_truncated_response_error_mentions_max_tokens_hint(self):
        # Response cut off mid-string (as happens when max_tokens is too low
        # for a large STRIDE JSON report): opening fence, no closing fence.
        text = '```json\n{"diagram_summary": "The architecture consists of an incomplete'
        with pytest.raises(ValueError, match="max_tokens"):
            _extract_json(text)

    def test_complete_response_does_not_trigger_truncation_hint(self):
        with pytest.raises(ValueError) as exc_info:
            _extract_json("this is not json at all, no fences here")
        assert "max_tokens" not in str(exc_info.value)


# ---------------------------------------------------------------------------
# _extract_svg
# ---------------------------------------------------------------------------
class TestExtractSvg:
    def test_plain_svg(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><rect/></svg>'
        assert _extract_svg(svg) == svg

    def test_svg_wrapped_in_fenced_code_block_with_language_tag(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><rect/></svg>'
        assert _extract_svg(f"```svg\n{svg}\n```") == svg

    def test_svg_wrapped_in_plain_fence_without_language_tag(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><rect/></svg>'
        assert _extract_svg(f"```\n{svg}\n```") == svg

    def test_svg_with_leading_and_trailing_prose(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><rect/></svg>'
        text = f"Here is the improved diagram:\n{svg}\nHope this helps!"
        assert _extract_svg(text) == svg

    def test_svg_is_case_insensitive(self):
        svg = '<SVG xmlns="http://www.w3.org/2000/svg"><rect/></SVG>'
        assert _extract_svg(svg) == svg

    def test_unparseable_text_raises_value_error(self):
        with pytest.raises(ValueError):
            _extract_svg("this is not svg at all")

    def test_empty_string_raises_value_error(self):
        with pytest.raises(ValueError):
            _extract_svg("")

    def test_missing_closing_tag_error_mentions_max_tokens_hint(self):
        text = '<svg xmlns="http://www.w3.org/2000/svg"><rect x="0" y="0" wid'
        with pytest.raises(ValueError, match="max_tokens"):
            _extract_svg(text)

    def test_complete_response_does_not_trigger_truncation_hint(self):
        with pytest.raises(ValueError) as exc_info:
            _extract_svg("this is not svg at all, no tags here")
        assert "max_tokens" not in str(exc_info.value)


# ---------------------------------------------------------------------------
# _clamp_float / _clamp_int
# ---------------------------------------------------------------------------
class TestClampHelpers:
    def test_clamp_float_within_range(self):
        assert _clamp_float(5.0, 0.0, 10.0) == 5.0

    def test_clamp_float_above_range(self):
        assert _clamp_float(15.0, 0.0, 10.0) == 10.0

    def test_clamp_float_below_range(self):
        assert _clamp_float(-5.0, 0.0, 10.0) == 0.0

    def test_clamp_float_invalid_value_uses_default(self):
        assert _clamp_float("not-a-number", 0.0, 10.0, default=3.5) == 3.5

    def test_clamp_float_none_uses_midpoint_when_no_default(self):
        assert _clamp_float(None, 0.0, 10.0) == 5.0

    def test_clamp_int_within_range(self):
        assert _clamp_int(3, 1, 5) == 3

    def test_clamp_int_above_range(self):
        assert _clamp_int(9, 1, 5) == 5

    def test_clamp_int_below_range(self):
        assert _clamp_int(-2, 1, 5) == 1

    def test_clamp_int_invalid_value_uses_default(self):
        assert _clamp_int("nope", 1, 5, default=2) == 2


# ---------------------------------------------------------------------------
# Coercion helpers (component type / STRIDE category / severity / countermeasures)
# ---------------------------------------------------------------------------
class TestCoerceHelpers:
    def test_coerce_component_type_valid(self):
        assert _coerce_component_type("database") == ComponentType.DATABASE

    def test_coerce_component_type_case_and_space_insensitive(self):
        assert _coerce_component_type("Message Bus") == ComponentType.MESSAGE_BUS

    def test_coerce_component_type_alias(self):
        assert _coerce_component_type("messagebus") == ComponentType.MESSAGE_BUS

    def test_coerce_component_type_unknown_falls_back(self):
        assert _coerce_component_type("something-weird") == ComponentType.UNKNOWN

    def test_coerce_component_type_empty_falls_back(self):
        assert _coerce_component_type("") == ComponentType.UNKNOWN

    def test_coerce_category_valid(self):
        assert _coerce_category("spoofing") == StrideCategory.SPOOFING

    def test_coerce_category_alias_with_spaces(self):
        assert _coerce_category("Information Disclosure") == StrideCategory.INFORMATION_DISCLOSURE

    def test_coerce_category_invalid_returns_none(self):
        assert _coerce_category("not-a-category") is None

    def test_coerce_category_empty_returns_none(self):
        assert _coerce_category("") is None

    def test_coerce_severity_valid(self):
        assert _coerce_severity("critical") == SeverityLevel.CRITICAL

    def test_coerce_severity_invalid_defaults_to_medium(self):
        assert _coerce_severity("super-bad") == SeverityLevel.MEDIUM

    def test_coerce_severity_empty_defaults_to_medium(self):
        assert _coerce_severity("") == SeverityLevel.MEDIUM

    def test_coerce_countermeasures_pads_to_minimum_three(self):
        result = _coerce_countermeasures(["Only one"])
        assert len(result) >= 3
        assert "Only one" in result

    def test_coerce_countermeasures_preserves_existing_three_or_more(self):
        original = ["A", "B", "C", "D"]
        assert _coerce_countermeasures(original) == original

    def test_coerce_countermeasures_strips_blank_and_none_entries(self):
        result = _coerce_countermeasures(["Real one", "", "   ", None])
        assert "Real one" in result
        assert "None" not in result
        assert len(result) >= 3

    def test_coerce_countermeasures_handles_none_input(self):
        result = _coerce_countermeasures(None)
        assert len(result) >= 3

    def test_coerce_countermeasures_no_duplicate_fillers(self):
        result = _coerce_countermeasures([])
        assert len(result) == len(set(result))


# ---------------------------------------------------------------------------
# _detect_components (YOLO / LLM fallback / hybrid / XML text-only)
# ---------------------------------------------------------------------------
class TestDetectComponents:
    def _diagram_with_image(self) -> LoadedDiagram:
        return LoadedDiagram(image=Image.new("RGB", (800, 600), "white"), source_format="png")

    def _diagram_without_image(self, hints: list[str]) -> LoadedDiagram:
        return LoadedDiagram(image=None, source_format="xml", text_hints=hints, warnings=["partial support"])

    def test_yolo_confident_skips_llm_and_tags_yolo(self):
        diagram = self._diagram_with_image()
        yolo_result = _make_yolo_result(
            detections=[Detection(class_id=2, class_name="compute", confidence=0.9, bbox_xyxy=(0, 0, 10, 10))],
            avg_confidence=0.9,
            needs_llm_fallback=False,
        )
        yolo = _make_yolo_mock(yolo_result)
        provider = FakeProvider()

        components, avg_conf, source, _meta = _detect_components(diagram, provider, yolo, conf_threshold=0.4)

        assert len(components) == 1
        assert components[0].source == DetectionSource.YOLO
        assert source == DetectionSource.YOLO
        assert avg_conf == pytest.approx(0.9)
        assert provider.vision_calls == []
        assert provider.chat_calls == []

    def test_yolo_zero_detections_falls_back_to_pure_llm_vision(self):
        diagram = self._diagram_with_image()
        yolo = _make_yolo_mock(_make_yolo_result(detections=[], avg_confidence=0.0, needs_llm_fallback=True))
        vision_payload = [{"name": "App", "type": "compute", "trust_level": "internal", "connected_to": []}]
        provider = FakeProvider(vision_response=json.dumps(vision_payload))

        components, avg_conf, source, _meta = _detect_components(diagram, provider, yolo, conf_threshold=0.4)

        assert len(components) == 1
        assert components[0].source == DetectionSource.LLM_VISION
        assert source == DetectionSource.LLM_VISION
        assert len(provider.vision_calls) == 1

    def test_yolo_below_threshold_with_some_detections_is_hybrid(self):
        diagram = self._diagram_with_image()
        yolo_result = _make_yolo_result(
            detections=[Detection(class_id=1, class_name="gateway", confidence=0.2, bbox_xyxy=(0, 0, 10, 10))],
            avg_confidence=0.2,
            needs_llm_fallback=True,
        )
        yolo = _make_yolo_mock(yolo_result)
        vision_payload = [{"name": "Extra DB", "type": "database", "trust_level": "restricted", "connected_to": []}]
        provider = FakeProvider(vision_response=json.dumps(vision_payload))

        components, avg_conf, source, _meta = _detect_components(diagram, provider, yolo, conf_threshold=0.4)
        sources = {c.source for c in components}

        assert DetectionSource.YOLO in sources
        assert DetectionSource.HYBRID in sources
        assert source == DetectionSource.HYBRID
        assert len(components) == 2

    def test_no_yolo_instance_goes_straight_to_llm(self):
        diagram = self._diagram_with_image()
        vision_payload = [{"name": "Solo", "type": "actor", "trust_level": "unknown", "connected_to": []}]
        provider = FakeProvider(vision_response=json.dumps(vision_payload))

        components, avg_conf, source, _meta = _detect_components(diagram, provider, yolo=None, conf_threshold=0.4)

        assert source == DetectionSource.LLM_VISION
        assert len(components) == 1

    def test_diagram_without_image_uses_text_hints_via_chat_not_vision(self):
        diagram = self._diagram_without_image(["Load Balancer", "App Server"])
        text_payload = [
            {"name": "Load Balancer", "type": "gateway", "trust_level": "internet-facing", "connected_to": ["App Server"]},
            {"name": "App Server", "type": "compute", "trust_level": "internal", "connected_to": []},
        ]
        provider = FakeProvider(chat_response=json.dumps(text_payload))
        yolo = _make_yolo_mock(_make_yolo_result())  # provided but must never be consulted

        components, avg_conf, source, _meta = _detect_components(diagram, provider, yolo, conf_threshold=0.4)

        assert len(components) == 2
        assert all(c.source == DetectionSource.LLM_VISION for c in components)
        yolo.detect.assert_not_called()
        assert len(provider.chat_calls) == 1
        assert provider.vision_calls == []

    def test_diagram_with_no_image_and_no_text_hints_raises(self):
        diagram = LoadedDiagram(image=None, source_format="xml", text_hints=[], warnings=[])
        provider = FakeProvider()

        with pytest.raises(StrideEngineError):
            _llm_detect_components(diagram, provider)


# ---------------------------------------------------------------------------
# _parse_vulnerabilities
# ---------------------------------------------------------------------------
class TestParseVulnerabilities:
    @staticmethod
    def _sample_components() -> list[ArchitectureComponent]:
        return [
            ArchitectureComponent(id="comp-1", name="Gateway", type=ComponentType.GATEWAY),
            ArchitectureComponent(id="comp-2", name="DB", type=ComponentType.DATABASE),
        ]

    @staticmethod
    def _base_item(**overrides) -> dict:
        item = {
            "category": "spoofing",
            "severity": "high",
            "title": "Title",
            "description": "desc",
            "affected_component_id": "comp-1",
            "attack_vector": "vector",
            "impact": "impact",
            "countermeasures": ["A", "B", "C"],
            "cve_references": [],
            "cwe_references": [],
            "implementation_priority": 1,
        }
        item.update(overrides)
        return item

    def test_valid_item_parses_correctly(self):
        components = self._sample_components()
        raw = [self._base_item(category="tampering", affected_component_id="comp-2")]

        result = _parse_vulnerabilities(raw, components)

        assert len(result) == 1
        assert result[0].affected_component_id == "comp-2"
        assert result[0].category == StrideCategory.TAMPERING

    def test_unrecognized_category_is_skipped(self):
        components = self._sample_components()
        raw = [self._base_item(category="not-a-real-category")]
        assert _parse_vulnerabilities(raw, components) == []

    def test_missing_title_is_skipped(self):
        components = self._sample_components()
        raw = [self._base_item(title="")]
        assert _parse_vulnerabilities(raw, components) == []

    def test_invalid_affected_component_id_falls_back_to_first_component(self):
        components = self._sample_components()
        raw = [self._base_item(affected_component_id="comp-does-not-exist")]

        result = _parse_vulnerabilities(raw, components)

        assert len(result) == 1
        assert result[0].affected_component_id == components[0].id

    def test_no_components_and_invalid_affected_id_is_skipped(self):
        raw = [self._base_item(affected_component_id="whatever")]
        assert _parse_vulnerabilities(raw, []) == []

    def test_countermeasures_padded_when_short(self):
        components = self._sample_components()
        raw = [self._base_item(countermeasures=["Only one"])]

        result = _parse_vulnerabilities(raw, components)

        assert len(result) == 1
        assert len(result[0].countermeasures) >= 3

    def test_invalid_severity_defaults_to_medium(self):
        components = self._sample_components()
        raw = [self._base_item(severity="not-a-severity")]

        result = _parse_vulnerabilities(raw, components)

        assert result[0].severity == SeverityLevel.MEDIUM

    def test_invalid_priority_defaults_within_range(self):
        components = self._sample_components()
        raw = [self._base_item(implementation_priority="not-a-number")]

        result = _parse_vulnerabilities(raw, components)

        assert 1 <= result[0].implementation_priority <= 5

    def test_mixed_good_and_bad_items_only_good_survive(self):
        components = self._sample_components()
        good = self._base_item(title="Good")
        bad = self._base_item(title="Bad", category="totally-invalid-category")

        result = _parse_vulnerabilities([good, bad], components)

        assert len(result) == 1
        assert result[0].title == "Good"

    def test_non_dict_items_are_ignored(self):
        components = self._sample_components()
        assert _parse_vulnerabilities(["not-a-dict", 123, None], components) == []

    def test_empty_list_returns_empty_list(self):
        assert _parse_vulnerabilities([], self._sample_components()) == []


# ---------------------------------------------------------------------------
# _parse_trust_boundaries
# ---------------------------------------------------------------------------
class TestParseTrustBoundaries:
    def test_valid_boundary_kept(self):
        raw = [{"name": "Internet", "boundary_type": "internet", "components_inside": ["comp-1"]}]
        result = _parse_trust_boundaries(raw, {"comp-1", "comp-2"})
        assert len(result) == 1
        assert result[0].components_inside == ["comp-1"]

    def test_boundary_with_no_matching_components_dropped(self):
        raw = [{"name": "Ghost", "boundary_type": "internet", "components_inside": ["comp-999"]}]
        assert _parse_trust_boundaries(raw, {"comp-1"}) == []

    def test_missing_name_defaults(self):
        raw = [{"boundary_type": "internet", "components_inside": ["comp-1"]}]
        result = _parse_trust_boundaries(raw, {"comp-1"})
        assert result[0].name == "Unnamed boundary"

    def test_non_dict_items_ignored(self):
        assert _parse_trust_boundaries(["nope", 123], {"comp-1"}) == []

    def test_partial_membership_filters_invalid_ids(self):
        raw = [{"name": "Mixed", "boundary_type": "internet", "components_inside": ["comp-1", "comp-ghost"]}]
        result = _parse_trust_boundaries(raw, {"comp-1"})
        assert result[0].components_inside == ["comp-1"]

    def test_empty_list_returns_empty_list(self):
        assert _parse_trust_boundaries([], {"comp-1"}) == []


# ---------------------------------------------------------------------------
# _apply_component_enrichment
# ---------------------------------------------------------------------------
class TestApplyComponentEnrichment:
    def test_updates_matching_component(self):
        comp = ArchitectureComponent(id="comp-1", name="DB", type=ComponentType.DATABASE, trust_level="unknown")
        _apply_component_enrichment([comp], [{"id": "comp-1", "trust_level": "restricted", "description": "enriched"}])
        assert comp.trust_level == "restricted"
        assert comp.description == "enriched"

    def test_non_matching_id_ignored(self):
        comp = ArchitectureComponent(id="comp-1", name="DB", type=ComponentType.DATABASE, trust_level="unknown")
        _apply_component_enrichment([comp], [{"id": "comp-ghost", "trust_level": "restricted"}])
        assert comp.trust_level == "unknown"

    def test_missing_optional_fields_do_not_clear_existing_values(self):
        comp = ArchitectureComponent(
            id="comp-1", name="DB", type=ComponentType.DATABASE, trust_level="internal", description="original"
        )
        _apply_component_enrichment([comp], [{"id": "comp-1"}])
        assert comp.trust_level == "internal"
        assert comp.description == "original"

    def test_non_dict_items_ignored_without_raising(self):
        comp = ArchitectureComponent(id="comp-1", name="DB", type=ComponentType.DATABASE)
        _apply_component_enrichment([comp], ["not-a-dict", None])  # must not raise
        assert comp.trust_level == "unknown"


# ---------------------------------------------------------------------------
# run_pipeline (full integration, mocked provider/yolo/rag)
# ---------------------------------------------------------------------------
class TestRunPipeline:
    def test_yolo_confident_path_returns_valid_report(self):
        yolo_result = _make_yolo_result(
            detections=[
                Detection(class_id=1, class_name="gateway", confidence=0.9, bbox_xyxy=(0, 0, 10, 10)),
                Detection(class_id=3, class_name="database", confidence=0.85, bbox_xyxy=(20, 20, 30, 30)),
            ],
            avg_confidence=0.875,
            needs_llm_fallback=False,
        )
        yolo = _make_yolo_mock(yolo_result)
        provider = make_full_pipeline_provider()

        report = run_pipeline(_png_bytes(), "diagram.png", provider, yolo=yolo, conf_threshold=0.4)

        assert isinstance(report, StrideReport)
        assert len(report.components) == 2
        assert all(c.source == DetectionSource.YOLO for c in report.components)
        assert len(report.vulnerabilities) == 1
        assert report.llm_provider_used == "openai"
        assert report.detection_fusion is not None
        # Vision complement may run for missing component types even when YOLO is confident.

    def test_llm_vision_fallback_path(self):
        yolo = _make_yolo_mock(_make_yolo_result(detections=[], avg_confidence=0.0, needs_llm_fallback=True))
        vision_payload = [{"name": "App", "type": "compute", "trust_level": "internal", "connected_to": []}]
        provider = make_full_pipeline_provider(vision_payload)

        report = run_pipeline(_png_bytes(), "diagram.png", provider, yolo=yolo, conf_threshold=0.4)

        assert isinstance(report, StrideReport)
        assert all(c.source == DetectionSource.LLM_VISION for c in report.components)
        assert len(provider.vision_calls) == 1  # component detection used vision
        assert len(provider.chat_calls) == 1  # STRIDE analysis only (agents disabled in tests)

    def test_hybrid_path(self):
        yolo_result = _make_yolo_result(
            detections=[Detection(class_id=1, class_name="gateway", confidence=0.25, bbox_xyxy=(0, 0, 10, 10))],
            avg_confidence=0.25,
            needs_llm_fallback=True,
        )
        yolo = _make_yolo_mock(yolo_result)
        vision_payload = [{"name": "Extra DB", "type": "database", "trust_level": "restricted", "connected_to": []}]
        provider = make_full_pipeline_provider(vision_payload)

        report = run_pipeline(_png_bytes(), "diagram.png", provider, yolo=yolo, conf_threshold=0.4)
        sources = {c.source for c in report.components}

        assert isinstance(report, StrideReport)
        assert DetectionSource.YOLO in sources
        assert DetectionSource.HYBRID in sources

    def test_no_yolo_detector_goes_straight_to_llm_vision(self):
        vision_payload = [{"name": "Solo App", "type": "compute", "trust_level": "internal", "connected_to": []}]
        provider = make_full_pipeline_provider(vision_payload)

        report = run_pipeline(_png_bytes(), "diagram.png", provider, yolo=None)

        assert isinstance(report, StrideReport)
        assert all(c.source == DetectionSource.LLM_VISION for c in report.components)

    def test_run_pipeline_invokes_on_phase_in_order(self):
        yolo = _make_yolo_mock(
            _make_yolo_result(detections=[], avg_confidence=0.0, needs_llm_fallback=True)
        )
        vision_payload = [{"name": "App", "type": "compute", "trust_level": "internal", "connected_to": []}]
        provider = make_full_pipeline_provider(vision_payload)
        phases: list[str] = []

        run_pipeline(
            _png_bytes(),
            "diagram.png",
            provider,
            yolo=yolo,
            conf_threshold=0.4,
            on_phase=phases.append,
        )

        expected = [PIPELINE_PHASE_LABELS[k] for k in (
            "image_load",
            "detection_fusion",
            "rag",
            "stride_llm",
            "criticality",
            "report",
        )]
        assert phases == expected

    def test_xml_only_diagram_uses_text_extraction_and_flags_partial_support(self):
        xml_bytes = (
            b'<mxGraphModel><root>'
            b'<mxCell id="2" value="Load Balancer" vertex="1"><mxGeometry/></mxCell>'
            b'<mxCell id="3" value="App Server" vertex="1"><mxGeometry/></mxCell>'
            b'</root></mxGraphModel>'
        )
        text_payload = [
            {"name": "Load Balancer", "type": "gateway", "trust_level": "internet-facing", "connected_to": ["App Server"]},
            {"name": "App Server", "type": "compute", "trust_level": "internal", "connected_to": []},
        ]
        provider = make_full_pipeline_provider(text_payload)

        report = run_pipeline(xml_bytes, "diagram.xml", provider, yolo=None)

        assert isinstance(report, StrideReport)
        assert len(report.components) == 2
        assert "XML input has partial support" in report.diagram_summary
        assert "graph LR" in report.mermaid_diagram
        assert provider.vision_calls == []  # text-only path never calls vision()

    def test_rag_context_is_queried_and_injected_into_stride_prompt(self):
        provider = make_full_pipeline_provider([{"name": "App", "type": "compute", "connected_to": []}])
        rag = MagicMock()
        chunk_text = "Relevant STRIDE knowledge chunk about compute nodes."
        hit = RagChunkHit(
            chunk_id="doc_01_s01",
            query_label="global",
            query_index=0,
            distance=0.2,
            relevance_score=0.8,
            source_doc="STRIDE doc",
            text_preview=chunk_text[:50],
            text=chunk_text,
            included_in_prompt=True,
        )
        rag.query_multi.return_value = RagMultiQueryResult(
            all_hits=[hit],
            prompt_hits=[hit],
            min_relevance=0.35,
            max_total=10,
        )
        embed_fn = MagicMock()

        report = run_pipeline(_png_bytes(), "diagram.png", provider, yolo=None, rag=rag, embed_fn=embed_fn, rag_top_k=3)

        assert isinstance(report, StrideReport)
        rag.query_multi.assert_called_once()
        _args, kwargs = rag.query_multi.call_args
        assert kwargs.get("k_per_query") == 3
        stride_calls = [
            c for c in provider.chat_calls if "senior application security engineer" in c["system"]
        ]
        assert len(stride_calls) == 1
        assert chunk_text in stride_calls[0]["prompt"]

    def test_rag_none_skips_query_without_error(self):
        provider = make_full_pipeline_provider([{"name": "App", "type": "compute", "connected_to": []}])
        report = run_pipeline(_png_bytes(), "diagram.png", provider, yolo=None, rag=None, embed_fn=None)
        assert isinstance(report, StrideReport)

    def test_rag_failure_does_not_abort_pipeline(self):
        provider = make_full_pipeline_provider([{"name": "App", "type": "compute", "connected_to": []}])
        rag = MagicMock()
        rag.query_multi.side_effect = RuntimeError("chromadb is down")
        embed_fn = MagicMock()

        report = run_pipeline(_png_bytes(), "diagram.png", provider, yolo=None, rag=rag, embed_fn=embed_fn)

        assert isinstance(report, StrideReport)  # pipeline must survive RAG outages

    def test_malformed_stride_analysis_json_raises_stride_engine_error(self):
        provider = FakeProvider(
            chat_response=lambda system, prompt: "not-json-at-all-oops",
            vision_response=json.dumps([{"name": "App", "type": "compute", "connected_to": []}]),
        )

        with pytest.raises(StrideEngineError):
            run_pipeline(_png_bytes(), "diagram.png", provider, yolo=None)

    def test_malformed_component_detection_json_raises_stride_engine_error(self):
        provider = FakeProvider(vision_response="this is not json")

        with pytest.raises(StrideEngineError):
            run_pipeline(_png_bytes(), "diagram.png", provider, yolo=None)

    def test_stride_matrix_is_consistent_with_vulnerabilities(self):
        yolo_result = _make_yolo_result(
            detections=[Detection(class_id=1, class_name="gateway", confidence=0.9, bbox_xyxy=(0, 0, 10, 10))],
            avg_confidence=0.9,
            needs_llm_fallback=False,
        )
        yolo = _make_yolo_mock(yolo_result)
        provider = make_full_pipeline_provider()

        report = run_pipeline(_png_bytes(), "diagram.png", provider, yolo=yolo, conf_threshold=0.4)

        assert report.stride_matrix[StrideCategory.SPOOFING.value] == 1
        assert sum(report.stride_matrix.values()) == len(report.vulnerabilities)

    def test_detection_confidence_avg_is_within_valid_range(self):
        yolo = _make_yolo_mock(_make_yolo_result(detections=[], avg_confidence=0.0, needs_llm_fallback=True))
        provider = make_full_pipeline_provider([{"name": "App", "type": "compute", "connected_to": []}])

        report = run_pipeline(_png_bytes(), "diagram.png", provider, yolo=yolo, conf_threshold=0.4)

        assert 0.0 <= report.detection_confidence_avg <= 1.0

    def test_explicit_conf_threshold_overrides_detector_default(self):
        yolo_result = _make_yolo_result(
            detections=[Detection(class_id=1, class_name="gateway", confidence=0.5, bbox_xyxy=(0, 0, 10, 10))],
            avg_confidence=0.5,
            needs_llm_fallback=False,
        )
        yolo = _make_yolo_mock(yolo_result, conf_threshold=0.9)  # detector default would trigger fallback
        provider = make_full_pipeline_provider()

        run_pipeline(_png_bytes(), "diagram.png", provider, yolo=yolo, conf_threshold=0.4)

        # detect() must have been called with the pipeline's explicit override, not yolo.conf_threshold
        _args, kwargs = yolo.detect.call_args
        assert kwargs.get("conf_threshold") == 0.4


# ---------------------------------------------------------------------------
# generate_improved_mermaid_diagram
# ---------------------------------------------------------------------------
class TestGenerateImprovedMermaidDiagram:
    def test_delegates_to_hardened_generator(self):
        report = StrideReport(
            overall_risk_score=3.0,
            executive_summary="e",
            components=[
                ArchitectureComponent(id="gw-1", name="API", type=ComponentType.GATEWAY),
            ],
        )
        result = generate_improved_mermaid_diagram(report)
        assert result.startswith("graph LR")
        assert 'n_gw_1{{"API"}}' in result


# ---------------------------------------------------------------------------
# generate_improved_diagram_svg
# ---------------------------------------------------------------------------
class TestGenerateImprovedDiagramSvg:
    def _sample_report(self) -> StrideReport:
        return StrideReport(
            overall_risk_score=5.0,
            executive_summary="Resumo.",
            diagram_summary="Um app web simples.",
            components=[
                ArchitectureComponent(id="comp-1", name="Gateway", type=ComponentType.GATEWAY),
            ],
        )

    def test_returns_extracted_svg_on_success(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><rect/></svg>'
        provider = FakeProvider(chat_response=svg)

        result = generate_improved_diagram_svg(self._sample_report(), provider)

        assert result == svg

    def test_calls_chat_with_diagram_improvement_system_prompt(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><rect/></svg>'
        provider = FakeProvider(chat_response=svg)

        generate_improved_diagram_svg(self._sample_report(), provider)

        assert len(provider.chat_calls) == 1
        call = provider.chat_calls[0]
        assert "hardened" in call["system"]
        assert "Gateway" in call["prompt"]

    def test_tolerates_fenced_svg_response(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg"><rect/></svg>'
        provider = FakeProvider(chat_response=f"```svg\n{svg}\n```")

        result = generate_improved_diagram_svg(self._sample_report(), provider)

        assert result == svg

    def test_non_svg_response_raises_stride_engine_error(self):
        provider = FakeProvider(chat_response="Sorry, I cannot draw diagrams.")

        with pytest.raises(StrideEngineError):
            generate_improved_diagram_svg(self._sample_report(), provider)

    def test_truncated_response_raises_stride_engine_error_with_hint(self):
        provider = FakeProvider(chat_response='<svg xmlns="http://www.w3.org/2000/svg"><rect x="0"')

        with pytest.raises(StrideEngineError, match="max_tokens"):
            generate_improved_diagram_svg(self._sample_report(), provider)
