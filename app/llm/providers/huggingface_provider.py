"""HuggingFace provider — Inference API via huggingface_hub.InferenceClient.

Vision requires a multimodal chat model to be available behind the Inference
API/endpoint (e.g. Qwen2-VL); text-only models will simply ignore the image
or error out, which is a limitation of the selected model, not this class.
"""
from __future__ import annotations

import numpy as np
from huggingface_hub import InferenceClient

from ..base import RETRY, LLMProvider

DEFAULT_CHAT_MODEL = "meta-llama/Llama-3.1-8B-Instruct"
DEFAULT_VISION_MODEL = "Qwen/Qwen2-VL-7B-Instruct"
DEFAULT_EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"


def _to_sentence_embeddings(raw, num_texts: int) -> list[list[float]]:
    """Normalize huggingface_hub `feature_extraction` output to one vector per input text.

    The Inference API can return either already-pooled sentence embeddings
    (shape: [num_texts, dim]) or per-token embeddings (shape: [num_texts,
    tokens, dim], or just [tokens, dim] for a single input) depending on the
    model. Mean-pool over the token axis whenever it is present.
    """
    arr = np.array(raw, dtype=float)
    if arr.ndim == 3:
        arr = arr.mean(axis=1)
    elif arr.ndim == 2 and num_texts == 1:
        arr = arr.mean(axis=0, keepdims=True)
    return arr.tolist()


class HuggingFaceProvider(LLMProvider):
    def __init__(
        self,
        api_key: str,
        chat_model: str = DEFAULT_CHAT_MODEL,
        vision_model: str = DEFAULT_VISION_MODEL,
        embedding_model: str = DEFAULT_EMBEDDING_MODEL,
    ) -> None:
        if not api_key:
            raise ValueError("HuggingFace provider requires an API key.")
        self._client = InferenceClient(token=api_key)
        self._chat_model = chat_model
        self._vision_model = vision_model
        self._embedding_model = embedding_model

    @property
    def name(self) -> str:
        return "huggingface"

    @RETRY
    def chat(self, system: str, prompt: str, temperature: float = 0.2, max_tokens: int = 4096) -> str:
        completion = self._client.chat_completion(
            model=self._chat_model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            temperature=max(temperature, 0.01),
            max_tokens=max_tokens,
        )
        return completion.choices[0].message.content or ""

    @RETRY
    def vision(self, system: str, prompt: str, image_bytes: bytes, media_type: str = "image/png") -> str:
        import base64

        b64_image = base64.b64encode(image_bytes).decode("utf-8")
        completion = self._client.chat_completion(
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
            max_tokens=4096,
        )
        return completion.choices[0].message.content or ""

    @RETRY
    def embeddings(self, texts: list[str]) -> list[list[float]]:
        raw = self._client.feature_extraction(texts, model=self._embedding_model)
        return _to_sentence_embeddings(raw, num_texts=len(texts))
