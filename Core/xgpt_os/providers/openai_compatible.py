from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

from xgpt_os.config import ProviderConfig
from xgpt_os.providers.base import (
    ChatMessage,
    CompletionResult,
    ProviderFailure,
    StreamEvent,
)


def _endpoint(base_url: str, suffix: str) -> str:
    base = base_url.rstrip("/")
    path = urlsplit(base).path.rstrip("/")
    if path.endswith("/v1"):
        return f"{base}/{suffix.lstrip('/')}"
    return f"{base}/v1/{suffix.lstrip('/')}"


def _text_from_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        )
    return ""


def _content_from_chunk(payload: dict[str, Any]) -> str:
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    choice = choices[0] if isinstance(choices[0], dict) else {}
    delta = choice.get("delta", {}) if isinstance(choice.get("delta"), dict) else {}
    return _text_from_content(delta.get("content"))


def _reasoning_from_chunk(payload: dict[str, Any]) -> str:
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    choice = choices[0] if isinstance(choices[0], dict) else {}
    delta = choice.get("delta", {}) if isinstance(choice.get("delta"), dict) else {}
    reasoning = delta.get("reasoning")
    if isinstance(reasoning, str):
        return reasoning
    if isinstance(reasoning, list):
        return "".join(
            part.get("text", "")
            for part in reasoning
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        )
    return ""


def _tool_calls_from_message(message: dict[str, Any]) -> tuple[dict[str, Any], ...]:
    raw = message.get("tool_calls")
    if not isinstance(raw, list):
        return ()
    result: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        function = item.get("function") if isinstance(item.get("function"), dict) else {}
        call_id = item.get("id")
        name = function.get("name")
        arguments = function.get("arguments")
        if not isinstance(call_id, str) or not call_id:
            continue
        if not isinstance(name, str) or not name:
            continue
        if not isinstance(arguments, str):
            arguments = json.dumps(arguments, ensure_ascii=False) if arguments is not None else "{}"
        result.append(
            {
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": arguments},
            }
        )
    return tuple(result)


def _merge_tool_call(
    accumulator: dict[int, dict[str, Any]], raw: dict[str, Any]
) -> None:
    try:
        index = int(raw.get("index", 0))
    except (TypeError, ValueError):
        index = 0
    current = accumulator.setdefault(
        index,
        {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
    )
    if isinstance(raw.get("id"), str) and raw["id"]:
        current["id"] = raw["id"]
    function = raw.get("function") if isinstance(raw.get("function"), dict) else {}
    if isinstance(function.get("name"), str):
        current["function"]["name"] += function["name"]
    if isinstance(function.get("arguments"), str):
        current["function"]["arguments"] += function["arguments"]


def _finalize_tool_calls(accumulator: dict[int, dict[str, Any]]) -> tuple[dict[str, Any], ...]:
    result: list[dict[str, Any]] = []
    for index in sorted(accumulator):
        item = accumulator[index]
        if not item.get("id"):
            item["id"] = f"call_{index}"
        if not item["function"].get("name"):
            continue
        if not item["function"].get("arguments"):
            item["function"]["arguments"] = "{}"
        result.append(item)
    return tuple(result)


def _parse_retry_after(headers: httpx.Headers) -> float | None:
    raw = headers.get("retry-after")
    if not raw:
        return None
    raw = raw.strip()
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(raw)
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        return max(0.0, (when - datetime.now(UTC)).total_seconds())
    except (TypeError, ValueError):
        return None


def _safe_error_code(body: bytes) -> str | None:
    """Extract only a short provider error code, never the raw payload."""

    if not body or len(body) > 32_768:
        return None
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    error = payload.get("error")
    if isinstance(error, dict):
        for key in ("code", "type"):
            value = error.get(key)
            if isinstance(value, (str, int)) and str(value).strip():
                return str(value).strip()[:80]
    return None


def _failure_for_status(
    provider_id: str, status_code: int, headers: httpx.Headers, body: bytes
) -> ProviderFailure:
    retry_after = _parse_retry_after(headers)
    code = _safe_error_code(body)
    suffix = f" ({code})" if code else ""
    if status_code in {401, 403}:
        return ProviderFailure(
            provider_id,
            f"Provider returned HTTP {status_code} (authentication failed)",
            retryable=False,
            status_code=status_code,
            kind="auth",
            auth_error=True,
        )
    if status_code == 404:
        return ProviderFailure(
            provider_id,
            "Provider returned HTTP 404 (model or endpoint not found)",
            retryable=False,
            status_code=status_code,
            kind="not_found",
            catalog_stale=True,
        )
    if status_code == 429:
        return ProviderFailure(
            provider_id,
            "Provider returned HTTP 429 (rate limited)",
            retryable=True,
            status_code=status_code,
            retry_after=retry_after,
            kind="rate_limited",
        )
    if status_code in {408, 409, 425} or status_code >= 500:
        return ProviderFailure(
            provider_id,
            f"Provider returned HTTP {status_code}{suffix}",
            retryable=True,
            status_code=status_code,
            retry_after=retry_after,
            kind="transient",
        )
    return ProviderFailure(
        provider_id,
        f"Provider returned HTTP {status_code}{suffix}",
        retryable=False,
        status_code=status_code,
        kind="bad_request",
    )


class OpenAICompatibleProvider:
    """OpenAI Chat Completions adapter with safe SSE/tool/reasoning handling."""

    def __init__(
        self,
        config: ProviderConfig,
        timeout_seconds: float = 90.0,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        model: str | None = None,
    ):
        self.config = config
        self.id = config.id
        self.name = config.name
        self.model = model or config.model
        self.configured = config.configured
        self.timeout_seconds = timeout_seconds
        self.transport = transport

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "text/event-stream, application/json",
            "Content-Type": "application/json",
            "User-Agent": "XGPT-OS/0.4 (+local-first)",
        }
        key = self.config.api_key
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def _client(self) -> httpx.AsyncClient:
        timeout = httpx.Timeout(
            self.timeout_seconds,
            connect=min(15.0, self.timeout_seconds),
            read=self.timeout_seconds,
            write=min(30.0, self.timeout_seconds),
            pool=min(15.0, self.timeout_seconds),
        )
        return httpx.AsyncClient(
            timeout=timeout,
            transport=self.transport,
            follow_redirects=False,
            headers=self._headers(),
        )

    def _payload(
        self,
        messages: list[ChatMessage],
        *,
        stream: bool,
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        reasoning_effort: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [message.to_payload() for message in messages],
            "stream": stream,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        if response_format:
            payload["response_format"] = response_format
        if max_tokens is not None:
            payload["max_tokens"] = max(1, int(max_tokens))
        if temperature is not None:
            payload["temperature"] = max(0.0, min(float(temperature), 2.0))
        if reasoning_effort:
            payload["reasoning"] = {"effort": reasoning_effort}
        return payload

    async def fetch_catalog(self) -> list[dict[str, Any]]:
        if not self.configured:
            raise ProviderFailure(
                self.id, "Provider is not fully configured", retryable=False
            )
        try:
            async with self._client() as client:
                response = await client.get(_endpoint(self.config.base_url, "models"))
                body = await response.aread()
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise ProviderFailure(
                self.id,
                "Provider catalog is unreachable or timed out",
                retryable=True,
                kind="network",
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderFailure(
                self.id, "Provider catalog request failed", retryable=True, kind="network"
            ) from exc
        if response.status_code >= 400:
            raise _failure_for_status(self.id, response.status_code, response.headers, body)
        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ProviderFailure(
                self.id,
                "Provider catalog was not valid JSON",
                retryable=True,
                kind="invalid_json",
            ) from exc
        models = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(models, list) or not models:
            raise ProviderFailure(
                self.id,
                "Provider did not return a verifiable model catalog",
                retryable=False,
                kind="invalid_catalog",
            )
        return [
            item
            for item in models
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        ]

    async def probe(self, model: str | None = None) -> tuple[bool, str | None]:
        target = model or self.model
        if not self.configured:
            return False, "Provider is not fully configured"
        try:
            catalog = await self.fetch_catalog()
        except ProviderFailure as exc:
            return False, exc.message
        names = {item.get("id") for item in catalog}
        if target not in names:
            return False, "Configured model was not present in the provider catalog"
        return True, None

    async def verify_inference(self, model: str | None = None) -> tuple[bool, str | None]:
        """Verify a real chat completion, not just the catalog entry."""

        target = model or self.model
        try:
            result = await self.complete(
                [ChatMessage("user", "Reply with exactly: XGPT-READY")],
                max_tokens=256,
                temperature=0,
                model=target,
            )
        except ProviderFailure as exc:
            return False, exc.message
        if not result.text.strip():
            return False, "Model returned an empty response during inference verification"
        return True, None

    async def complete(
        self,
        messages: list[ChatMessage],
        *,
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        reasoning_effort: str | None = None,
        model: str | None = None,
    ) -> CompletionResult:
        if not self.configured:
            raise ProviderFailure(
                self.id, "Provider is not fully configured", retryable=False
            )
        payload = self._payload(
            messages,
            stream=False,
            tools=tools,
            response_format=response_format,
            max_tokens=max_tokens,
            temperature=temperature,
            reasoning_effort=reasoning_effort,
        )
        if model:
            payload["model"] = model
        try:
            async with self._client() as client:
                response = await client.post(
                    _endpoint(self.config.base_url, "chat/completions"), json=payload
                )
                body = await response.aread()
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise ProviderFailure(
                self.id,
                "Provider is unreachable or timed out",
                retryable=True,
                kind="timeout",
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderFailure(
                self.id, "Provider request failed", retryable=True, kind="network"
            ) from exc
        if response.status_code >= 400:
            raise _failure_for_status(self.id, response.status_code, response.headers, body)
        try:
            data = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ProviderFailure(
                self.id,
                "Provider returned invalid JSON",
                retryable=True,
                kind="invalid_json",
            ) from exc
        return replace(self._parse_completion(data), status_code=response.status_code)

    def _parse_completion(self, data: Any) -> CompletionResult:
        if not isinstance(data, dict):
            raise ProviderFailure(
                self.id,
                "Provider returned an invalid response shape",
                retryable=True,
                kind="invalid_response",
            )
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise ProviderFailure(
                self.id,
                "Provider returned no completion choices",
                retryable=True,
                kind="invalid_response",
            )
        choice = choices[0]
        message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
        text = _text_from_content(message.get("content"))
        tool_calls = _tool_calls_from_message(message)
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        reasoning = message.get("reasoning")
        if not isinstance(reasoning, str):
            reasoning = ""
        reasoning_tokens = 0
        details = usage.get("completion_tokens_details")
        if isinstance(details, dict):
            try:
                reasoning_tokens = int(details.get("reasoning_tokens") or 0)
            except (TypeError, ValueError):
                reasoning_tokens = 0
        finish_reason = choice.get("finish_reason")
        if not text.strip() and not tool_calls:
            if reasoning and finish_reason == "length":
                raise ProviderFailure(
                    self.id,
                    "Provider exhausted its output budget on reasoning without returning content",
                    retryable=True,
                    kind="reasoning_exhausted",
                    empty_content=True,
                )
            raise ProviderFailure(
                self.id,
                "Provider returned an empty response",
                retryable=True,
                kind="empty_content",
                empty_content=True,
            )
        return CompletionResult(
            text=text,
            tool_calls=tool_calls,
            finish_reason=finish_reason if isinstance(finish_reason, str) else None,
            usage=usage,
            model=str(data.get("model") or self.model),
            reasoning=reasoning,
            reasoning_tokens=reasoning_tokens,
            response_id=str(data.get("id")) if data.get("id") else None,
        )

    async def stream_chat(
        self, messages: list[ChatMessage], **kwargs: Any
    ) -> AsyncIterator[str]:
        async for event in self.stream_events(messages, **kwargs):
            if event.type == "delta" and event.text:
                yield event.text

    async def stream_events(
        self,
        messages: list[ChatMessage],
        *,
        tools: list[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        reasoning_effort: str | None = None,
        model: str | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> AsyncIterator[StreamEvent]:
        if not self.configured:
            raise ProviderFailure(
                self.id, "Provider is not fully configured", retryable=False
            )
        payload = self._payload(
            messages,
            stream=True,
            tools=tools,
            response_format=response_format,
            max_tokens=max_tokens,
            temperature=temperature,
            reasoning_effort=reasoning_effort,
        )
        if model:
            payload["model"] = model
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        tool_accumulator: dict[int, dict[str, Any]] = {}
        usage: dict[str, Any] = {}
        finish_reason: str | None = None
        response_id: str | None = None
        resolved_model = self.model
        saw_sse = False
        try:
            async with self._client() as client:
                async with client.stream(
                    "POST",
                    _endpoint(self.config.base_url, "chat/completions"),
                    json=payload,
                ) as response:
                    if response.status_code >= 400:
                        body = await response.aread()
                        raise _failure_for_status(
                            self.id, response.status_code, response.headers, body
                        )
                    content_type = response.headers.get("content-type", "").lower()
                    if "text/event-stream" not in content_type:
                        body = await response.aread()
                        try:
                            data = json.loads(body)
                        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                            raise ProviderFailure(
                                self.id,
                                "Provider returned an invalid response",
                                retryable=True,
                                kind="invalid_response",
                            ) from exc
                        result = self._parse_completion(data)
                        if result.text:
                            yield StreamEvent("delta", text=result.text)
                        yield StreamEvent(
                            "done",
                            text=result.text,
                            tool_calls=result.tool_calls,
                            usage=result.usage,
                            finish_reason=result.finish_reason,
                            model=result.model,
                            reasoning=result.reasoning,
                            reasoning_tokens=result.reasoning_tokens,
                            response_id=result.response_id,
                        )
                        return
                    saw_sse = True
                    async for line in response.aiter_lines():
                        if cancel_event is not None and cancel_event.is_set():
                            raise asyncio.CancelledError
                        if not line or line.startswith(":"):
                            continue
                        if not line.startswith("data:"):
                            continue
                        data_text = line[5:].strip()
                        if data_text == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data_text)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(chunk, dict):
                            continue
                        if not response_id and isinstance(chunk.get("id"), str):
                            response_id = chunk["id"]
                        if isinstance(chunk.get("model"), str):
                            resolved_model = chunk["model"]
                        if isinstance(chunk.get("usage"), dict):
                            usage = chunk["usage"]
                        choices = chunk.get("choices")
                        if not isinstance(choices, list) or not choices:
                            continue
                        choice = choices[0] if isinstance(choices[0], dict) else {}
                        if isinstance(choice.get("finish_reason"), str):
                            finish_reason = choice["finish_reason"]
                        delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
                        text = _text_from_content(delta.get("content"))
                        if text:
                            content_parts.append(text)
                            yield StreamEvent("delta", text=text, model=resolved_model)
                        reasoning = _reasoning_from_chunk(chunk)
                        if reasoning:
                            reasoning_parts.append(reasoning)
                        raw_calls = delta.get("tool_calls")
                        if isinstance(raw_calls, list):
                            for raw in raw_calls:
                                if isinstance(raw, dict):
                                    _merge_tool_call(tool_accumulator, raw)
        except ProviderFailure:
            raise
        except asyncio.CancelledError:
            raise
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise ProviderFailure(
                self.id,
                "Provider is unreachable or timed out",
                retryable=True,
                kind="timeout",
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderFailure(
                self.id, "Provider request failed", retryable=True, kind="network"
            ) from exc

        tool_calls = _finalize_tool_calls(tool_accumulator)
        text = "".join(content_parts)
        reasoning = "".join(reasoning_parts)
        if not text.strip() and not tool_calls:
            if reasoning and finish_reason == "length":
                raise ProviderFailure(
                    self.id,
                    "Provider exhausted its output budget on reasoning without returning content",
                    retryable=True,
                    kind="reasoning_exhausted",
                    empty_content=True,
                )
            raise ProviderFailure(
                self.id,
                "Provider returned an empty response",
                retryable=True,
                kind="empty_content",
                empty_content=True,
            )
        reasoning_tokens = 0
        details = usage.get("completion_tokens_details") if isinstance(usage, dict) else None
        if isinstance(details, dict):
            try:
                reasoning_tokens = int(details.get("reasoning_tokens") or 0)
            except (TypeError, ValueError):
                reasoning_tokens = 0
        yield StreamEvent(
            "done",
            text=text,
            tool_calls=tool_calls,
            usage=usage,
            finish_reason=finish_reason,
            model=resolved_model,
            reasoning=reasoning,
            reasoning_tokens=reasoning_tokens,
            response_id=response_id,
        )
        _ = saw_sse
