"""Unit tests for the multi-LLM provider abstraction (app/llm).

No real network calls are made: every SDK client class is patched at the
constructor call site inside each provider module.
"""
from __future__ import annotations

from types import SimpleNamespace

import anthropic
import pytest

from app.llm.base import EmbeddingsNotSupportedError, LLMProvider
from app.llm.factory import SUPPORTED_PROVIDERS, get_provider
from app.llm.providers.anthropic_provider import AnthropicProvider
from app.llm.providers.huggingface_provider import HuggingFaceProvider, _to_sentence_embeddings
from app.llm.providers.ollama_provider import OllamaProvider
from app.llm.providers.openai_provider import OpenAIProvider


def _fake_openai_chat_response(text: str):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])


def _fake_openai_embeddings_response(vectors: list[list[float]]):
    return SimpleNamespace(data=[SimpleNamespace(embedding=v) for v in vectors])


class TestOpenAIProvider:
    def test_requires_api_key(self):
        with pytest.raises(ValueError):
            OpenAIProvider(api_key="")

    def test_chat_returns_text(self, mocker):
        mock_client_cls = mocker.patch("app.llm.providers.openai_provider.OpenAI")
        mock_client = mock_client_cls.return_value
        mock_client.chat.completions.create.return_value = _fake_openai_chat_response("hello world")

        provider = OpenAIProvider(api_key="sk-test")
        result = provider.chat(system="sys", prompt="hi")

        assert result == "hello world"
        assert provider.name == "openai"
        mock_client.chat.completions.create.assert_called_once()
        _, kwargs = mock_client.chat.completions.create.call_args
        assert kwargs["model"] == "gpt-4o-mini"

    def test_vision_uses_vision_model_and_encodes_image(self, mocker):
        mock_client_cls = mocker.patch("app.llm.providers.openai_provider.OpenAI")
        mock_client = mock_client_cls.return_value
        mock_client.chat.completions.create.return_value = _fake_openai_chat_response('["gateway"]')

        provider = OpenAIProvider(api_key="sk-test")
        result = provider.vision(system="sys", prompt="analyze", image_bytes=b"\x89PNG\r\n")

        assert result == '["gateway"]'
        _, kwargs = mock_client.chat.completions.create.call_args
        assert kwargs["model"] == "gpt-4o"
        content_blocks = kwargs["messages"][1]["content"]
        assert content_blocks[1]["type"] == "image_url"
        assert content_blocks[1]["image_url"]["url"].startswith("data:image/png;base64,")

    def test_embeddings_returns_vectors(self, mocker):
        mock_client_cls = mocker.patch("app.llm.providers.openai_provider.OpenAI")
        mock_client = mock_client_cls.return_value
        mock_client.embeddings.create.return_value = _fake_openai_embeddings_response([[0.1, 0.2], [0.3, 0.4]])

        provider = OpenAIProvider(api_key="sk-test")
        vectors = provider.embeddings(["a", "b"])

        assert vectors == [[0.1, 0.2], [0.3, 0.4]]

    def test_retries_transient_failures_then_succeeds(self, mocker):
        mock_client_cls = mocker.patch("app.llm.providers.openai_provider.OpenAI")
        mock_client = mock_client_cls.return_value
        mock_client.chat.completions.create.side_effect = [
            ConnectionError("transient"),
            _fake_openai_chat_response("recovered"),
        ]

        provider = OpenAIProvider(api_key="sk-test")
        result = provider.chat(system="sys", prompt="hi")

        assert result == "recovered"
        assert mock_client.chat.completions.create.call_count == 2


def _fake_anthropic_text_response(text: str):
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)])


def _anthropic_bad_request_error(message: str):
    """Build a real anthropic.BadRequestError the way the SDK would raise it,
    so the provider's error-message-based detection logic is exercised."""
    import httpx

    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx.Response(status_code=400, request=request, json={"error": {"message": message}})
    return anthropic.BadRequestError(message, response=response, body={"error": {"message": message}})


class TestAnthropicProvider:
    def test_requires_api_key(self):
        with pytest.raises(ValueError):
            AnthropicProvider(api_key="")

    def test_chat_returns_text(self, mocker):
        mock_client_cls = mocker.patch("app.llm.providers.anthropic_provider.anthropic.Anthropic")
        mock_client = mock_client_cls.return_value
        mock_client.messages.create.return_value = _fake_anthropic_text_response("claude says hi")

        provider = AnthropicProvider(api_key="ak-test")
        result = provider.chat(system="sys", prompt="hi")

        assert result == "claude says hi"
        assert provider.name == "anthropic"

    def test_vision_sends_base64_image_block(self, mocker):
        mock_client_cls = mocker.patch("app.llm.providers.anthropic_provider.anthropic.Anthropic")
        mock_client = mock_client_cls.return_value
        mock_client.messages.create.return_value = _fake_anthropic_text_response("saw the diagram")

        provider = AnthropicProvider(api_key="ak-test")
        result = provider.vision(system="sys", prompt="analyze", image_bytes=b"\x89PNG\r\n")

        assert result == "saw the diagram"
        _, kwargs = mock_client.messages.create.call_args
        blocks = kwargs["messages"][0]["content"]
        assert blocks[0]["type"] == "image"
        assert blocks[0]["source"]["media_type"] == "image/png"

    def test_embeddings_not_supported(self, mocker):
        mocker.patch("app.llm.providers.anthropic_provider.anthropic.Anthropic")
        provider = AnthropicProvider(api_key="ak-test")

        with pytest.raises(EmbeddingsNotSupportedError):
            provider.embeddings(["text"])

    def test_chat_retries_without_temperature_when_model_rejects_it(self, mocker):
        # Regression test: newer models (e.g. claude-sonnet-5) reject the
        # `temperature` param with a 400 "`temperature` is deprecated for this
        # model" error. The provider must transparently retry without it.
        mock_client_cls = mocker.patch("app.llm.providers.anthropic_provider.anthropic.Anthropic")
        mock_client = mock_client_cls.return_value
        mock_client.messages.create.side_effect = [
            _anthropic_bad_request_error("`temperature` is deprecated for this model"),
            _fake_anthropic_text_response("recovered without temperature"),
        ]

        provider = AnthropicProvider(api_key="ak-test", model="claude-sonnet-5")
        result = provider.chat(system="sys", prompt="hi", temperature=0.2)

        assert result == "recovered without temperature"
        assert mock_client.messages.create.call_count == 2
        _, first_kwargs = mock_client.messages.create.call_args_list[0]
        assert "temperature" in first_kwargs
        _, second_kwargs = mock_client.messages.create.call_args_list[1]
        assert "temperature" not in second_kwargs

    def test_vision_retries_without_temperature_when_model_rejects_it(self, mocker):
        mock_client_cls = mocker.patch("app.llm.providers.anthropic_provider.anthropic.Anthropic")
        mock_client = mock_client_cls.return_value
        mock_client.messages.create.side_effect = [
            _anthropic_bad_request_error("`temperature` is deprecated for this model"),
            _fake_anthropic_text_response("recovered"),
        ]

        provider = AnthropicProvider(api_key="ak-test", model="claude-sonnet-5")
        result = provider.vision(system="sys", prompt="analyze", image_bytes=b"\x89PNG\r\n")

        assert result == "recovered"
        assert mock_client.messages.create.call_count == 2

    def test_other_bad_request_errors_are_not_swallowed(self, mocker):
        mock_client_cls = mocker.patch("app.llm.providers.anthropic_provider.anthropic.Anthropic")
        mock_client = mock_client_cls.return_value
        mock_client.messages.create.side_effect = _anthropic_bad_request_error("invalid model name")

        provider = AnthropicProvider(api_key="ak-test")

        with pytest.raises(anthropic.BadRequestError):
            provider.chat(system="sys", prompt="hi")


class TestOllamaProvider:
    def test_no_api_key_required(self, mocker):
        mock_client_cls = mocker.patch("app.llm.providers.ollama_provider.OpenAI")
        provider = OllamaProvider()
        assert provider.name == "ollama"
        _, kwargs = mock_client_cls.call_args
        assert kwargs["base_url"] == "http://localhost:11434/v1"
        assert kwargs["api_key"] == "ollama"

    def test_custom_base_url_strips_trailing_slash(self, mocker):
        mock_client_cls = mocker.patch("app.llm.providers.ollama_provider.OpenAI")
        OllamaProvider(base_url="http://myhost:11434/")
        _, kwargs = mock_client_cls.call_args
        assert kwargs["base_url"] == "http://myhost:11434/v1"

    def test_chat_returns_text(self, mocker):
        mock_client_cls = mocker.patch("app.llm.providers.ollama_provider.OpenAI")
        mock_client = mock_client_cls.return_value
        mock_client.chat.completions.create.return_value = _fake_openai_chat_response("local llm reply")

        provider = OllamaProvider()
        result = provider.chat(system="sys", prompt="hi")

        assert result == "local llm reply"

    def test_embeddings_returns_vectors(self, mocker):
        mock_client_cls = mocker.patch("app.llm.providers.ollama_provider.OpenAI")
        mock_client = mock_client_cls.return_value
        mock_client.embeddings.create.return_value = _fake_openai_embeddings_response([[1.0, 2.0]])

        provider = OllamaProvider()
        assert provider.embeddings(["a"]) == [[1.0, 2.0]]


def _fake_hf_chat_completion(text: str):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])


class TestHuggingFaceProvider:
    def test_requires_api_key(self):
        with pytest.raises(ValueError):
            HuggingFaceProvider(api_key="")

    def test_chat_returns_text(self, mocker):
        mock_client_cls = mocker.patch("app.llm.providers.huggingface_provider.InferenceClient")
        mock_client = mock_client_cls.return_value
        mock_client.chat_completion.return_value = _fake_hf_chat_completion("hf reply")

        provider = HuggingFaceProvider(api_key="hf-test")
        result = provider.chat(system="sys", prompt="hi")

        assert result == "hf reply"
        assert provider.name == "huggingface"

    def test_vision_returns_text(self, mocker):
        mock_client_cls = mocker.patch("app.llm.providers.huggingface_provider.InferenceClient")
        mock_client = mock_client_cls.return_value
        mock_client.chat_completion.return_value = _fake_hf_chat_completion("saw image")

        provider = HuggingFaceProvider(api_key="hf-test")
        result = provider.vision(system="sys", prompt="analyze", image_bytes=b"\x89PNG\r\n")

        assert result == "saw image"

    def test_embeddings_pools_per_token_output(self, mocker):
        mock_client_cls = mocker.patch("app.llm.providers.huggingface_provider.InferenceClient")
        mock_client = mock_client_cls.return_value
        # shape (2 texts, 3 tokens, 2 dims)
        mock_client.feature_extraction.return_value = [
            [[1.0, 1.0], [3.0, 3.0], [5.0, 5.0]],
            [[2.0, 2.0], [2.0, 2.0], [2.0, 2.0]],
        ]

        provider = HuggingFaceProvider(api_key="hf-test")
        vectors = provider.embeddings(["a", "b"])

        assert vectors == [[3.0, 3.0], [2.0, 2.0]]

    def test_embeddings_passthrough_when_already_pooled(self, mocker):
        mock_client_cls = mocker.patch("app.llm.providers.huggingface_provider.InferenceClient")
        mock_client = mock_client_cls.return_value
        mock_client.feature_extraction.return_value = [[0.1, 0.2], [0.3, 0.4]]

        provider = HuggingFaceProvider(api_key="hf-test")
        vectors = provider.embeddings(["a", "b"])

        assert vectors == [[0.1, 0.2], [0.3, 0.4]]


class TestToSentenceEmbeddingsHelper:
    def test_single_text_per_token_shape(self):
        raw = [[1.0, 1.0], [3.0, 3.0]]  # (tokens=2, dim=2), single input
        result = _to_sentence_embeddings(raw, num_texts=1)
        assert result == [[2.0, 2.0]]


class TestFactory:
    def test_supported_providers_constant(self):
        assert set(SUPPORTED_PROVIDERS) == {"openai", "anthropic", "ollama", "huggingface"}

    def test_unknown_provider_raises(self):
        with pytest.raises(ValueError):
            get_provider("not-a-provider", api_key="x")

    @pytest.mark.parametrize("name", ["openai", "anthropic", "huggingface"])
    def test_missing_api_key_raises_for_keyed_providers(self, name):
        with pytest.raises(ValueError):
            get_provider(name, api_key=None)

    def test_ollama_does_not_require_api_key(self, mocker):
        mocker.patch("app.llm.providers.ollama_provider.OpenAI")
        provider = get_provider("ollama", api_key=None)
        assert isinstance(provider, LLMProvider)
        assert provider.name == "ollama"

    def test_get_provider_openai(self, mocker):
        mocker.patch("app.llm.providers.openai_provider.OpenAI")
        provider = get_provider("openai", api_key="sk-test")
        assert isinstance(provider, OpenAIProvider)

    def test_get_provider_case_insensitive(self, mocker):
        mocker.patch("app.llm.providers.openai_provider.OpenAI")
        provider = get_provider("OpenAI", api_key="sk-test")
        assert isinstance(provider, OpenAIProvider)
