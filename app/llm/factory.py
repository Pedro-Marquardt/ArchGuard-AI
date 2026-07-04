"""Factory for constructing an `LLMProvider` from a user-selected name.

This is the only place in the codebase (besides `app/llm/providers/`) that
knows about the concrete provider classes. UI/engine code must call
`get_provider(...)` instead of importing a provider directly.
"""
from __future__ import annotations

from .base import LLMProvider
from .providers.anthropic_provider import AnthropicProvider
from .providers.huggingface_provider import HuggingFaceProvider
from .providers.ollama_provider import OllamaProvider
from .providers.openai_provider import OpenAIProvider

SUPPORTED_PROVIDERS = ("openai", "anthropic", "ollama", "huggingface")

# Providers that run locally and therefore don't require an API key.
_NO_KEY_REQUIRED = {"ollama"}


def get_provider(name: str, api_key: str | None = None, **kwargs) -> LLMProvider:
    """Build an `LLMProvider` instance for the given provider name.

    Args:
        name: one of `SUPPORTED_PROVIDERS`.
        api_key: required for every provider except "ollama".
        **kwargs: forwarded to the provider constructor (e.g. `base_url` for
            ollama, or `chat_model`/`vision_model`/`embedding_model` overrides).

    Raises:
        ValueError: if `name` is unknown or a required API key is missing.
    """
    normalized = (name or "").strip().lower()
    if normalized not in SUPPORTED_PROVIDERS:
        raise ValueError(
            f"Unknown LLM provider '{name}'. Supported providers: {', '.join(SUPPORTED_PROVIDERS)}"
        )

    if normalized not in _NO_KEY_REQUIRED and not api_key:
        raise ValueError(f"LLM provider '{normalized}' requires an API key.")

    if normalized == "openai":
        return OpenAIProvider(api_key=api_key, **kwargs)
    if normalized == "anthropic":
        return AnthropicProvider(api_key=api_key, **kwargs)
    if normalized == "huggingface":
        return HuggingFaceProvider(api_key=api_key, **kwargs)
    if normalized == "ollama":
        return OllamaProvider(**kwargs)

    raise AssertionError("unreachable: unhandled provider name after validation")
