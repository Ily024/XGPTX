from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass(frozen=True, slots=True)
class ChatMessage:
    """One OpenAI-compatible chat message.

    ``tool_calls`` is used on assistant messages when a model requested tools;
    ``tool_call_id`` is used on the matching ``tool`` result message.  The
    gateway never lets a model execute arbitrary code: tool calls are validated
    against a typed registry first.
    """

    role: str
    content: str
    name: str | None = None
    tool_call_id: str | None = None
    tool_calls: tuple[dict[str, Any], ...] | None = None

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"role": self.role, "content": self.content}
        if self.name:
            payload["name"] = self.name
        if self.tool_call_id:
            payload["tool_call_id"] = self.tool_call_id
        if self.tool_calls:
            payload["tool_calls"] = list(self.tool_calls)
        return payload


@dataclass(frozen=True, slots=True)
class CompletionResult:
    text: str
    tool_calls: tuple[dict[str, Any], ...] = ()
    finish_reason: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    model: str = ""
    reasoning: str = ""
    reasoning_tokens: int = 0
    response_id: str | None = None
    # Actual provider HTTP status when the adapter observed one.  Used by the
    # live /model probe to distinguish a real HTTP 200 from a local guess.
    status_code: int | None = None


@dataclass(frozen=True, slots=True)
class StreamEvent:
    type: Literal["delta", "reasoning", "tool_call", "done"]
    text: str = ""
    tool_calls: tuple[dict[str, Any], ...] = ()
    usage: dict[str, Any] = field(default_factory=dict)
    finish_reason: str | None = None
    model: str = ""
    reasoning: str = ""
    reasoning_tokens: int = 0
    response_id: str | None = None


class ProviderFailure(Exception):
    """Safe, normalized provider error.

    Messages never contain response bodies, headers, API keys, or raw provider
    payloads.  ``kind`` is stable so the gateway can decide whether to retry,
    cool down, refresh a catalog, or stop immediately.
    """

    def __init__(
        self,
        provider_id: str,
        message: str,
        *,
        retryable: bool = True,
        status_code: int | None = None,
        retry_after: float | None = None,
        kind: str = "provider_error",
        auth_error: bool = False,
        catalog_stale: bool = False,
        empty_content: bool = False,
    ):
        super().__init__(message)
        self.provider_id = provider_id
        self.message = message
        self.retryable = retryable
        self.status_code = status_code
        self.retry_after = retry_after
        self.kind = kind
        self.auth_error = auth_error
        self.catalog_stale = catalog_stale
        self.empty_content = empty_content

    def __str__(self) -> str:
        return self.message
