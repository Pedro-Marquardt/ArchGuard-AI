"""Ollama provider — local models via the OpenAI-compatible endpoint.

No API key required (local daemon). Vision only works if the configured
`vision_model` is actually multimodal (e.g. `llava`, `llama3.2-vision`); if
the local model has no vision support, Ollama/the model will typically
return a text-only reply or an error — this is a documented limitation of
running fully local models rather than something this class can fix.
"""
from __future__ import annotations

import base64

from openai import OpenAI

from ..base import RETRY, LLMProvider

DEFAULT_BASE_URL = "http://localhost:11434"
DEFAULT_CHAT_MODEL = "llama3.1"
DEFAULT_VISION_MODEL = "llava"
DEFAULT_EMBEDDING_MODEL = "nomic-embed-text"


class OllamaProvider(LLMProvider):
    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        chat_model: str = DEFAULT_CHAT_MODEL,
        vision_model: str = DEFAULT_VISION_MODEL,
        embedding_model: str = DEFAULT_EMBEDDING_MODEL,
    ) -> None:
        base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        # Ollama serves an OpenAI-compatible API; "ollama" is an accepted
        # placeholder api_key since no real key is required locally.
        self._client = OpenAI(base_url=f"{base_url}/v1", api_key="ollama")
        self._chat_model = chat_model
        self._vision_model = vision_model
        self._embedding_model = embedding_model

    @property
    def name(self) -> str:
        return "ollama"

    @RETRY
    def chat(self, system: str, prompt: str, temperature: float = 0.2, max_tokens: int = 4096) -> str:
        response = self._client.chat.completions.create(
            model=self._chat_model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            temperature=temperature,
            max_tokens=max_tokens,
        )
        return response.choices[0].message.content or ""

    @RETRY
    def vision(self, system: str, prompt: str, image_bytes: bytes, media_type: str = "image/png") -> str:
        b64_image = base64.b64encode(image_bytes).decode("utf-8")
        response = self._client.chat.completions.create(
            model=self._vision_model,
            messages=[
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:{media_type};base64,{b64_image}"}},
                    ],
                },
            ],
            temperature=0.1,
            max_tokens=4096,
        )
        return response.choices[0].message.content or ""

    @RETRY
    def embeddings(self, texts: list[str]) -> list[list[float]]:
        response = self._client.embeddings.create(model=self._embedding_model, input=texts)
        return [item.embedding for item in response.data]
