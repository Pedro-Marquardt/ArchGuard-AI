"""ArchGuard-AI REST API bootstrap.

This module keeps application wiring minimal:
- build FastAPI app
- register middleware and routers
- load process-level runtime state at startup
"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .routes import router
from .services import load_yolo_detector
from .settings import ApiSettings


def create_app() -> FastAPI:
    settings = ApiSettings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.settings = settings
        app.state.yolo = load_yolo_detector(settings.yolo_model_path)
        yield

    app = FastAPI(
        title="ArchGuard-AI API",
        description=(
            "REST API for STRIDE threat modelling on architecture diagrams.\n\n"
            "Send a diagram image (PNG/JPG/SVG/XML) to `/api/v1/analyze` and receive "
            "a full STRIDE report as JSON."
        ),
        version="1.0.0",
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )

    app.include_router(router)
    return app


app: FastAPI = create_app()
