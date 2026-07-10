"""AWS Bedrock provider — Converse API with Bedrock API key (bearer token)."""
from __future__ import annotations

import os
from typing import Any

from ..base import RETRY, EmbeddingsNotSupportedError, LLMProvider

DEFAULT_REGION = "us-east-1"
DEFAULT_CHAT_MODEL = "us.anthropic.claude-3-5-haiku-20241022-v1:0"
DEFAULT_VISION_MODEL = DEFAULT_CHAT_MODEL

_MEDIA_TO_BEDROCK = {
    "image/png": "png",
    "image/jpeg": "jpeg",
    "image/jpg": "jpeg",
    "image/gif": "gif",
    "image/webp": "webp",
}


def _bedrock_image_format(media_type: str) -> str:
    return _MEDIA_TO_BEDROCK.get(media_type.lower(), "png")


def _extract_text(content_blocks: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for block in content_blocks:
        if isinstance(block, dict) and "text" in block:
            parts.append(str(block["text"]))
    return "".join(parts)


class BedrockProvider(LLMProvider):
    def __init__(
        self,
        api_key: str,
        region: str = DEFAULT_REGION,
        chat_model: str = DEFAULT_CHAT_MODEL,
        vision_model: str = DEFAULT_VISION_MODEL,
    ) -> None:
        if not api_key:
            raise ValueError("Bedrock provider requires an API key (Bedrock bearer token).")
        import boto3

        self._region = region or DEFAULT_REGION
        self._chat_model = chat_model
        self._vision_model = vision_model
        # boto3 reads AWS_BEARER_TOKEN_BEDROCK from the process environment.
        os.environ["AWS_BEARER_TOKEN_BEDROCK"] = api_key
        self._client = boto3.client("bedrock-runtime", region_name=self._region)

    @property
    def name(self) -> str:
        return "bedrock"

    @RETRY
    def chat(self, system: str, prompt: str, temperature: float = 0.2, max_tokens: int = 4096) -> str:
        response = self._client.converse(
            modelId=self._chat_model,
            system=[{"text": system}],
            messages=[{"role": "user", "content": [{"text": prompt}]}],
            inferenceConfig={
                "maxTokens": max_tokens,
                "temperature": temperature,
            },
        )
        return _extract_text(response["output"]["message"]["content"])

    @RETRY
    def vision(self, system: str, prompt: str, image_bytes: bytes, media_type: str = "image/png") -> str:
        response = self._client.converse(
            modelId=self._vision_model,
            system=[{"text": system}],
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"text": prompt},
                        {
                            "image": {
                                "format": _bedrock_image_format(media_type),
                                "source": {"bytes": image_bytes},
                            }
                        },
                    ],
                }
            ],
            inferenceConfig={"maxTokens": 4096, "temperature": 0.1},
        )
        return _extract_text(response["output"]["message"]["content"])

    def embeddings(self, texts: list[str]) -> list[list[float]]:
        raise EmbeddingsNotSupportedError(
            "Bedrock has no native embeddings endpoint in this provider. "
            "Use the local sentence-transformers fallback (RagStore default embed_fn)."
        )
