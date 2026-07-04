"""Anthropic provider — Claude text + vision. No native embeddings endpoint.

Embeddings: Anthropic does not expose an embeddings API. Callers must fall
back to a local `sentence-transformers` embed_fn (see app/core/rag_store.py)
when this provider is active. Calling `embeddings()` here raises
`EmbeddingsNotSupportedError` with that guidance rather than failing silently.
"""
from __future__ import annotations

import base64

import anthropic

from ..base import RETRY, EmbeddingsNotSupportedError, LLMProvider

DEFAULT_CHAT_MODEL = "claude-sonnet-4-20250514"
DEFAULT_MAX_TOKENS = 4096


class AnthropicProvider(LLMProvider):
    def __init__(self, api_key: str, model: str = DEFAULT_CHAT_MODEL) -> None:
        if not api_key:
            raise ValueError("Anthropic provider requires an API key.")
        self._client = anthropic.Anthropic(api_key=api_key)
        self._model = model

    @property
    def name(self) -> str:
        return "anthropic"

    @staticmethod
    def _extract_text(content_blocks) -> str:
        return "".join(block.text for block in content_blocks if getattr(block, "type", None) == "text")

    @staticmethod
    def _is_temperature_unsupported_error(exc: Exception) -> bool:
        """Detect the "`temperature` is deprecated for this model" 400 error
        raised by some newer Claude models (e.g. claude-sonnet-5). Detected by
        message content rather than model name so it stays correct as new
        models are released without needing a hardcoded allow/deny list."""
        message = str(exc).lower()
        return "temperature" in message and ("deprecated" in message or "not supported" in message)

    def _create_message(self, *, max_tokens: int, temperature: float, system: str, messages: list[dict]):
        """Call `messages.create`, transparently retrying without `temperature`
        if the active model rejects that parameter (some newer models only
        accept their default sampling settings)."""
        try:
            return self._client.messages.create(
                model=self._model,
                max_tokens=max_tokens,
                temperature=temperature,
                system=system,
                messages=messages,
            )
        except anthropic.BadRequestError as exc:
            if not self._is_temperature_unsupported_error(exc):
                raise
            return self._client.messages.create(
                model=self._model,
                max_tokens=max_tokens,
                system=system,
                messages=messages,
            )

    @RETRY
    def chat(self, system: str, prompt: str, temperature: float = 0.2, max_tokens: int = 4096) -> str:
        response = self._create_message(
            max_tokens=max_tokens,
            temperature=temperature,
            system=system,
            messages=[{"role": "user", "content": prompt}],
        )
        return self._extract_text(response.content)

    @RETRY
    def vision(self, system: str, prompt: str, image_bytes: bytes, media_type: str = "image/png") -> str:
        b64_image = base64.b64encode(image_bytes).decode("utf-8")
        response = self._create_message(
            max_tokens=DEFAULT_MAX_TOKENS,
            temperature=0.1,
            system=system,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {"type": "base64", "media_type": media_type, "data": b64_image},
                        },
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
        )
        return self._extract_text(response.content)

    def embeddings(self, texts: list[str]) -> list[list[float]]:
        raise EmbeddingsNotSupportedError(
            "Anthropic has no native embeddings endpoint. Use the local "
            "sentence-transformers fallback (RagStore's default embed_fn) instead."
        )
