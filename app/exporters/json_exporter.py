"""JSON exporter: serializes a StrideReport to indented, UTF-8 JSON bytes.

Straightforward per PROMPT_MASTER_ARCHGUARD.md Fase 6, Tarefa 6.1 -- Pydantic's
own `model_dump_json()` already handles enum/datetime serialization correctly.
"""
from __future__ import annotations

from ..core.schemas import StrideReport


def export_json(report: StrideReport) -> bytes:
    """Serialize a StrideReport to human-readable (indented) UTF-8 JSON bytes."""
    return report.model_dump_json(indent=2).encode("utf-8")


__all__ = ["export_json"]
