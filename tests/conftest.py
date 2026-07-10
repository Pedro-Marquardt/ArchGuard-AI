"""Shared pytest fixtures for the whole test suite (Fase 9, Tarefa 9.1).

Individual test modules created in earlier phases already define their own
tightly-scoped local helpers/fixtures (e.g. ``_component()``, ``FakeProvider``)
for cases needing custom parametrization -- those are intentionally left as-is.
This file provides the general-purpose, ready-to-inject fixtures named in the
master prompt so any *new* test can request them by name without boilerplate.
"""
from __future__ import annotations

import io
from typing import Callable, Union

import os

import pytest
from PIL import Image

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
from app.llm.base import LLMProvider

ChatOrVisionResponse = Union[str, Callable[[str, str], str]]


@pytest.fixture(autouse=True)
def _disable_langchain_agents_in_tests(monkeypatch):
    monkeypatch.setenv("AGENTS_ENABLED", "false")


@pytest.fixture
def sample_component() -> ArchitectureComponent:
    """A single well-formed detected component (web/compute tier)."""
    return ArchitectureComponent(
        id="comp-web-1",
        name="Web Application",
        type=ComponentType.COMPUTE,
        description="Public-facing web server",
        trust_level="internet-facing",
        connected_to=["comp-db-1"],
        confidence=0.92,
        source=DetectionSource.YOLO,
    )


@pytest.fixture
def sample_vulnerability(sample_component: ArchitectureComponent) -> StrideVulnerability:
    """A single well-formed STRIDE finding tied to ``sample_component``."""
    return StrideVulnerability(
        category=StrideCategory.SPOOFING,
        severity=SeverityLevel.HIGH,
        title="Weak authentication on Web Application",
        description="The web tier accepts credentials over an unauthenticated channel.",
        affected_component_id=sample_component.id,
        attack_vector="Attacker intercepts or brute-forces login credentials.",
        impact="Full account takeover of end users.",
        countermeasures=[
            "Enforce MFA for all user accounts",
            "Rate-limit authentication attempts",
            "Require TLS 1.2+ for all login traffic",
        ],
        cve_references=[],
        cwe_references=["CWE-287"],
        implementation_priority=1,
    )


@pytest.fixture
def sample_report(
    sample_component: ArchitectureComponent, sample_vulnerability: StrideVulnerability
) -> StrideReport:
    """A minimal but fully valid end-to-end StrideReport (1 component, 1 finding)."""
    db_component = ArchitectureComponent(
        id="comp-db-1",
        name="Primary Database",
        type=ComponentType.DATABASE,
        description="Stores user and order data",
        trust_level="restricted",
        confidence=0.85,
        source=DetectionSource.YOLO,
    )
    boundary = TrustBoundary(
        id="tb-internet",
        name="Public Internet",
        boundary_type="internet",
        components_inside=[sample_component.id],
    )
    return StrideReport(
        diagram_summary="A simple 2-tier web application with a public web server and a database.",
        components=[sample_component, db_component],
        trust_boundaries=[boundary],
        vulnerabilities=[sample_vulnerability],
        overall_risk_score=6.5,
        executive_summary="One high-severity authentication gap identified on the web tier.",
        priority_actions=["Enforce MFA immediately", "Add rate limiting to the login endpoint"],
        mermaid_diagram=(
            'graph LR\n    n_comp_web_1["Web Application"]\n'
            '    n_comp_db_1[("Primary Database")]\n'
            "    n_comp_web_1 --> n_comp_db_1"
        ),
        detection_confidence_avg=0.885,
        llm_provider_used="openai",
    )


@pytest.fixture
def fake_image_bytes() -> bytes:
    """PNG bytes for a plain 800x600 white image, generated in-memory via PIL.

    Suitable as a generic "valid diagram image" input wherever a test needs
    bytes that pass image_loader's dimension/format validation but doesn't
    care about actual pixel content.
    """
    buf = io.BytesIO()
    Image.new("RGB", (800, 600), color=(255, 255, 255)).save(buf, format="PNG")
    return buf.getvalue()


class _StubLLMProvider(LLMProvider):
    """Minimal LLMProvider stub returning fixed/callable responses.

    Mirrors the ``FakeProvider`` pattern already used in test_stride_engine.py
    so both can be used interchangeably; exposed here as a shared fixture for
    any new test that just needs "a provider that returns canned JSON" without
    hitting real network/SDKs.
    """

    def __init__(
        self,
        provider_name: str = "stub",
        chat_response: ChatOrVisionResponse = "{}",
        vision_response: ChatOrVisionResponse = "[]",
        embedding_dim: int = 3,
    ) -> None:
        self._name = provider_name
        self.chat_response = chat_response
        self.vision_response = vision_response
        self.embedding_dim = embedding_dim
        self.chat_calls: list[dict] = []
        self.vision_calls: list[dict] = []
        self.embeddings_calls: list[list[str]] = []

    def chat(self, system: str, prompt: str, temperature: float = 0.2, max_tokens: int = 4096) -> str:
        self.chat_calls.append(
            {"system": system, "prompt": prompt, "temperature": temperature, "max_tokens": max_tokens}
        )
        return self.chat_response(system, prompt) if callable(self.chat_response) else self.chat_response

    def vision(self, system: str, prompt: str, image_bytes: bytes, media_type: str = "image/png") -> str:
        self.vision_calls.append(
            {"system": system, "prompt": prompt, "image_bytes": image_bytes, "media_type": media_type}
        )
        return self.vision_response(system, prompt) if callable(self.vision_response) else self.vision_response

    def embeddings(self, texts: list[str]) -> list[list[float]]:
        self.embeddings_calls.append(list(texts))
        return [[0.0] * self.embedding_dim for _ in texts]

    @property
    def name(self) -> str:
        return self._name


@pytest.fixture
def mock_llm_provider() -> _StubLLMProvider:
    """A stub LLMProvider returning fixed JSON (see ``_StubLLMProvider``).

    Defaults to ``chat_response="{}"`` / ``vision_response="[]"``; tests can
    mutate ``.chat_response`` / ``.vision_response`` (plain string or a
    ``(system, prompt) -> str`` callable) before invoking the code under test.
    """
    return _StubLLMProvider()


__all__ = [
    "sample_component",
    "sample_vulnerability",
    "sample_report",
    "fake_image_bytes",
    "mock_llm_provider",
]
