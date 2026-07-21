"""FastAPI dependencies for request parsing and validation."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Optional

from fastapi import Depends, File, HTTPException, Request, UploadFile

from ..core.vision_detector import YoloDetector
from .settings import ApiSettings


@dataclass(frozen=True)
class UploadedDiagram:
    """Validated diagram upload, ready to be handed to `run_pipeline`."""

    filename: str
    content: bytes


def get_settings(request: Request) -> ApiSettings:
    """Return app-level API settings from FastAPI state."""
    return request.app.state.settings


def get_yolo_detector(request: Request) -> Optional[YoloDetector]:
    """Return cached YOLO detector loaded at startup (or None)."""
    return request.app.state.yolo


async def get_uploaded_diagram_validate(
    settings: Annotated[ApiSettings, Depends(get_settings)],
    file: Annotated[
        UploadFile,
        File(description="Architecture diagram (PNG / JPG / SVG / XML draw.io)"),
    ],
) -> UploadedDiagram:
    """Read and validate uploaded file using a bounded streaming strategy."""
    chunk_size = 1024 * 1024
    chunks: list[bytes] = []
    total = 0

    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > settings.max_upload_bytes:
            raise HTTPException(
                status_code=413,
                detail=(
                    "File too large. Maximum allowed size is "
                    f"{settings.max_upload_bytes // (1024 * 1024)} MB."
                ),
            )
        chunks.append(chunk)

    content = b"".join(chunks)
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    return UploadedDiagram(filename=file.filename or "diagram", content=content)
