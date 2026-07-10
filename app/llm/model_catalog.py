"""Central catalog of LLM model choices and defaults per provider."""
from __future__ import annotations

from typing import Literal

from .providers.anthropic_provider import DEFAULT_CHAT_MODEL as ANTHROPIC_DEFAULT_CHAT
from .providers.bedrock_provider import DEFAULT_CHAT_MODEL as BEDROCK_DEFAULT_CHAT
from .providers.bedrock_provider import DEFAULT_VISION_MODEL as BEDROCK_DEFAULT_VISION
from .providers.lmstudio_provider import DEFAULT_CHAT_MODEL as LMSTUDIO_DEFAULT_CHAT
from .providers.lmstudio_provider import DEFAULT_EMBEDDING_MODEL as LMSTUDIO_DEFAULT_EMBED
from .providers.lmstudio_provider import DEFAULT_VISION_MODEL as LMSTUDIO_DEFAULT_VISION
from .providers.ollama_provider import DEFAULT_CHAT_MODEL as OLLAMA_DEFAULT_CHAT
from .providers.ollama_provider import DEFAULT_EMBEDDING_MODEL as OLLAMA_DEFAULT_EMBED
from .providers.ollama_provider import DEFAULT_VISION_MODEL as OLLAMA_DEFAULT_VISION
from .providers.openai_provider import DEFAULT_CHAT_MODEL as OPENAI_DEFAULT_CHAT
from .providers.openai_provider import DEFAULT_EMBEDDING_MODEL as OPENAI_DEFAULT_EMBED
from .providers.openai_provider import DEFAULT_VISION_MODEL as OPENAI_DEFAULT_VISION

ModelKind = Literal["chat", "vision", "embedding"]

_LOCAL_EMBEDDING_DEFAULT = "paraphrase-multilingual-MiniLM-L12-v2"

_LOCAL_EMBEDDING_MODELS = (
    "paraphrase-multilingual-MiniLM-L12-v2",
    "all-MiniLM-L6-v2",
    "intfloat/multilingual-e5-base",
)

_CATALOG: dict[str, dict[str, tuple[str, ...]]] = {
    "openai": {
        "chat": ("gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"),
        "vision": ("gpt-4o", "gpt-4o-mini"),
        "embedding": ("text-embedding-3-small", "text-embedding-3-large"),
    },
    "anthropic": {
        "chat": (
            "claude-haiku-4-5-20251001",
            "claude-sonnet-5",
            "claude-opus-4-8",
            "claude-sonnet-4-20250514",
        ),
        "vision": (
            "claude-haiku-4-5-20251001",
            "claude-sonnet-5",
            "claude-opus-4-8",
            "claude-sonnet-4-20250514",
        ),
        "embedding": (),
    },
    "bedrock": {
        "chat": (
            "us.anthropic.claude-3-5-haiku-20241022-v1:0",
            "us.anthropic.claude-3-5-sonnet-20241022-v2:0",
        ),
        "vision": (
            "us.anthropic.claude-3-5-haiku-20241022-v1:0",
            "us.anthropic.claude-3-5-sonnet-20241022-v2:0",
        ),
        "embedding": (),
    },
    "ollama": {
        "chat": ("llama3.1", "mistral", "qwen2.5"),
        "vision": ("llava", "llama3.2-vision"),
        "embedding": ("nomic-embed-text", "mxbai-embed-large"),
    },
    "lmstudio": {
        "chat": ("local-model",),
        "vision": ("local-model",),
        "embedding": ("text-embedding-nomic-embed-text-v1.5",),
    },
    "local": {
        "chat": (),
        "vision": (),
        "embedding": _LOCAL_EMBEDDING_MODELS,
    },
}

_DEFAULTS: dict[str, dict[str, str]] = {
    "openai": {
        "chat": OPENAI_DEFAULT_CHAT,
        "vision": OPENAI_DEFAULT_VISION,
        "embedding": OPENAI_DEFAULT_EMBED,
    },
    "anthropic": {"chat": ANTHROPIC_DEFAULT_CHAT, "vision": ANTHROPIC_DEFAULT_CHAT, "embedding": ""},
    "bedrock": {"chat": BEDROCK_DEFAULT_CHAT, "vision": BEDROCK_DEFAULT_VISION, "embedding": ""},
    "ollama": {
        "chat": OLLAMA_DEFAULT_CHAT,
        "vision": OLLAMA_DEFAULT_VISION,
        "embedding": OLLAMA_DEFAULT_EMBED,
    },
    "lmstudio": {
        "chat": LMSTUDIO_DEFAULT_CHAT,
        "vision": LMSTUDIO_DEFAULT_VISION,
        "embedding": LMSTUDIO_DEFAULT_EMBED,
    },
    "local": {"chat": "", "vision": "", "embedding": _LOCAL_EMBEDDING_DEFAULT},
}

EMBEDDING_PROVIDER_CHOICES = ("local", "openai", "ollama", "lmstudio")

LLM_PROVIDER_LABELS = {
    "openai": "ChatGPT (OpenAI)",
    "anthropic": "Claude (Anthropic)",
    "bedrock": "AWS Bedrock",
    "ollama": "Ollama (local)",
    "lmstudio": "LM Studio (local)",
}

EMBEDDING_PROVIDER_LABELS = {
    "local": "Local (sentence-transformers)",
    "openai": "ChatGPT (OpenAI)",
    "ollama": "Ollama (local)",
    "lmstudio": "LM Studio (local)",
}


def get_model_choices(provider: str, kind: ModelKind) -> tuple[str, ...]:
    normalized = (provider or "").strip().lower()
    choices = _CATALOG.get(normalized, {}).get(kind, ())
    default = get_default_model(normalized, kind)
    if default and default not in choices:
        return (default, *choices)
    return choices or ((default,) if default else ())


def get_default_model(provider: str, kind: ModelKind) -> str:
    normalized = (provider or "").strip().lower()
    return _DEFAULTS.get(normalized, {}).get(kind, "")


def get_default_models(provider: str) -> dict[str, str]:
    normalized = (provider or "").strip().lower()
    return dict(_DEFAULTS.get(normalized, {}))
