"""Runtime settings for the ArchGuard-AI FastAPI service."""
from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict


class ApiSettings(BaseModel):
    """API runtime settings resolved from environment variables."""

    model_config = ConfigDict(frozen=True)

    default_provider: str
    default_chat_model: str
    default_vision_model: str
    default_base_url: str
    default_api_key: str | None

    default_embedding_provider: str
    default_embedding_model: str
    default_embedding_base_url: str
    default_embedding_api_key: str | None

    yolo_confidence_threshold: float
    yolo_model_path: Path
    max_upload_bytes: int
    local_providers: frozenset[str]

    @classmethod
    def from_env(cls) -> "ApiSettings":
        repo_root = Path(__file__).resolve().parent.parent.parent

        model_path = Path(os.getenv("YOLO_MODEL_PATH", "models/archguard-v1.onnx"))
        if not model_path.is_absolute():
            model_path = repo_root / model_path

        return cls(
            default_provider=os.getenv("LLM_PROVIDER", "ollama"),
            default_chat_model=os.getenv("LLM_CHAT_MODEL", ""),
            default_vision_model=os.getenv("LLM_VISION_MODEL", ""),
            default_base_url=os.getenv(
                "LLM_BASE_URL",
                os.getenv(
                    "OLLAMA_BASE_URL",
                    os.getenv("LMSTUDIO_BASE_URL", "http://localhost:11434"),
                ),
            ),
            default_api_key=os.getenv("LLM_API_KEY"),
            default_embedding_provider=os.getenv("EMBEDDING_PROVIDER", "local"),
            default_embedding_model=os.getenv("EMBEDDING_MODEL", ""),
            default_embedding_base_url=os.getenv("EMBEDDING_BASE_URL", ""),
            default_embedding_api_key=os.getenv("EMBEDDING_API_KEY"),
            yolo_confidence_threshold=float(os.getenv("YOLO_CONF", "0.40")),
            yolo_model_path=model_path,
            max_upload_bytes=50 * 1024 * 1024, # 50 MB
            local_providers=frozenset({"ollama", "lmstudio"}),
        )
