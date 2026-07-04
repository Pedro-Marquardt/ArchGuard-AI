"""Validates the shared fixtures defined in tests/conftest.py (Fase 9, Tarefa 9.1).

These fixtures are consumed implicitly (by name) from any test in the suite;
this file exists to prove each one is well-formed and usable on its own.
"""
from __future__ import annotations

from app.core.schemas import (
    ArchitectureComponent,
    StrideReport,
    StrideVulnerability,
)


def test_sample_component_is_valid(sample_component: ArchitectureComponent) -> None:
    assert sample_component.id == "comp-web-1"
    assert sample_component.name
    assert 0.0 <= sample_component.confidence <= 1.0


def test_sample_vulnerability_is_valid(sample_vulnerability: StrideVulnerability) -> None:
    assert sample_vulnerability.affected_component_id == "comp-web-1"
    assert len(sample_vulnerability.countermeasures) >= 3
    assert 1 <= sample_vulnerability.implementation_priority <= 5


def test_sample_vulnerability_derives_from_sample_component(
    sample_component: ArchitectureComponent, sample_vulnerability: StrideVulnerability
) -> None:
    # Fixture composition: sample_vulnerability must point at sample_component.
    assert sample_vulnerability.affected_component_id == sample_component.id


def test_sample_report_is_valid_and_self_consistent(sample_report: StrideReport) -> None:
    assert len(sample_report.components) == 2
    assert len(sample_report.vulnerabilities) == 1
    assert 0.0 <= sample_report.overall_risk_score <= 10.0
    # stride_matrix is derived by a model_validator; must reflect the 1 finding.
    assert sum(sample_report.stride_matrix.values()) == 1
    assert sample_report.risk_band in {"low", "medium", "high", "critical"}


def test_sample_report_round_trips_through_json(sample_report: StrideReport) -> None:
    dumped = sample_report.model_dump_json()
    restored = StrideReport.model_validate_json(dumped)
    assert restored.analysis_id == sample_report.analysis_id
    assert len(restored.vulnerabilities) == len(sample_report.vulnerabilities)


def test_fake_image_bytes_is_a_valid_png(fake_image_bytes: bytes) -> None:
    assert fake_image_bytes[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(fake_image_bytes) > 100


def test_fake_image_bytes_has_expected_dimensions(fake_image_bytes: bytes) -> None:
    import io

    from PIL import Image

    img = Image.open(io.BytesIO(fake_image_bytes))
    assert img.size == (800, 600)


def test_mock_llm_provider_chat_returns_fixed_response(mock_llm_provider) -> None:
    mock_llm_provider.chat_response = '{"hello": "world"}'
    result = mock_llm_provider.chat(system="sys", prompt="hi")
    assert result == '{"hello": "world"}'
    assert mock_llm_provider.chat_calls == [
        {"system": "sys", "prompt": "hi", "temperature": 0.2, "max_tokens": 4096}
    ]


def test_mock_llm_provider_vision_returns_fixed_response(mock_llm_provider) -> None:
    mock_llm_provider.vision_response = "[]"
    result = mock_llm_provider.vision(system="sys", prompt="describe", image_bytes=b"fakebytes")
    assert result == "[]"
    assert len(mock_llm_provider.vision_calls) == 1


def test_mock_llm_provider_embeddings_shape(mock_llm_provider) -> None:
    vectors = mock_llm_provider.embeddings(["a", "b", "c"])
    assert len(vectors) == 3
    assert all(len(v) == mock_llm_provider.embedding_dim for v in vectors)


def test_mock_llm_provider_supports_callable_responses(mock_llm_provider) -> None:
    mock_llm_provider.chat_response = lambda system, prompt: f"echo:{prompt}"
    assert mock_llm_provider.chat(system="sys", prompt="ping") == "echo:ping"


def test_mock_llm_provider_name_defaults_to_stub(mock_llm_provider) -> None:
    assert mock_llm_provider.name == "stub"
