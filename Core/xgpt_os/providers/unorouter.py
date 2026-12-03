"""Unorouter catalog adapter with explicit, metadata-only free-model discovery.

The Chat Completions endpoint is OpenAI-compatible, but Unorouter's
``/v1/models`` payload does not carry reliable price fields.  The public
pricing catalog does: it exposes ``is_free``, ``online``, ``chat`` and
``supported_endpoint_types``.  This adapter joins that authoritative price
evidence with the capability tags, and never infers "free" from a model name.
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from xgpt_os.providers.base import ProviderFailure
from xgpt_os.providers.openai_compatible import OpenAICompatibleProvider

UNOROUTER_PROVIDER_ID = "unorouter-auto"
UNOROUTER_PRICING_URL = "https://api.unorouter.com/api/pricing/catalog"
_CONTEXT_TAG = re.compile(r"^(\d+(?:\.\d+)?)\s*([km])$", re.IGNORECASE)


class UnorouterProvider(OpenAICompatibleProvider):
    """OpenAI-compatible completions with Unorouter's authoritative price catalog."""

    def _catalog_client(self) -> httpx.AsyncClient:
        """The public pricing catalog must never receive the user's API key."""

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
            headers={
                "Accept": "application/json",
                "User-Agent": "XGPT-OS/0.4 (+local-first)",
            },
        )

    async def fetch_catalog(self) -> list[dict[str, Any]]:
        if not self.configured:
            raise ProviderFailure(
                self.id, "Provider is not fully configured", retryable=False
            )
        try:
            async with self._catalog_client() as client:
                response = await client.get(UNOROUTER_PRICING_URL)
                body = await response.aread()
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            raise ProviderFailure(
                self.id,
                "Unorouter pricing catalog is unreachable or timed out",
                retryable=True,
                kind="network",
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderFailure(
                self.id,
                "Unorouter pricing catalog request failed",
                retryable=True,
                kind="network",
            ) from exc

        if response.status_code >= 400:
            status = response.status_code
            raise ProviderFailure(
                self.id,
                f"Unorouter pricing catalog returned HTTP {status}",
                retryable=status == 429 or status >= 500,
                status_code=status,
                retry_after=self._retry_after(response),
                auth_error=status in {401, 403},
                kind="catalog",
            )

        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ProviderFailure(
                self.id,
                "Unorouter pricing catalog was not valid JSON",
                retryable=True,
                kind="invalid_json",
            ) from exc

        rows = payload.get("models") if isinstance(payload, dict) else None
        if not isinstance(rows, list) or not rows:
            raise ProviderFailure(
                self.id,
                "Unorouter did not return a verifiable pricing catalog",
                retryable=True,
                kind="invalid_catalog",
            )

        catalog: list[dict[str, Any]] = []
        for item in rows:
            if not isinstance(item, dict):
                continue
            model_id = item.get("model_name")
            if not isinstance(model_id, str) or not model_id.strip():
                continue
            model_id = model_id.strip()[:200]
            tags = item.get("tags") if isinstance(item.get("tags"), list) else []
            tag_text = {str(tag).casefold() for tag in tags}
            endpoint_types = item.get("supported_endpoint_types")
            endpoints = (
                {str(value) for value in endpoint_types}
                if isinstance(endpoint_types, (list, tuple))
                else set()
            )
            chat_ready = item.get("chat") is True and "openai" in endpoints
            free = (
                item.get("is_free") is True
                and item.get("online") is True
                and chat_ready
            )
            parameters: list[str] = []
            if "tools" in tag_text:
                parameters.append("tools")
            if "reasoning" in tag_text:
                parameters.append("reasoning")
            if any("json" in tag or "structured" in tag for tag in tag_text):
                parameters.append("response_format")
            context_length = 0
            for tag in tag_text:
                match = _CONTEXT_TAG.match(tag)
                if not match:
                    continue
                number = float(match.group(1))
                multiplier = 1_000_000 if match.group(2).casefold() == "m" else 1_000
                context_length = max(context_length, int(number * multiplier))
            input_price = item.get("input_price")
            output_price = item.get("output_price")
            pricing: dict[str, Any] = {}
            if isinstance(input_price, (int, float, str)):
                pricing["prompt"] = input_price
            if isinstance(output_price, (int, float, str)):
                pricing["completion"] = output_price
            own_purpose = item.get("own_purpose")
            may_train = (
                bool(own_purpose.get("trains_or_retains"))
                if isinstance(own_purpose, dict)
                else False
            )
            vendor = str(item.get("vendor") or "Unorouter")
            catalog.append(
                {
                    "id": model_id,
                    "name": f"{vendor}: {model_id}",
                    "description": "Unorouter pricing catalog",
                    "isFree": free,
                    "pricing": pricing,
                    "context_length": context_length,
                    "supported_parameters": parameters,
                    "architecture": {
                        "input_modalities": (
                            ["text", "image"] if "vision" in tag_text else ["text"]
                        ),
                        "output_modalities": ["text"],
                    },
                    "mayTrainOnYourPrompts": may_train,
                }
            )
        return catalog

    @staticmethod
    def _retry_after(response: httpx.Response) -> float | None:
        raw = response.headers.get("Retry-After")
        try:
            return max(0.0, float(raw)) if raw is not None else None
        except (TypeError, ValueError):
            return None
