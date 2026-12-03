from __future__ import annotations

import json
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
