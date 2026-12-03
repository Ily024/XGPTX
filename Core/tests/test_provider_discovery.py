from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from xgpt_os.config import ProviderConfig, Settings, _load_providers
from xgpt_os.providers.catalog import is_free_model
from xgpt_os.providers.discovery import (
    CUSTOM_BASE_ENV,
    CUSTOM_KEY_ENV,
    CUSTOM_MODEL_ENV,
    discover_providers,
    discovery_report,
)
from xgpt_os.providers.router import ModelRouter
from xgpt_os.providers.unorouter import UnorouterProvider


def test_retired_github_is_never_auto_enabled_or_setupable() -> None:
    found = discover_providers(
        {
            "GITHUB_TOKEN": "secret-not-copied-into-config",
            "OPENROUTER_API_KEY": "   ",
        }
    )
    assert found == ()

    from xgpt_os.providers.templates import get_template, public_templates

    ids = {item["id"] for item in public_templates()}
    assert "github-models-auto" not in ids
    assert get_template("github-models-auto") is None

    report = discovery_report({"GITHUB_TOKEN": "secret-not-copied-into-config"})
    row = next(item for item in report if item["env_var"] == "GITHUB_TOKEN")
    assert row["retired"] is True
    assert row["enabled"] is False
    assert row["status"] == "retired"
    assert "secret-not-copied-into-config" not in json.dumps(report)


def test_explicit_registry_cannot_resurrect_a_retired_provider() -> None:
    found = _load_providers(
        json.dumps(
            [
                {
                    "id": "github-models-auto",
                    "base_url": "https://models.github.ai/inference",
                    "model": "gpt-4o-mini",
                },
                {
                    "id": "stale-azure-github",
                    "base_url": "https://models.inference.ai.azure.com",
                    "model": "gpt-4o-mini",
                },
                {
                    "id": "groq-auto",
                    "base_url": "https://api.groq.com/openai/v1",
                    "model": "llama-3.3-70b-versatile",
                },
            ]
        )
    )
    assert [config.id for config in found] == ["groq-auto"]


def test_unorouter_is_curated_with_base_url_and_no_secret_value() -> None:
    found = discover_providers({"UNOROUTER_API_KEY": "secret-not-copied-into-config"})
    assert [config.id for config in found] == ["unorouter-auto"]
    config = found[0]
    assert config.base_url == "https://api.unorouter.com/v1"
    assert config.model.endswith(":free")
    assert config.api_key_env == "UNOROUTER_API_KEY"
    assert config.catalog_discovery is True
    assert "secret-not-copied-into-config" not in json.dumps(config.public_dict())

    openrouter = discover_providers({"OPENROUTER_API_KEY": "secret-not-copied"})[0]
    assert openrouter.id == "openrouter-auto"
    assert openrouter.cost_class == "free"

    adapter = ModelRouter._make_provider(config, 5.0)
    assert isinstance(adapter, UnorouterProvider)


def test_model_override_and_custom_provider() -> None:
    found = discover_providers(
        {
            "GROQ_API_KEY": "token",
            "XGPT_GROQ_MODEL": "custom-groq-model",
            CUSTOM_BASE_ENV: "https://llm.example/v1",
            CUSTOM_MODEL_ENV: "custom-model",
            CUSTOM_KEY_ENV: "MY_LLM_KEY",
            "MY_LLM_KEY": "token",
        }
    )
    assert [config.model for config in found] == ["custom-groq-model", "custom-model"]
    assert found[1].base_url == "https://llm.example/v1"


@pytest.mark.asyncio
async def test_unorouter_catalog_uses_authoritative_free_metadata(monkeypatch: Any) -> None:
    monkeypatch.setenv("UNOROUTER_API_KEY", "secret-not-logged")

    async def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://api.unorouter.com/api/pricing/catalog"
        assert "authorization" not in request.headers
        return httpx.Response(
            200,
            json={
                "models": [
                    {
                        "model_name": "free-chat-model:free",
                        "vendor": "Example",
                        "is_free": True,
                        "online": True,
                        "chat": True,
                        "supported_endpoint_types": ["openai"],
                        "tags": ["Tools", "128K"],
                        "input_price": 0,
                        "output_price": 0,
                        "own_purpose": {"trains_or_retains": False},
                    },
                    {
                        "model_name": "paid-chat-model",
                        "vendor": "Example",
                        "is_free": False,
                        "online": True,
                        "chat": True,
                        "supported_endpoint_types": ["openai"],
                        "tags": ["Tools"],
                        "input_price": 1,
                        "output_price": 2,
                    },
                    {
                        "model_name": "free-non-chat:free",
                        "vendor": "Example",
                        "is_free": True,
                        "online": True,
                        "chat": False,
                        "supported_endpoint_types": ["embedding"],
                        "tags": [],
                        "input_price": 0,
                        "output_price": 0,
                    },
                ]
            },
        )

    config = ProviderConfig(
        id="unorouter-auto",
        name="Unorouter Free",
        base_url="https://api.unorouter.com/v1",
        model="free-chat-model:free",
        api_key_env="UNOROUTER_API_KEY",
        cost_class="unknown",
    )
    provider = UnorouterProvider(config, transport=httpx.MockTransport(handler))
    catalog = await provider.fetch_catalog()
    free = [row for row in catalog if is_free_model(row)]
    assert [row["id"] for row in free] == ["free-chat-model:free"]
    assert "secret-not-logged" not in json.dumps(catalog)


def test_custom_provider_requires_credential_and_secure_url() -> None:
    assert discover_providers(
        {CUSTOM_BASE_ENV: "https://llm.example/v1", CUSTOM_MODEL_ENV: "m", CUSTOM_KEY_ENV: "K"}
    ) == ()
    assert discover_providers(
        {
            CUSTOM_BASE_ENV: "http://llm.example/v1",
            CUSTOM_MODEL_ENV: "m",
            CUSTOM_KEY_ENV: "K",
            "K": "token",
        }
    ) == ()


def test_explicit_registry_wins_over_auto_discovery(monkeypatch: Any, tmp_path: Any) -> None:
    monkeypatch.setenv("XGPT_DATA_DIR", str(tmp_path))
    explicit = _load_providers(
        json.dumps(
            [
                {
                    "id": "manual",
                    "name": "Manual",
                    "base_url": "https://manual.example/v1",
                    "model": "manual-model",
                }
            ]
        )
    )
    monkeypatch.setenv("XGPT_PROVIDERS_JSON", json.dumps([{
        "id": "manual",
        "name": "Manual",
        "base_url": "https://manual.example/v1",
        "model": "manual-model",
    }]))
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    settings = Settings.from_env()
    assert [config.id for config in settings.provider_configs] == ["manual"]
    assert explicit[0].id == "manual"


def test_discovery_report_never_exposes_values() -> None:
    report = discovery_report({"GROQ_API_KEY": "super-secret-value"})
    row = next(item for item in report if item["env_var"] == "GROQ_API_KEY")
    assert row["present"] is True
    assert row["enabled"] is True
    assert row["provider_id"] == "groq-auto"
    assert row["status"] == "active"
    assert "super-secret-value" not in json.dumps(report)
