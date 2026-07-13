"""Shared helpers for LangChain structured-output agents."""
from __future__ import annotations

import json
import re
from typing import Any, Type, TypeVar

from langchain.output_parsers import OutputFixingParser, PydanticOutputParser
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


def _validate_structured_output(data: Any, model: Type[T]) -> T:
    if isinstance(data, model):
        return data
    if isinstance(data, dict):
        return model.model_validate(data)
    if isinstance(data, list) and len(data) == 1 and isinstance(data[0], dict):
        return model.model_validate(data[0])
    raise ValueError("structured agent expected a JSON object")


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

    parser = PydanticOutputParser(pydantic_object=model)
    fixing_parser = OutputFixingParser(parser=parser, max_retries=1)
    schema_prompt = (
        f"{prompt}\n\nReturn ONLY valid JSON (no markdown fences) matching this schema:\n"
        f"{parser.get_format_instructions()}\n\n"
        f"Schema:\n{json.dumps(model.model_json_schema())}"
    )

    raw = provider.chat(
        system=system, prompt=schema_prompt, temperature=temperature, max_tokens=max_tokens
    )
    parsed = fixing_parser.parse(raw)
    return _validate_structured_output(parsed, model)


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
        return _validate_structured_output(data, model)
