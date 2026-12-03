from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from xgpt_os.config import ProviderConfig, Settings, _load_providers, validate_provider_url
from xgpt_os.providers.base import ChatMessage, ProviderFailure
from xgpt_os.providers.openai_compatible import OpenAICompatibleProvider
from xgpt_os.providers.router import ModelRouter


def test_provider_url_requires_secure_remote_endpoint() -> None:
    assert validate_provider_url("http://127.0.0.1:11434/v1") == "http://127.0.0.1:11434/v1"
    assert validate_provider_url("https://api.example/v1") == "https://api.example/v1"
    for value in (
        "http://provider.example/v1",
        "ftp://provider.example/v1",
        "https://user:pass@provider.example/v1",
        "https://provider.example/v1?token=secret",
        "//provider.example/v1",
    ):
        with pytest.raises(ValueError):
            validate_provider_url(value)


def test_provider_configuration_rejects_ambiguous_enable_and_secret_fields() -> None:
    with pytest.raises(ValueError):
        _load_providers(
            json.dumps(
                [
                    {
                        "id": "provider",
                        "base_url": "https://api.example/v1",
                        "model": "model",
                        "enabled": "false",
                    }
                ]
            )
        )
    with pytest.raises(ValueError):
        _load_providers(
            json.dumps(
                [
                    {
                        "id": "provider",
                        "base_url": "https://api.example/v1",
                        "model": "model",
                        "api_key_env": "BAD;KEY",
                    }
                ]
            )
        )


def test_settings_reject_public_binding() -> None:
    with pytest.raises(ValueError):
        Settings(host="0.0.0.0")
    with pytest.raises(ValueError):
        Settings(environment="production", trusted_origins=("http://192.168.1.10:8000",))


@pytest.mark.asyncio
async def test_model_probe_requires_configured_model_in_catalog() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "other-model"}]})
        return httpx.Response(404)

    config = ProviderConfig(
        id="probe",
        name="Probe",
        base_url="https://provider.example/v1",
        model="wanted-model",
    )
    provider = OpenAICompatibleProvider(
        config,
        transport=httpx.MockTransport(handler),
    )
    success, reason = await provider.probe()
    assert success is False
    assert reason == "Configured model was not present in the provider catalog"


@pytest.mark.asyncio
async def test_model_probe_rejects_empty_or_unverifiable_catalog() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": []})

    config = ProviderConfig(
        id="probe",
        name="Probe",
        base_url="https://provider.example/v1",
        model="wanted-model",
    )
    provider = OpenAICompatibleProvider(
        config,
        transport=httpx.MockTransport(handler),
    )
    success, reason = await provider.probe()
    assert success is False
    assert reason == "Provider did not return a verifiable model catalog"


@pytest.mark.asyncio
async def test_streaming_never_exposes_provider_error_body_or_api_key(monkeypatch: Any) -> None:
    secret = "never-return-this-provider-key"
    monkeypatch.setenv("XGPT_TEST_API_KEY", secret)

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {secret}"
        return httpx.Response(401, text=f"unauthorized {secret}")

    config = ProviderConfig(
        id="private",
        name="Private provider",
        base_url="https://provider.example/v1",
        model="model",
        api_key_env="XGPT_TEST_API_KEY",
    )
    provider = OpenAICompatibleProvider(
        config,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(ProviderFailure) as error:
        async for _ in provider.stream_chat([ChatMessage("user", "hello")]):
            pass
    assert secret not in str(error.value)
    assert "HTTP 401" in str(error.value)


@pytest.mark.asyncio
async def test_model_router_reports_catalog_check_separately_from_successful_chat() -> None:
    config = ProviderConfig(
        id="local",
        name="Local",
        base_url="http://127.0.0.1:11434/v1",
        model="qwen3:8b",
        tasks=("chat",),
    )
    router = ModelRouter(Settings(provider_configs=(config,)))

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"id": "qwen3:8b"}]})

    router.providers["local"].transport = httpx.MockTransport(handler)
    checked = await router.verify("local")
    assert checked is not None
    assert checked["catalog_verified"] is True
    assert checked["state"] == "UNVERIFIED"
    assert checked["last_successful_request_at"] is None

    router.record_request("local", True)
    verified = router.list_models()[0]
    assert verified["state"] == "AVAILABLE"
    assert verified["last_successful_request_at"] is not None


@pytest.mark.asyncio
async def test_model_router_reports_configured_but_unverified_provider(monkeypatch: Any) -> None:
    monkeypatch.delenv("XGPT_TEST_API_KEY", raising=False)
    config = ProviderConfig(
        id="local",
        name="Local",
        base_url="http://127.0.0.1:11434/v1",
        model="qwen3:8b",
        tasks=("chat",),
    )
    router = ModelRouter(Settings(provider_configs=(config,)))
    assert router.aggregate_state() == "UNVERIFIED"
    assert router.candidates("chat")[0].id == "local"
    assert router.list_models()[0]["cost_verified"] is False


def test_stale_success_is_reported_as_degraded_not_available() -> None:
    """A provider that answered hours ago must not make the dashboard green.

    Measured on this device: five providers reported AVAILABLE while every live
    chat answered 403/429, because a catalog route had answered up to 38 hours
    earlier.
    """

    config = ProviderConfig(
        id="local",
        name="Local",
        base_url="http://127.0.0.1:11434/v1",
        model="qwen3:8b",
        tasks=("chat",),
    )
    router = ModelRouter(Settings(provider_configs=(config,)))
    router.record_request("local", True)
    assert router.list_models()[0]["state"] == "AVAILABLE"
    assert router.aggregate_state() == "AVAILABLE"

    route_key = next(iter(router._health))
    router._health[route_key]["last_successful_request_at"] = (
        datetime.now(UTC) - timedelta(hours=40)
    ).isoformat()

    row = router.list_models()[0]
    assert row["state"] == "DEGRADED"
    assert row["last_successful_request_at"] is not None
    assert "40" in str(row["failure_reason"]) or "ساعت" in str(row["failure_reason"])
    assert router.aggregate_state() == "DEGRADED"


def test_available_without_any_successful_request_is_reported_as_degraded() -> None:
    config = ProviderConfig(
        id="local",
        name="Local",
        base_url="http://127.0.0.1:11434/v1",
        model="qwen3:8b",
        tasks=("chat",),
    )
    router = ModelRouter(Settings(provider_configs=(config,)))
    route_key = next(iter(router._health))
    router._health[route_key]["state"] = "AVAILABLE"
    router._health[route_key]["last_successful_request_at"] = None

    assert router.list_models()[0]["state"] == "DEGRADED"
    assert router.aggregate_state() == "DEGRADED"


def test_catalog_refresh_does_not_hide_a_recent_real_answer() -> None:
    """A re-added route must not claim to be unverified while its own recent
    success is on screen: `catalog.refresh` resets the stored label."""

    config = ProviderConfig(
        id="local",
        name="Local",
        base_url="http://127.0.0.1:11434/v1",
        model="qwen3:8b",
        tasks=("chat",),
    )
    router = ModelRouter(Settings(provider_configs=(config,)))
    router.record_request("local", True)
    assert router.list_models()[0]["state"] == "AVAILABLE"

    # Re-adding the route is exactly what a catalog refresh does.
    router._add_route(config, "qwen3:8b", meta=None, is_default=True)
    route_key = next(iter(router._health))
    assert router._health[route_key]["state"] == "UNVERIFIED"  # label was reset

    row = router.list_models()[0]
    assert row["state"] == "AVAILABLE"
    assert row["last_successful_request_at"] is not None


def test_reset_label_is_not_upgraded_over_a_recorded_failure() -> None:
    config = ProviderConfig(
        id="local",
        name="Local",
        base_url="http://127.0.0.1:11434/v1",
        model="qwen3:8b",
        tasks=("chat",),
    )
    router = ModelRouter(Settings(provider_configs=(config,)))
    router.record_request("local", True)
    router._add_route(config, "qwen3:8b", meta=None, is_default=True)
    route_key = next(iter(router._health))
    router._health[route_key]["failure_reason"] = "Provider returned HTTP 401"

    assert router.list_models()[0]["state"] == "UNVERIFIED"


def test_catalog_rows_reconcile_stale_success_with_their_provider() -> None:
    """A route card must not claim AVAILABLE for evidence the provider row
    already calls stale: both read the same freshness rule."""

    config = ProviderConfig(
        id="local",
        name="Local",
        base_url="http://127.0.0.1:11434/v1",
        model="qwen3:8b",
        tasks=("chat",),
    )
    router = ModelRouter(Settings(provider_configs=(config,)))
    router.record_request("local", True)
    assert router.list_catalog()[0]["state"] == "AVAILABLE"

    route_key = next(iter(router._health))
    router._health[route_key]["last_successful_request_at"] = (
        datetime.now(UTC) - timedelta(hours=118)
    ).isoformat()

    route_row = next(item for item in router.list_catalog())
    provider_row = router.list_models()[0]
    assert route_row["state"] == "DEGRADED"
    assert provider_row["state"] == "DEGRADED"
    assert route_row["failure_reason"], "a stale route must explain itself"
    assert "ساعت" in str(route_row["failure_reason"])


def test_openrouter_legacy_template_id_aliases_to_canonical() -> None:
    from xgpt_os.providers.templates import get_template, canonical_id

    assert canonical_id("openrouter-free") == "openrouter-auto"
    template = get_template("openrouter-free")
    assert template is not None
    assert template.id == "openrouter-auto"


def test_autoroute_snapshot_prefers_verified_free_ready_routes() -> None:
    config = ProviderConfig(
        id="groq-auto",
        name="Groq",
        base_url="https://api.groq.com/openai/v1",
        model="llama-3.3-70b-versatile",
        api_key_env="GROQ_API_KEY",
        tasks=("chat",),
        cost_class="free",
    )
    router = ModelRouter(Settings(provider_configs=(config,)))
    snap = router.autoroute_snapshot()
    assert snap["policy"] == "free_only_verified_first"
    assert "ready_count" in snap
