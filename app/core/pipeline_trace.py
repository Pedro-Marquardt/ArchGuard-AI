"""Structured pipeline tracing for ArchGuard-AI analysis runs.

Emits phase timings and RAG transparency payloads to loguru (Docker logs).
"""
from __future__ import annotations

import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Optional

from loguru import logger

PipelinePhaseCallback = Callable[[str], None]

PIPELINE_PHASE_LABELS: dict[str, str] = {
    "image_load": "Preparando diagrama...",
    "detection_fusion": "Vision processor — YOLO e detecção visual...",
    "rag": "RAG researching — consultando base STRIDE...",
    "stride_llm": "LLM analyse — modelagem STRIDE...",
    "criticality": "LLM analyse — avaliação de criticidade...",
    "report": "Montando relatório final...",
}


def pipeline_phase_label(phase_key: str) -> str:
    """User-facing label for a pipeline phase key."""
    return PIPELINE_PHASE_LABELS.get(phase_key, phase_key)

TEXT_PREVIEW_LEN = 300


@dataclass(frozen=True)
class RagQuerySpec:
    label: str
    text: str

    def to_dict(self) -> dict[str, str]:
        return {"label": self.label, "text": self.text}


@dataclass
class RagChunkHit:
    chunk_id: str
    query_label: str
    query_index: int
    distance: float
    relevance_score: float
    source_doc: str
    text_preview: str
    text: str
    included_in_prompt: bool = False
    domains: str = ""
    stride_categories: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "query_label": self.query_label,
            "query_index": self.query_index,
            "distance": round(self.distance, 6),
            "relevance_score": round(self.relevance_score, 4),
            "source_doc": self.source_doc,
            "text_preview": self.text_preview,
            "included_in_prompt": self.included_in_prompt,
            "domains": self.domains,
            "stride_categories": self.stride_categories,
        }

    def formatted_for_prompt(self) -> str:
        tags: list[str] = [self.chunk_id]
        if self.domains:
            tags.append(self.domains.split(",")[0])
        if self.stride_categories:
            tags.append(self.stride_categories.split(",")[0])
        tags.append(f"rel={self.relevance_score:.2f}")
        return f"[{' | '.join(tags)}]\n{self.text}"


@dataclass
class RagMultiQueryResult:
    all_hits: list[RagChunkHit]
    prompt_hits: list[RagChunkHit]
    min_relevance: float
    max_total: int

    @property
    def chunks_filtered_out(self) -> int:
        passing = [h for h in self.all_hits if h.relevance_score >= self.min_relevance]
        dropped_by_relevance = len(self.all_hits) - len(passing)
        dropped_by_cap = max(0, len(passing) - self.max_total)
        return dropped_by_relevance + dropped_by_cap

    @property
    def avg_relevance(self) -> float:
        if not self.prompt_hits:
            return 0.0
        return sum(h.relevance_score for h in self.prompt_hits) / len(self.prompt_hits)


@dataclass
class PhaseTrace:
    name: str
    duration_ms: float = 0.0
    status: str = "ok"
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "duration_ms": round(self.duration_ms, 2),
            "status": self.status,
            **self.payload,
        }


@dataclass
class PipelineTrace:
    analysis_id: str
    filename: str
    phases: list[PhaseTrace] = field(default_factory=list)
    _phase_start: float = field(default=0.0, repr=False)

    @classmethod
    def new(cls, filename: str, analysis_id: Optional[str] = None) -> PipelineTrace:
        return cls(
            analysis_id=analysis_id or f"analysis-{uuid.uuid4().hex[:12]}",
            filename=filename,
        )

    @contextmanager
    def phase(self, name: str) -> Iterator[PhaseTrace]:
        phase = PhaseTrace(name=name)
        started = time.perf_counter()
        try:
            yield phase
            phase.status = "ok"
        except Exception:
            phase.status = "error"
            raise
        finally:
            phase.duration_ms = (time.perf_counter() - started) * 1000
            self.phases.append(phase)

    def to_dict(self) -> dict[str, Any]:
        return {
            "analysis_id": self.analysis_id,
            "filename": self.filename,
            "phases": [p.to_dict() for p in self.phases],
            "total_duration_ms": round(sum(p.duration_ms for p in self.phases), 2),
        }


def text_preview(text: str, limit: int = TEXT_PREVIEW_LEN) -> str:
    cleaned = (text or "").replace("\n", " ").strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 3] + "..."


def chunk_source_doc(metadata: Optional[dict]) -> str:
    if not metadata:
        return "unknown"
    return str(metadata.get("title") or metadata.get("fonte") or metadata.get("source") or "unknown")


def relevance_from_distance(distance: float) -> float:
    """Cosine distance in Chroma: 0 = identical. Map to [0, 1] relevance."""
    return max(0.0, min(1.0, 1.0 - float(distance)))


def log_pipeline_event(event: str, analysis_id: str, **payload: Any) -> None:
    """Emit a structured log line for pipeline/RAG observability."""
    import json

    entry = {"event": event, "analysis_id": analysis_id, **payload}
    serialized = json.dumps(entry, default=str, ensure_ascii=False)
    logger.bind(event=event, analysis_id=analysis_id, **payload).info(serialized)


__all__ = [
    "PIPELINE_PHASE_LABELS",
    "PipelinePhaseCallback",
    "PipelineTrace",
    "PhaseTrace",
    "RagChunkHit",
    "RagMultiQueryResult",
    "RagQuerySpec",
    "TEXT_PREVIEW_LEN",
    "chunk_source_doc",
    "log_pipeline_event",
    "pipeline_phase_label",
    "relevance_from_distance",
    "text_preview",
]
