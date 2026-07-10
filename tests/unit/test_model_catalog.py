"""Unit tests for app.llm.model_catalog."""
from __future__ import annotations

from app.llm.model_catalog import (
    get_default_model,
    get_default_models,
    get_model_choices,
)


class TestModelCatalog:
    def test_openai_defaults(self):
        assert get_default_model("openai", "chat") == "gpt-4o-mini"
        assert get_default_model("openai", "vision") == "gpt-4o"

    def test_chat_choices_include_default(self):
        choices = get_model_choices("openai", "chat")
        assert "gpt-4o-mini" in choices

    def test_local_embedding_default(self):
        assert get_default_model("local", "embedding") == "paraphrase-multilingual-MiniLM-L12-v2"

    def test_get_default_models_returns_dict(self):
        models = get_default_models("ollama")
        assert "chat" in models
        assert models["chat"] == "llama3.1"
