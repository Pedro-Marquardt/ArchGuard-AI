"""OpenAI provider — ChatGPT text + vision, text-embedding-3-small embeddings."""
from __future__ import annotations

import base64

from openai import OpenAI

from ..base import RETRY, LLMProvider

DEFAULT_CHAT_MODEL = "gpt-4o-mini"
DEFAULT_VISION_MODEL = "gpt-4o"
DEFAULT_EMBEDDING_MODEL = "text-embedding-3-small"


class OpenAIProvider(LLMProvider):
    def __init__(
        self,
        api_key: str,
        chat_model: str = DEFAULT_CHAT_MODEL,
        vision_model: str = DEFAULT_VISION_MODEL,
        embedding_model: str = DEFAULT_EMBEDDING_MODEL,
    ) -> None:
        if not api_key:
            raise ValueError("OpenAI provider requires an API key.")
        self._client = OpenAI(api_key=api_key)
        self._chat_model = chat_model
        self._vision_model = vision_model
        self._embedding_model = embedding_model

    @property
    def name(self) -> str:
        return "openai"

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
