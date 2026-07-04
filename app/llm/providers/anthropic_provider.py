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

    @RETRY
    def chat(self, system: str, prompt: str, temperature: float = 0.2, max_tokens: int = 4096) -> str:
        response = self._client.messages.create(
            model=self._model,
            max_tokens=max_tokens,
            temperature=temperature,
            system=system,
            messages=[{"role": "user", "content": prompt}],
        )
        return self._extract_text(response.content)

    @RETRY
    def vision(self, system: str, prompt: str, image_bytes: bytes, media_type: str = "image/png") -> str:
        b64_image = base64.b64encode(image_bytes).decode("utf-8")
        response = self._client.messages.create(
            model=self._model,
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
