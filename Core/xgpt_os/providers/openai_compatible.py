from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import urlsplit

import httpx

from xgpt_os.config import ProviderConfig
from xgpt_os.providers.base import ChatMessage, ProviderFailure


def _endpoint(base_url: str, suffix: str) -> str:
    base = base_url.rstrip("/")
    path = urlsplit(base).path.rstrip("/")
    if path.endswith("/v1"):
        return f"{base}/{suffix.lstrip('/')}"
    return f"{base}/v1/{suffix.lstrip('/')}"


def _content_from_chunk(payload: dict[str, Any]) -> str:
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    delta = choices[0].get("delta", {}) if isinstance(choices[0], dict) else {}
    content = delta.get("content") if isinstance(delta, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        )
    return ""


class OpenAICompatibleProvider:
    """Thin OpenAI Chat Completions adapter; credentials never leave the backend."""

    def __init__(
        self,
        config: ProviderConfig,
        timeout_seconds: float = 90.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.config = config
        self.id = config.id
        self.name = config.name
        self.model = config.model
        self.configured = config.configured
        self.timeout_seconds = timeout_seconds
        self.transport = transport

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "text/event-stream, application/json"}
        key = self.config.api_key
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    async def stream_chat(self, messages: list[ChatMessage]) -> AsyncIterator[str]:
        if not self.configured:
            raise ProviderFailure(self.id, "Provider is not fully configured", retryable=False)
        payload = {
            "model": self.model,
            "messages": [
                {"role": message.role, "content": message.content} for message in messages
            ],
            "stream": True,
        }
        timeout = httpx.Timeout(self.timeout_seconds, connect=min(15.0, self.timeout_seconds))
        try:
            async with httpx.AsyncClient(
                timeout=timeout, transport=self.transport, follow_redirects=False
            ) as client:
                async with client.stream(
                    "POST",
                    _endpoint(self.config.base_url, "chat/completions"),
                    headers=self._headers(),
                    json=payload,
                ) as response:
                    if response.status_code >= 400:
                        raise ProviderFailure(
                            self.id, f"Provider returned HTTP {response.status_code}"
                        )
                    content_type = response.headers.get("content-type", "").lower()
                    if "text/event-stream" not in content_type:
                        body = await response.aread()
                        try:
                            result = json.loads(body)
                        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                            raise ProviderFailure(
                                self.id, "Provider returned an invalid response"
                            ) from exc
                        choices = result.get("choices", [])
                        if choices and isinstance(choices[0], dict):
                            text = choices[0].get("message", {}).get("content", "")
                            if isinstance(text, str) and text:
                                yield text
                        return
                    async for line in response.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            return
                        try:
                            chunk = json.loads(data)
                        except json.JSONDecodeError:
                            continue
                        if isinstance(chunk, dict):
                            text = _content_from_chunk(chunk)
                            if text:
                                yield text
        except ProviderFailure:
            raise
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise ProviderFailure(self.id, "Provider is unreachable or timed out") from exc
        except httpx.HTTPError as exc:
            raise ProviderFailure(self.id, "Provider request failed") from exc

    async def probe(self) -> tuple[bool, str | None]:
        if not self.configured:
            return False, "Provider is not fully configured"
        timeout = httpx.Timeout(min(self.timeout_seconds, 15), connect=5)
        try:
            async with httpx.AsyncClient(
                timeout=timeout, transport=self.transport, follow_redirects=False
            ) as client:
                response = await client.get(
                    _endpoint(self.config.base_url, "models"), headers=self._headers()
                )
            if response.status_code >= 400:
                return False, f"Model catalog returned HTTP {response.status_code}"
            payload = response.json()
            models = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(models, list) or not models:
                return False, "Provider did not return a verifiable model catalog"
            names = {
                item.get("id")
                for item in models
                if isinstance(item, dict) and isinstance(item.get("id"), str)
            }
            if self.model not in names:
                return False, "Configured model was not present in the provider catalog"
            return True, None
        except (httpx.TimeoutException, httpx.NetworkError):
            return False, "Provider is unreachable or timed out"
        except (httpx.HTTPError, ValueError):
            return False, "Provider catalog could not be verified"
