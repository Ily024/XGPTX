from __future__ import annotations

import time
from typing import Any

import httpx
import pytest
from conftest import TEST_ORIGIN
from fastapi.testclient import TestClient

from xgpt_os.config import ProviderConfig
from xgpt_os.core.model_command import (
    format_model_report,
    parse_model_command,
)
from xgpt_os.providers.router import ModelRouter


def _config(provider_id: str, cost_class: str = "free") -> ProviderConfig:
    return ProviderConfig(
        id=provider_id,
        name=provider_id,
        base_url="https://provider.example/v1",
        model="test-model",
        tasks=("chat",),
        cost_class=cost_class,  # type: ignore[arg-type]
    )


def _completion(text: str) -> dict[str, Any]:
    return {
        "id": "chatcmpl-test",
        "model": "test-model",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": "stop",
            }
        ],
        "usage": {"total_tokens": 8},
    }


def _transport(mode: str) -> httpx.MockTransport:
    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "test-model"}]})
        if mode == "silent":
            return httpx.Response(200, json=_completion("   "))
        if mode == "forbidden":
            return httpx.Response(403)
        return httpx.Response(200, json=_completion("XGPT-READY"))

    return httpx.MockTransport(handler)


def _pair(client: TestClient) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/pair",
        headers={"Origin": TEST_ORIGIN},
        json={"pairing_code": "test-pairing-code-92"},
    )
    assert response.status_code == 200
    csrf = client.cookies.get("xgpt_csrf")
    assert csrf
    return {"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf}


# --------------------------------------------------------------- command parse


def test_parse_model_command_only_matches_slash_model() -> None:
    assert parse_model_command("/model") is not None
    assert parse_model_command("  /model deep  ") is not None
    assert parse_model_command(" /مدل ") is not None
    assert parse_model_command("/model deep").deep is True
    assert parse_model_command("/model").deep is False
    assert parse_model_command("模特 /model") is None
    assert parse_model_command("مدلهای برتر را نشان بده") is None
    assert parse_model_command("") is None


def test_report_formats_ranking_and_hides_rejected_models() -> None:
    report = {
        "checked_at": "2026-11-26T00:00:00+00:00",
        "checked": 2,
        "responsive_count": 2,
        "excluded": {"paid_or_unknown_price": 3, "non_responsive": 4},
        "models": [
            {
                "rank": 1,
                "name": "Fast Free",
                "route_key": "kilo::fast",
                "ping_http_status": 200,
                "http_status": 200,
                "latency_ms": 900,
                "speed": "fast",
                "score": 900.5,
                "context_length": 200_000,
                "max_output_tokens": 8192,
                "supports_tools": True,
                "supports_json": True,
                "supports_reasoning": False,
                "input_modalities": ["text"],
                "verified": {"inference": True, "persian": True},
            },
            {
                "rank": 2,
                "name": "Slow Free",
                "route_key": "kilo::slow",
                "ping_http_status": 200,
                "http_status": 200,
                "latency_ms": 7000,
                "speed": "slow",
                "score": 800.1,
                "context_length": 32_000,
                "max_output_tokens": 2048,
                "supports_tools": False,
                "supports_json": False,
                "supports_reasoning": False,
                "input_modalities": ["text"],
                "verified": {"inference": True},
            },
        ],
        "rejected": [{"route_key": "kilo::silent", "reason": "empty response"}],
    }
    text = format_model_report(report)
    assert text.index("Fast Free") < text.index("Slow Free")
    assert "HTTP ۲۰۰" in text
    assert "پاسخگو: ۲" in text
    assert "۳ پولی" in text and "۴ بدون پاسخ" in text
    assert "kilo::silent" not in text
    assert "هزینه: آزاد" in text


# --------------------------------------------------------------- live probe


@pytest.mark.asyncio
async def test_live_models_excludes_paid_and_silent_models() -> None:
    from xgpt_os.config import Settings

    settings = Settings(
        provider_configs=(
            _config("fast"),
            _config("silent"),
            _config("paid", "paid"),
        )
    )
    router = ModelRouter(settings)
    for provider_id, mode in (
        ("fast", "ok"),
        ("silent", "silent"),
        ("paid", "forbidden"),
    ):
        router.providers[provider_id].transport = _transport(mode)

    report = await router.live_models()
    assert report["checked"] == 2
    assert report["responsive_count"] == 1
    assert report["excluded"]["paid_or_unknown_price"] == 1
    assert report["excluded"]["non_responsive"] == 1
    assert [item["provider_id"] for item in report["models"]] == ["fast"]
    assert [item["provider_id"] for item in report["rejected"]] == ["silent"]
    top = report["models"][0]
    assert top["ping_http_status"] == 200
    assert top["http_status"] == 200
    assert top["ping_ok"] is True and top["responsive"] is True
    assert top["rank"] == 1 and top["score"] > 0
    assert top["latency_ms"] is not None and top["latency_ms"] >= 0
    assert router._health["fast::test-model"]["state"] == "AVAILABLE"
    assert router._health["silent::test-model"]["state"] == "DEGRADED"


@pytest.mark.asyncio
async def test_live_report_cache_avoids_repeated_free_probes() -> None:
    from xgpt_os.config import Settings

    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "test-model"}]})
        return httpx.Response(200, json=_completion("XGPT-READY"))

    settings = Settings(provider_configs=(_config("fast"),))
    router = ModelRouter(settings)
    router.providers["fast"].transport = httpx.MockTransport(handler)

    first = await router.live_models(cache_seconds=60)
    calls_after_first = len(calls)
    second = await router.live_models(cache_seconds=60)

    assert first["cached"] is False
    assert second["cached"] is True
    assert second["checked_at"] == first["checked_at"]
    assert second["cache_age_seconds"] >= 0
    assert len(calls) == calls_after_first

    forced = await router.live_models(cache_seconds=60, force=True)
    assert forced["cached"] is False
    assert len(calls) > calls_after_first

    calls_before_invalidation = len(calls)
    router.invalidate_live_cache()
    after_invalidation = await router.live_models(cache_seconds=60)
    assert after_invalidation["cached"] is False
    assert len(calls) > calls_before_invalidation


@pytest.mark.asyncio
async def test_live_report_lists_auth_blocked_routes_and_professional_catalog() -> None:
    """AUTH_FAILED routes stay visible; paid models get a real catalog ping."""

    from xgpt_os.config import Settings

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "test-model"},
                        {
                            "id": "pro-model",
                            "name": "Pro Model",
                            "pricing": {"prompt": "0.001", "completion": "0.002"},
                        },
                    ]
                },
            )
        return httpx.Response(200, json=_completion("XGPT-READY"))

    settings = Settings(provider_configs=(_config("fast"),))
    router = ModelRouter(settings)
    router.providers["fast"].transport = httpx.MockTransport(handler)
    # Route already rejected upstream by a previous gateway run.
    router._health["fast::test-model"] = {
        "state": "AUTH_FAILED",
        "failure_reason": "Upstream rejected the credential",
    }

    report = await router.live_models()

    blocked = report["auth_blocked"]
    assert [item["route_key"] for item in blocked] == ["fast::test-model"]
    assert blocked[0]["failure_kind"] == "auth"
    assert blocked[0]["responsive"] is False
    assert blocked[0]["ping_kind"] == "skipped"
    assert report["excluded"]["auth_blocked"] == 1

    professional = report["professional"]
    assert [item["model_id"] for item in professional] == ["pro-model"]
    assert professional[0]["ping_kind"] == "catalog"
    assert professional[0]["ping_ok"] is True
    assert professional[0]["ping_http_status"] == 200
    assert professional[0]["ping_latency_ms"] is not None
    assert professional[0]["ping_latency_ms"] >= 0
    assert report["excluded"]["professional_catalog_only"] == 1

    providers = report["providers"]
    assert [row["provider_id"] for row in providers] == ["fast"]
    assert providers[0]["ok"] is True
    assert providers[0]["http_status"] == 200
    assert providers[0]["latency_ms"] is not None and providers[0]["latency_ms"] >= 0
    # The AUTH_FAILED route was never re-probed: no billable/extra request.
    assert report["checked"] == 0


@pytest.mark.asyncio
async def test_live_report_reports_provider_level_auth_failure_with_latency() -> None:
    """A provider-level HTTP 403 is reported with its real status and latency."""

    from xgpt_os.config import Settings

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(403)
        return httpx.Response(200, json=_completion("XGPT-READY"))

    settings = Settings(provider_configs=(_config("fast"),))
    router = ModelRouter(settings)
    router.providers["fast"].transport = httpx.MockTransport(handler)

    report = await router.live_models()

    providers = report["providers"]
    assert providers[0]["ok"] is False
    assert providers[0]["auth_error"] is True
    assert providers[0]["http_status"] == 403
    assert providers[0]["latency_ms"] is not None and providers[0]["latency_ms"] >= 0
    assert providers[0]["reason"]
    assert report["models"] == []
    # The model itself failed at the catalog stage with a labelled kind.
    rejected = report["rejected"]
    assert rejected and rejected[0]["failure_kind"] == "auth"
    assert rejected[0]["ping_http_status"] == 403


@pytest.mark.asyncio
async def test_live_report_labels_rate_limited_models_with_retry_after() -> None:
    """HTTP 429 surfaces failure_kind=rate_limited and the advertised delay."""

    from xgpt_os.config import Settings

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "test-model"}]})
        return httpx.Response(429, headers={"Retry-After": "7"})

    settings = Settings(provider_configs=(_config("fast"),))
    router = ModelRouter(settings)
    router.providers["fast"].transport = httpx.MockTransport(handler)

    report = await router.live_models()

    rejected = report["rejected"]
    assert rejected, report
    assert rejected[0]["failure_kind"] == "rate_limited"
    assert rejected[0]["retry_after_seconds"] == 7
    assert rejected[0]["http_status"] == 429
    assert report["providers"][0]["ok"] is True


@pytest.mark.asyncio
async def test_live_report_keeps_cooldown_routes_visible_without_new_probe() -> None:
    """A 429 cooldown is reported with a real countdown, not hidden or re-probed."""

    from xgpt_os.config import Settings

    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "test-model"}]})
        return httpx.Response(200, json=_completion("XGPT-READY"))

    settings = Settings(provider_configs=(_config("fast"),))
    router = ModelRouter(settings)
    router.providers["fast"].transport = httpx.MockTransport(handler)
    router._circuits["fast::test-model"].record_rate_limit(45, 45)

    report = await router.live_models()

    assert not any(path.endswith("/chat/completions") for path in calls)
    assert report["models"] == []
    assert report["excluded"]["cooling_down"] == 1
    cooling = report["cooling_down"]
    assert [item["route_key"] for item in cooling] == ["fast::test-model"]
    assert cooling[0]["failure_kind"] == "rate_limited"
    assert cooling[0]["ping_kind"] == "skipped"
    assert cooling[0]["responsive"] is False
    assert 0 < cooling[0]["retry_after_seconds"] <= 45

    text = format_model_report(report)
    assert "خنک" in text
    assert "محدودیت نرخ" in text


def test_format_model_report_labels_429_provider_ping_and_countdown() -> None:
    text = format_model_report(
        {
            "checked_at": "2026-12-01T00:00:00+00:00",
            "checked": 0,
            "responsive_count": 0,
            "models": [],
            "excluded": {"cooling_down": 1},
            "providers": [
                {
                    "provider_id": "unorouter-auto",
                    "http_status": 429,
                    "latency_ms": 812,
                    "ok": False,
                    "auth_error": False,
                    "retry_after_seconds": 12,
                }
            ],
            "cooling_down": [
                {
                    "route_key": "unorouter-auto::claude-sonnet-4:free",
                    "name": "Claude Sonnet 4 (free)",
                    "retry_after_seconds": 9,
                }
            ],
        }
    )
    assert "HTTP ۴۲۹" in text
    assert "محدودیت نرخ" in text
    assert "۹ ثانیه" in text


def test_format_model_report_deferred_cap_matches_deep_mode() -> None:
    base = {
        "checked_at": "2026-12-01T00:00:00+00:00",
        "checked": 7,
        "responsive_count": 0,
        "models": [],
        "excluded": {"deferred_probe_budget": 1},
        "deferred": [
            {
                "route_key": "unorouter-auto::gemini-2.5-flash:free",
                "name": "Gemini 2.5 Flash (free)",
                "failure_kind": "probe_budget",
            }
        ],
    }
    normal = format_model_report(base)
    assert "۶ مدل برتر" in normal
    assert "Gemini 2.5 Flash (free)" in normal
    assert "unorouter-auto::gemini-2.5-flash:free" in normal

    deep = format_model_report(base, deep=True)
    assert "۱۲ مدل برتر" in deep
    assert "۶ مدل برتر" not in deep


def test_format_model_report_empty_with_cooldown_is_not_labelled_an_error() -> None:
    text = format_model_report(
        {
            "checked_at": "2026-12-01T00:00:00+00:00",
            "checked": 1,
            "responsive_count": 0,
            "models": [],
            "excluded": {"cooling_down": 1},
            "cooling_down": [
                {
                    "route_key": "unorouter-auto::claude-sonnet-4:free",
                    "name": "Claude Sonnet 4 (free)",
                    "retry_after_seconds": 30,
                }
            ],
        }
    )
    assert "خطا نیست" in text
    assert "خنک" in text
    assert "۳۰ ثانیه" in text


def test_model_api_and_chat_command_use_the_same_live_report(app_factory: Any) -> None:
    app = app_factory(settings={"provider_configs": (_config("fast"),)})
    app.state.model_router.providers["fast"].transport = _transport("ok")
    with TestClient(app) as client:
        headers = _pair(client)
        response = client.get("/api/v1/model", headers=headers)
        assert response.status_code == 200
        payload = response.json()
        assert payload["responsive_count"] == 1
        assert payload["models"][0]["provider_id"] == "fast"
        assert payload["cached"] is False

        cached = client.get("/api/v1/model", headers=headers)
        assert cached.status_code == 200
        assert cached.json()["cached"] is True
        forced = client.get("/api/v1/model", params={"force": "true"}, headers=headers)
        assert forced.status_code == 200
        assert forced.json()["cached"] is False

        created = client.post(
            "/api/v1/missions",
            headers=headers,
            json={"intent": "/model", "mode": "assistant", "use_memory": False},
        )
        assert created.status_code == 202
        mission_id = created.json()["mission"]["id"]
        for _ in range(50):
            mission = client.get(f"/api/v1/missions/{mission_id}", headers=headers).json()["mission"]
            if mission["status"] in {"completed", "failed"}:
                break
            time.sleep(0.02)
        assert mission["status"] == "completed"
        messages = client.get(
            f"/api/v1/missions/{mission_id}/messages", headers=headers
        ).json()["messages"]
        assert [item["role"] for item in messages] == ["user", "assistant"]
        report_text = messages[-1]["content"]
        assert "/model" in report_text
        assert "HTTP ۲۰۰" in report_text
        assert "پاسخگو: ۱" in report_text
        assert "هزینه: آزاد" in report_text
