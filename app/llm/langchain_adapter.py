"""Thin LangChain adapter delegating to LLMProvider.chat()."""
from __future__ import annotations

from typing import Any, Iterator, List, Optional

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field

from .base import LLMProvider


def _to_provider_messages(messages: List[BaseMessage]) -> tuple[str, str]:
    system_parts: list[str] = []
    user_parts: list[str] = []
    for msg in messages:
        if isinstance(msg, SystemMessage):
            system_parts.append(str(msg.content))
        elif isinstance(msg, HumanMessage):
            user_parts.append(str(msg.content))
        elif isinstance(msg, AIMessage):
            user_parts.append(str(msg.content))
    return "\n".join(system_parts), "\n".join(user_parts)


class ProviderChatModel(BaseChatModel):
    """LangChain chat model that delegates to ArchGuard LLMProvider."""

    provider: LLMProvider = Field(exclude=True)
    temperature: float = 0.2
    max_tokens: int = 4096

    @property
    def _llm_type(self) -> str:
        return f"archguard-{self.provider.name}"

    def _generate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Optional[CallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> ChatResult:
        system, prompt = _to_provider_messages(messages)
        temperature = float(kwargs.get("temperature", self.temperature))
        max_tokens = int(kwargs.get("max_tokens", self.max_tokens))
        text = self.provider.chat(system=system, prompt=prompt, temperature=temperature, max_tokens=max_tokens)
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text))])

    def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
        raise NotImplementedError("ProviderChatModel does not support tool binding.")


def provider_as_chat_model(provider: LLMProvider, **kwargs: Any) -> ProviderChatModel:
    return ProviderChatModel(provider=provider, **kwargs)


__all__ = ["ProviderChatModel", "provider_as_chat_model"]
