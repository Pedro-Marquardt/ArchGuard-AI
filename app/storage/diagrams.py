"""Diagram upload/download helpers for execution audit."""
from __future__ import annotations

from pathlib import PurePath
from typing import Any

from loguru import logger

from ..config import s3_bucket_diagrams, s3_enabled
from .s3_client import get_s3_client

DIAGRAMA_OFICIAL = "diagrama_oficial"
DIAGRAMA_FLOW_DATA = "diagrama_flow_data"
DIAGRAMA_APRIMORADO = "diagrama_aprimorado"

_MERMAID_CONTENT_TYPE = "text/plain"

_CONTENT_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".svg": "image/svg+xml",
    ".xml": "application/xml",
    ".drawio": "application/xml",
    ".mmd": _MERMAID_CONTENT_TYPE,
}


def content_type_for_filename(filename: str) -> str:
    ext = PurePath(filename).suffix.lower()
    return _CONTENT_TYPES.get(ext, "application/octet-stream")


def _safe_analysis_id(analysis_id: str) -> str:
    return analysis_id.strip().replace("/", "_")


def artifact_key(analysis_id: str, artifact_name: str, ext: str) -> str:
    """S3 object key: executions/{analysis_id}/{artifact_name}{ext}."""
    ext_norm = ext.lower() if ext.startswith(".") else f".{ext.lower()}"
    if ext_norm == ".jpeg":
        ext_norm = ".jpg"
    return f"executions/{_safe_analysis_id(analysis_id)}/{artifact_name}{ext_norm}"


def diagram_key(analysis_id: str, filename: str) -> str:
    """Legacy key — delegates to diagrama_oficial."""
    ext = PurePath(filename).suffix.lower() or ".png"
    if ext == ".jpeg":
        ext = ".jpg"
    return artifact_key(analysis_id, DIAGRAMA_OFICIAL, ext)


def _s3_ref(bucket: str, key: str, content_type: str) -> dict[str, str]:
    return {"bucket": bucket, "key": key, "content_type": content_type}


def upload_artifact(
    *,
    analysis_id: str,
    artifact_name: str,
    data: bytes,
    ext: str,
    content_type: str | None = None,
) -> tuple[str, str, str] | None:
    """Upload one artifact. Returns (bucket, key, content_type) or None on failure."""
    if not s3_enabled() or not data:
        return None

    bucket = s3_bucket_diagrams()
    key = artifact_key(analysis_id, artifact_name, ext)
    mime = content_type or content_type_for_filename(f"file{ext}")

    try:
        client = get_s3_client()
        client.put_object(Bucket=bucket, Key=key, Body=data, ContentType=mime)
        logger.info(f"Artefato salvo em s3://{bucket}/{key}")
        return bucket, key, mime
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"Falha ao enviar artefato para S3 ({artifact_name}): {exc}")
        return None


def upload_diagram(
    *,
    analysis_id: str,
    filename: str,
    data: bytes,
    content_type: str | None = None,
) -> tuple[str, str, str] | None:
    """Upload official diagram bytes (legacy wrapper)."""
    ext = PurePath(filename).suffix.lower() or ".png"
    return upload_artifact(
        analysis_id=analysis_id,
        artifact_name=DIAGRAMA_OFICIAL,
        data=data,
        ext=ext,
        content_type=content_type or content_type_for_filename(filename),
    )


def build_diagrams_s3_refs(
    *,
    analysis_id: str,
    official_bytes: bytes | None,
    filename: str,
    mermaid: str,
    improved: str | None = None,
) -> dict[str, Any]:
    """Upload execution diagrams and return JSONB-ready refs dict."""
    refs: dict[str, Any] = {}

    if official_bytes and filename:
        uploaded = upload_diagram(
            analysis_id=analysis_id,
            filename=filename,
            data=official_bytes,
        )
        if uploaded:
            bucket, key, mime = uploaded
            refs[DIAGRAMA_OFICIAL] = _s3_ref(bucket, key, mime)

    if mermaid and mermaid.strip():
        uploaded = upload_artifact(
            analysis_id=analysis_id,
            artifact_name=DIAGRAMA_FLOW_DATA,
            data=mermaid.encode("utf-8"),
            ext=".mmd",
            content_type=_MERMAID_CONTENT_TYPE,
        )
        if uploaded:
            bucket, key, mime = uploaded
            refs[DIAGRAMA_FLOW_DATA] = _s3_ref(bucket, key, mime)

    if improved and improved.strip():
        uploaded = upload_artifact(
            analysis_id=analysis_id,
            artifact_name=DIAGRAMA_APRIMORADO,
            data=improved.encode("utf-8"),
            ext=".mmd",
            content_type=_MERMAID_CONTENT_TYPE,
        )
        if uploaded:
            bucket, key, mime = uploaded
            refs[DIAGRAMA_APRIMORADO] = _s3_ref(bucket, key, mime)

    return refs


def download_diagram(*, bucket: str, key: str) -> bytes | None:
    """Fetch diagram object bytes from S3."""
    if not s3_enabled() or not bucket or not key:
        return None
    try:
        client = get_s3_client()
        response = client.get_object(Bucket=bucket, Key=key)
        return response["Body"].read()
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"Falha ao baixar diagrama s3://{bucket}/{key}: {exc}")
        return None


__all__ = [
    "DIAGRAMA_APRIMORADO",
    "DIAGRAMA_FLOW_DATA",
    "DIAGRAMA_OFICIAL",
    "artifact_key",
    "build_diagrams_s3_refs",
    "content_type_for_filename",
    "diagram_key",
    "download_diagram",
    "upload_artifact",
    "upload_diagram",
]
