"""Parse secret payloads (plain text, JSON string, or key/value dict)."""
from __future__ import annotations

import json
from typing import Any

from .base import SecretResolutionError

_JSON_KEY_CANDIDATES = (
    "api_key",
    "apiKey",
    "API_KEY",
    "token",
    "bedrock_token",
    "AWS_BEARER_TOKEN_BEDROCK",
    "secret",
    "value",
)


def extract_secret_value(raw: str | dict[str, Any]) -> str:
    """Return a credential string from plain text, JSON, or a dict payload."""
    if isinstance(raw, dict):
        for key in _JSON_KEY_CANDIDATES:
            val = raw.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        for val in raw.values():
            if isinstance(val, str) and val.strip():
                return val.strip()
        raise SecretResolutionError("Secret payload has no usable string value.")

    stripped = str(raw).strip()
    if not stripped:
        raise SecretResolutionError("Secret string is empty.")
    if stripped.startswith("{"):
        try:
            payload: Any = json.loads(stripped)
        except json.JSONDecodeError:
            return stripped
        if isinstance(payload, dict):
            return extract_secret_value(payload)
        raise SecretResolutionError("Secret JSON has no usable string value.")
    return stripped
