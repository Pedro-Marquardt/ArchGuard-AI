"""Object storage for audit artifacts (MinIO / S3)."""
from __future__ import annotations

from .diagrams import (
    DIAGRAMA_APRIMORADO,
    DIAGRAMA_FLOW_DATA,
    DIAGRAMA_OFICIAL,
    artifact_key,
    build_diagrams_s3_refs,
    content_type_for_filename,
    diagram_key,
    download_diagram,
    upload_artifact,
    upload_diagram,
)
from .s3_client import check_s3_health, get_s3_client

__all__ = [
    "DIAGRAMA_APRIMORADO",
    "DIAGRAMA_FLOW_DATA",
    "DIAGRAMA_OFICIAL",
    "artifact_key",
    "build_diagrams_s3_refs",
    "check_s3_health",
    "content_type_for_filename",
    "diagram_key",
    "download_diagram",
    "get_s3_client",
    "upload_artifact",
    "upload_diagram",
]
