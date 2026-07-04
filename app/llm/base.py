"""Abstract interface every LLM provider must implement (Strategy pattern).

All AI functionality in ArchGuard-AI goes through this interface. Concrete
SDKs (openai, anthropic, huggingface_hub, ...) must never be imported outside
of `app/llm/providers/`.
"""
from __future__ import annotations

from abc import ABC, abstractmethod

from tenacity import retry, stop_after_attempt, wait_exponential

# Shared retry policy for transient network/API errors. Kept short so unit
# tests that intentionally simulate a transient failure stay fast.
RETRY = retry(
    reraise=True,
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=0.2, min=0.2, max=2),
)


class LLMProviderError(Exception):
    """Base error for all LLM provider failures."""


class EmbeddingsNotSupportedError(LLMProviderError):
    """Raised when a provider has no native embeddings endpoint."""


class VisionNotSupportedError(LLMProviderError):
    """Raised when a provider/model combination has no vision support."""


class LLMProvider(ABC):
    """Common contract for chat, vision and embeddings across all providers."""

    @abstractmethod
    def chat(self, system: str, prompt: str, temperature: float = 0.2, max_tokens: int = 4096) -> str:
        """Plain text chat completion."""

    @abstractmethod
    def vision(self, system: str, prompt: str, image_bytes: bytes, media_type: str = "image/png") -> str:
        """Multimodal completion: analyze an image alongside a text prompt."""

    @abstractmethod
    def embeddings(self, texts: list[str]) -> list[list[float]]:
        """Return one embedding vector per input text."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Short machine-readable provider name (e.g. 'openai')."""
