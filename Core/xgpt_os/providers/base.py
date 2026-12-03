from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class ChatMessage:
    role: str
    content: str


class ProviderFailure(Exception):
    def __init__(self, provider_id: str, message: str, *, retryable: bool = True):
        super().__init__(message)
        self.provider_id = provider_id
        self.retryable = retryable


class ChatProvider(Protocol):
    id: str
    name: str
    model: str
    configured: bool

    async def stream_chat(self, messages: list[ChatMessage]) -> AsyncIterator[str]: ...

    async def probe(self) -> tuple[bool, str | None]: ...
