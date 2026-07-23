"""Pydantic request schemas for the ArchGuard-AI REST API."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

LLMProviderName = Literal["ollama", "openai", "anthropic", "bedrock", "lmstudio"]
EmbeddingProviderName = Literal["ollama", "local", "openai", "lmstudio"]


class AnalyzeRequestForm(BaseModel):
    """Multipart form fields accompanying the diagram upload on `/api/v1/analyze`.

    All fields are optional; omitted values fall back to the server's
    environment-variable defaults (`LLM_PROVIDER`, `LLM_CHAT_MODEL`, etc.).
    Free-text fields default to an empty string (instead of `None`) so
    Swagger UI renders them as empty inputs instead of pre-filling the
    OpenAPI mock value `"string"`.
    """

    provider: Optional[LLMProviderName] = Field(
        default=None, description="LLM provider (uses server default if omitted)"
    )
    api_key: str = Field(
        default="", description="API key for cloud providers (omit for ollama / lmstudio)"
    )
    base_url: str = Field(
        default="", description="Base URL for local providers (e.g. http://localhost:11434)"
    )
    chat_model: str = Field(
        default="", description="Chat model name (uses server default if omitted)"
    )
    vision_model: str = Field(
        default="", description="Vision/multimodal model name (uses server default if omitted)"
    )
    embedding_provider: Optional[EmbeddingProviderName] = Field(
        default=None, description="Embedding provider (uses server default if omitted)"
    )
    embedding_model: str = Field(
        default="", description="Embedding model name (uses server default if omitted)"
    )
