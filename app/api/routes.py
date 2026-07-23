"""HTTP route handlers for ArchGuard-AI API."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException
from fastapi.concurrency import run_in_threadpool
from loguru import logger

from ..audit import save_execution
from ..core.schemas import StrideReport
from ..core.stride_engine import StrideEngineError, run_pipeline
from ..core.vision_detector import YoloDetector
from ..llm.model_catalog import get_default_model
from .dependencies import (
    UploadedDiagram,
    get_settings,
    get_uploaded_diagram_validate,
    get_yolo_detector,
)
from .schemas import AnalyzeRequestForm, EmbeddingProviderName, LLMProviderName
from .services import build_llm_provider, build_rag
from .settings import ApiSettings

router = APIRouter()


@router.get("/health", tags=["health"], summary="Health check")
def health() -> dict:
    """Returns `{\"status\": \"ok\"}` when the API is running."""
    return {"status": "ok"}


@router.post(
    "/api/v1/analyze",
    response_model=StrideReport,
    tags=["analysis"],
    summary="Analyze an architecture diagram",
    description=(
        "Upload a diagram file and receive a full STRIDE threat report.\n\n"
        "The `file` field is required. All other form fields are optional; "
        "when omitted, values are read from the server's environment variables."
    ),
)
async def analyze_diagram(
    diagram: Annotated[UploadedDiagram, Depends(get_uploaded_diagram_validate)],
    settings: Annotated[ApiSettings, Depends(get_settings)],
    yolo: Annotated[YoloDetector | None, Depends(get_yolo_detector)],
    provider: Annotated[
        LLMProviderName | None,
        Form(description="LLM provider (uses server default if omitted)"),
    ] = None,
    api_key: Annotated[
        str,
        Form(description="API key for cloud providers (omit for ollama / lmstudio)"),
    ] = "",
    base_url: Annotated[
        str,
        Form(description="Base URL for local providers (e.g. http://localhost:11434)"),
    ] = "",
    chat_model: Annotated[
        str,
        Form(description="Chat model name (uses server default if omitted)"),
    ] = "",
    vision_model: Annotated[
        str,
        Form(description="Vision/multimodal model name (uses server default if omitted)"),
    ] = "",
    embedding_provider: Annotated[
        EmbeddingProviderName | None,
        Form(description="Embedding provider (uses server default if omitted)"),
    ] = None,
    embedding_model: Annotated[
        str,
        Form(description="Embedding model name (uses server default if omitted)"),
    ] = "",
) -> StrideReport:
    form = AnalyzeRequestForm(
        provider=provider,
        api_key=api_key,
        base_url=base_url,
        chat_model=chat_model,
        vision_model=vision_model,
        embedding_provider=embedding_provider,
        embedding_model=embedding_model,
    )

    prov_name = form.provider or settings.default_provider
    prov_key = form.api_key or settings.default_api_key
    prov_url = form.base_url or settings.default_base_url

    prov_chat = (
        form.chat_model
        or settings.default_chat_model
        or get_default_model(prov_name, "chat")
    )
    prov_vision = (
        form.vision_model
        or settings.default_vision_model
        or get_default_model(prov_name, "vision")
    )

    emb_prov = form.embedding_provider or settings.default_embedding_provider
    emb_model = (
        form.embedding_model
        or settings.default_embedding_model
        or get_default_model(emb_prov, "embedding")
    )

    try:
        llm = build_llm_provider(
            provider_name=prov_name,
            api_key=prov_key,
            base_url=prov_url,
            chat_model=prov_chat,
            vision_model=prov_vision,
            local_providers=settings.local_providers,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    rag, embed_fn = build_rag(
        embedding_provider=emb_prov,
        embedding_model=emb_model,
        settings=settings,
    )

    logger.info(
        f"API analyze request: file={diagram.filename!r} provider={prov_name} "
        f"chat={prov_chat} vision={prov_vision} emb={emb_prov}/{emb_model}"
    )

    try:
        report = run_pipeline(
            file_bytes=diagram.content,
            filename=diagram.filename,
            provider=llm,
            yolo=yolo,
            rag=rag,
            embed_fn=embed_fn,
            conf_threshold=settings.yolo_confidence_threshold,
        )

        # Mirror Streamlit behavior: successful analyses are persisted in audit
        # history when DATABASE_URL is configured and storage backends are up.
        try:
            await run_in_threadpool(
                save_execution,
                report,
                execution_source="api",
                llm_provider=prov_name,
                embedding_provider=emb_prov,
                embedding_model=emb_model,
                diagram_bytes=diagram.content,
                diagram_filename=diagram.filename,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"API analysis saved report but could not persist audit history: {exc}")

        return report
    except StrideEngineError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
