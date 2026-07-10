"""LM Studio provider — local models via OpenAI-compatible endpoint."""
from __future__ import annotations

import base64
import os

from openai import OpenAI

from ..base import RETRY, LLMProvider

DEFAULT_BASE_URL = os.environ.get("LMSTUDIO_BASE_URL", "http://localhost:1234")
DEFAULT_CHAT_MODEL = "local-model"
DEFAULT_VISION_MODEL = "local-model"
DEFAULT_EMBEDDING_MODEL = "text-embedding-nomic-embed-text-v1.5"
_PLACEHOLDER_API_KEY = "lm-studio"


class LMStudioProvider(LLMProvider):
    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        api_key: str | None = None,
        chat_model: str = DEFAULT_CHAT_MODEL,
        vision_model: str = DEFAULT_VISION_MODEL,
        embedding_model: str = DEFAULT_EMBEDDING_MODEL,
    ) -> None:
        base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        if not base_url.endswith("/v1"):
            base_url = f"{base_url}/v1"
        self._client = OpenAI(base_url=base_url, api_key=(api_key or _PLACEHOLDER_API_KEY))
        self._chat_model = chat_model
        self._vision_model = vision_model
        self._embedding_model = embedding_model

    @property
    def name(self) -> str:
        return "lmstudio"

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
