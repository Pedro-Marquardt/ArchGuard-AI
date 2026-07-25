"""Pydantic data contracts shared across the ArchGuard-AI pipeline.

These schemas are the single source of truth for what a "component", a
"trust boundary", a "STRIDE vulnerability" and the final "STRIDE report"
look like. Every module (vision detector, LLM engine, exporters, UI) must
speak this contract instead of passing around loose dicts.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator, model_validator


class ComponentType(str, Enum):
    """Component categories, aligned 1:1 with the 6 YOLOv8 classes.

    LLM Vision fallback/hybrid enrichment may add nuance in ``description``
    (e.g. "API Gateway (AWS)") while still mapping back to one of these.
    UNKNOWN is the safe catch-all when neither YOLO nor the LLM are confident.
    """

    ACTOR = "actor"
    GATEWAY = "gateway"
    COMPUTE = "compute"
    DATABASE = "database"
    STORAGE = "storage"
    MESSAGE_BUS = "message_bus"
    UNKNOWN = "unknown"


class DetectionSource(str, Enum):
    """Where a component's detection originated from."""

    YOLO = "yolo"
    LLM_VISION = "llm_vision"
    HYBRID = "hybrid"


class StrideCategory(str, Enum):
    """The 6 classic STRIDE threat categories."""

    SPOOFING = "spoofing"
    TAMPERING = "tampering"
    REPUDIATION = "repudiation"
    INFORMATION_DISCLOSURE = "information_disclosure"
    DENIAL_OF_SERVICE = "denial_of_service"
    ELEVATION_OF_PRIVILEGE = "elevation_of_privilege"


class SeverityLevel(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFORMATIONAL = "informational"


# Higher weight = more severe. Used for sorting and for deriving
# `critical_findings` / risk aggregation without relying on enum declaration
# order (which Python's plain str Enum does not guarantee semantically).
_SEVERITY_WEIGHT: dict[SeverityLevel, int] = {
    SeverityLevel.CRITICAL: 4,
    SeverityLevel.HIGH: 3,
    SeverityLevel.MEDIUM: 2,
    SeverityLevel.LOW: 1,
    SeverityLevel.INFORMATIONAL: 0,
}


def severity_weight(severity: "SeverityLevel | str") -> int:
    """Numeric ordering weight for a severity level (higher = more severe)."""
    if not isinstance(severity, SeverityLevel):
        severity = SeverityLevel(severity)
    return _SEVERITY_WEIGHT[severity]


def risk_band(score: float) -> str:
    """Classify an ``overall_risk_score`` (0-10) into a color band.

    Used by the PDF cover page and dashboard to pick green/yellow/orange/red.
    """
    if score >= 7.5:
        return "critical"
    if score >= 5.0:
        return "high"
    if score >= 2.5:
        return "medium"
    return "low"


class ArchitectureComponent(BaseModel):
    """A single node detected in the architecture diagram (e.g. a database)."""

    id: str = Field(default_factory=lambda: f"comp-{uuid.uuid4().hex[:8]}")
    name: str
    type: ComponentType
    description: str = ""
    trust_level: str = "unknown"  # e.g. "internet-facing", "internal", "restricted"
    connected_to: list[str] = Field(default_factory=list)
    bbox: Optional[tuple[float, float, float, float]] = None  # x1, y1, x2, y2
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    source: DetectionSource = DetectionSource.LLM_VISION


class TrustBoundary(BaseModel):
    """A trust boundary grouping components (e.g. "Public Internet", "VPC")."""

    id: str = Field(default_factory=lambda: f"tb-{uuid.uuid4().hex[:8]}")
    name: str
    boundary_type: str = "network"  # internet, dmz, private-subnet, data-tier, ...
    components_inside: list[str] = Field(default_factory=list)


class StrideVulnerability(BaseModel):
    """A single STRIDE finding tied to one affected component."""

    id: str = Field(default_factory=lambda: f"vuln-{uuid.uuid4().hex[:8]}")
    category: StrideCategory
    severity: SeverityLevel
    title: str
    description: str
    affected_component_id: str
    attack_vector: str
    impact: str
    countermeasures: list[str] = Field(default_factory=list)
    cve_references: list[str] = Field(default_factory=list)
    cwe_references: list[str] = Field(default_factory=list)
    # Optional implementation cost estimate, usually derived from countermeasures
    # and cloud pricing context retrieved from RAG.
    improvement_cost_estimate: str = ""
    # Provider-specific monthly estimate options.
    # Example: {"AWS": "US$ 120-300/mês", "Azure": "US$ 130-320/mês", ...}
    improvement_cost_estimate_by_provider: dict[str, str] = Field(default_factory=dict)
    # 1 = implement immediately, 5 = lowest-priority backlog item.
    implementation_priority: int = Field(ge=1, le=5)

    @field_validator("countermeasures")
    @classmethod
    def _min_three_countermeasures(cls, v: list[str]) -> list[str]:
        if len(v) < 3:
            raise ValueError(
                f"StrideVulnerability requires at least 3 countermeasures, got {len(v)}"
            )
        return v




class DetectionFusionMeta(BaseModel):
    yolo_count: int = 0
    vision_count: int = 0
    combined_count: int = 0
    yolo_avg_conf: float = Field(default=0.0, ge=0.0, le=1.0)
    vision_avg_conf: float = Field(default=0.0, ge=0.0, le=1.0)
    combined_avg_conf: float = Field(default=0.0, ge=0.0, le=1.0)
    yolo_lock_threshold: float = Field(default=0.85, ge=0.0, le=1.0)
    locked_yolo_count: int = 0
    vision_mode: str = "complement"
    types_covered: list[str] = Field(default_factory=list)
    types_missing_before_vision: list[str] = Field(default_factory=list)


class RagQueryPlanItem(BaseModel):
    label: str
    text: str


class RagQueryPlan(BaseModel):
    rationale: str = ""
    queries: list[RagQueryPlanItem] = Field(default_factory=list)


class RiskAssessment(BaseModel):
    detection_quality_score: float = Field(ge=0.0, le=1.0)
    rag_quality_score: float = Field(ge=0.0, le=1.0)
    vuln_severity_score: float = Field(ge=0.0, le=1.0)
    stride_coverage_score: float = Field(ge=0.0, le=1.0)
    exposure_score: float = Field(ge=0.0, le=1.0)
    risk_base_0_10: float = Field(ge=0.0, le=10.0)
    stride_llm_score: float = Field(ge=0.0, le=10.0)
    qualitative_adjustment: float = Field(default=0.0, ge=-2.0, le=2.0)
    overall_risk_score: float = Field(ge=0.0, le=10.0)
    risk_band: str = ""
    blend_mode: str = "hybrid"
    rubric_explanation: str = ""
    confidence_in_analysis: str = "medium"
    critical_findings: list[str] = Field(default_factory=list)
    priority_actions: list[str] = Field(default_factory=list)
    analysis_warnings: list[str] = Field(default_factory=list)


class HardenedDiagramSpec(BaseModel):
    mermaid: str
    mitigation_nodes: list[str] = Field(default_factory=list)
    rationale: str = ""


class PipelineContext(BaseModel):
    analysis_id: str
    diagram_hint: str = ""
    components: list[ArchitectureComponent] = Field(default_factory=list)
    rag_context: list[str] = Field(default_factory=list)
    detection_fusion: Optional[DetectionFusionMeta] = None

class StrideReport(BaseModel):
    """The final, validated output of the ArchGuard-AI pipeline."""

    analysis_id: str = Field(default_factory=lambda: f"analysis-{uuid.uuid4().hex[:12]}")
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    diagram_summary: str = ""
    components: list[ArchitectureComponent] = Field(default_factory=list)
    trust_boundaries: list[TrustBoundary] = Field(default_factory=list)
    vulnerabilities: list[StrideVulnerability] = Field(default_factory=list)
    overall_risk_score: float = Field(ge=0.0, le=10.0)
    executive_summary: str = ""
    critical_findings: list[str] = Field(default_factory=list)
    priority_actions: list[str] = Field(default_factory=list)
    # Aggregated monthly estimate derived from per-vulnerability
    # `improvement_cost_estimate` entries when cost RAG context exists.
    improvement_cost_total_estimate: str = ""
    # Provider-specific aggregated monthly estimate options.
    improvement_cost_total_estimate_by_provider: dict[str, str] = Field(default_factory=dict)
    # category value -> number of vulnerabilities in that category.
    stride_matrix: dict[str, int] = Field(default_factory=dict)
    mermaid_diagram: str = ""
    # Explicit edges from the STRIDE LLM response — used by the hardened DFD when
    # YOLO components have empty connected_to (detection does not infer topology).
    data_flows: list[dict[str, Any]] = Field(default_factory=list)
    detection_confidence_avg: float = Field(default=0.0, ge=0.0, le=1.0)
    llm_provider_used: str = ""
    # Optional hardened DFD (Mermaid) derived deterministically from STRIDE
    # countermeasures — rendered like mermaid_diagram for visual consistency.
    # None unless the user explicitly requested it in the UI.
    improved_mermaid_diagram: Optional[str] = None
    # Legacy LLM-generated SVG (deprecated; kept for backward-compatible JSON).
    improved_diagram_svg: Optional[str] = None
    detection_fusion: Optional[DetectionFusionMeta] = None
    risk_assessment: Optional[RiskAssessment] = None

    @model_validator(mode="after")
    def _derive_consistency_fields(self) -> "StrideReport":
        # stride_matrix is always recomputed from the actual vulnerabilities
        # list so it can never drift out of sync with what gets displayed.
        matrix = {cat.value: 0 for cat in StrideCategory}
        for vuln in self.vulnerabilities:
            matrix[StrideCategory(vuln.category).value] += 1
        self.stride_matrix = matrix

        # Fall back to auto-derived critical findings if the LLM/engine didn't
        # populate them explicitly, so the field is never silently empty.
        if not self.critical_findings:
            ranked = sorted(
                self.vulnerabilities, key=lambda v: severity_weight(v.severity), reverse=True
            )
            self.critical_findings = [
                f"[{SeverityLevel(v.severity).value.upper()}] {v.title}"
                for v in ranked
                if severity_weight(v.severity) >= severity_weight(SeverityLevel.HIGH)
            ]
        return self

    @property
    def risk_band(self) -> str:
        return risk_band(self.overall_risk_score)


__all__ = [
    "ComponentType",
    "DetectionSource",
    "DetectionFusionMeta",
    "RagQueryPlan",
    "RagQueryPlanItem",
    "RiskAssessment",
    "HardenedDiagramSpec",
    "PipelineContext",
    "StrideCategory",
    "SeverityLevel",
    "severity_weight",
    "risk_band",
    "ArchitectureComponent",
    "TrustBoundary",
    "StrideVulnerability",
    "StrideReport",
]
