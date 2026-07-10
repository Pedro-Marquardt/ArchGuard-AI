"""Shared helpers for LangChain structured-output agents."""
from __future__ import annotations

import json
import re
from typing import Any, Type, TypeVar

from pydantic import BaseModel

from ...config import agents_enabled
from ...llm.base import LLMProvider

T = TypeVar("T", bound=BaseModel)
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)


def extract_json(text: str) -> Any:
    text = (text or "").strip()
    fence = _JSON_FENCE_RE.search(text)
    if fence:
        text = fence.group(1).strip()
    return json.loads(text)


def invoke_structured(
    provider: LLMProvider,
    system: str,
    prompt: str,
    model: Type[T],
    *,
    temperature: float = 0.2,
    max_tokens: int = 4096,
) -> T:
    if not agents_enabled():
        raise RuntimeError("agents disabled")
    schema_prompt = (
        f"{prompt}\n\nReturn ONLY valid JSON (no markdown fences) matching this schema:\n"
        f"{json.dumps(model.model_json_schema())}"
    )
    raw = provider.chat(
        system=system, prompt=schema_prompt, temperature=temperature, max_tokens=max_tokens
    )
    data = extract_json(raw)
    if isinstance(data, dict):
        return model.model_validate(data)
    raise ValueError("structured agent expected a JSON object")


def invoke_structured_or_json(
    provider: LLMProvider,
    system: str,
    prompt: str,
    model: Type[T],
    *,
    temperature: float = 0.2,
    max_tokens: int = 4096,
) -> T:
    try:
        return invoke_structured(provider, system, prompt, model, temperature=temperature, max_tokens=max_tokens)
    except Exception:
        raw = provider.chat(system=system, prompt=prompt, temperature=temperature, max_tokens=max_tokens)
        data = extract_json(raw)
        if isinstance(data, dict):
            return model.model_validate(data)
        raise
