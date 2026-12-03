from collections.abc import AsyncIterator
from typing import Protocol

from byok_provider_core.types import ChatChunk, ChatRequest, ChatResponse


class ProviderAdapter(Protocol):
    """Contract that every provider adapter will implement in later features."""

    async def chat(self, request: ChatRequest) -> ChatResponse: ...

    def chat_stream(self, request: ChatRequest) -> AsyncIterator[ChatChunk]: ...
