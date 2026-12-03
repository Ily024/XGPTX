from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from xgpt_os.config import ProviderConfig
from xgpt_os.providers import credentials

ENV_NAME = "XGPT_TEST_PROVIDER_KEY"
GROQ_ENV = "GROQ_API_KEY"
SECRET = "xgpt-test-key-do-not-log-9283"


def _config() -> ProviderConfig:
    return ProviderConfig(
        id="test-provider",
        name="Test Provider",
        base_url="https://example.invalid/v1",
        model="test-model",
        api_key_env=ENV_NAME,
        key_optional=False,
    )


@pytest.fixture
def client(app_factory: Any) -> Any:
    app = app_factory(settings={"provider_configs": (_config(),)})
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (ENV_NAME, GROQ_ENV):
        monkeypatch.delenv(name, raising=False)
    yield
    for name in (ENV_NAME, GROQ_ENV):
        monkeypatch.delenv(name, raising=False)


def test_credentials_are_stored_with_private_permissions_and_loaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configs = (_config(),)
    credentials.save(tmp_path, ENV_NAME, SECRET, configs)
    monkeypatch.delenv(ENV_NAME, raising=False)

    path = credentials.credentials_path(tmp_path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert credentials.load_into_environ(tmp_path, configs) == 1
    assert os.environ[ENV_NAME] == SECRET
    assert _config().configured is True
    assert _config().public_dict()["credential_configured"] is True

    # An explicit operator variable must win over a stored key.
    monkeypatch.setenv(ENV_NAME, "operator-value")
    assert credentials.load_into_environ(tmp_path, configs) == 0
    assert os.environ[ENV_NAME] == "operator-value"

    assert credentials.remove(tmp_path, ENV_NAME, configs) is True
    monkeypatch.delenv(ENV_NAME, raising=False)
    assert not path.exists()
    assert _config().configured is False


def test_saving_a_key_never_overrides_an_operator_env_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configs = (_config(),)
    monkeypatch.setenv(ENV_NAME, "operator-value")

    credentials.save(tmp_path, ENV_NAME, SECRET, configs)
    assert os.environ[ENV_NAME] == "operator-value"

    removed = credentials.remove(tmp_path, ENV_NAME, configs)
    assert removed is True
    assert os.environ[ENV_NAME] == "operator-value"


def test_saving_a_new_key_updates_an_xgpt_managed_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configs = (_config(),)
    credentials.save(tmp_path, ENV_NAME, SECRET, configs)
    assert os.environ[ENV_NAME] == SECRET

    credentials.save(tmp_path, ENV_NAME, "second-value", configs)
    assert os.environ[ENV_NAME] == "second-value"


def test_validation_rejects_unsafe_names_and_secrets(tmp_path: Path) -> None:
    configs = (_config(),)
    for env_name in ("lowercase", "BAD-NAME", "PATH", "UNREGISTERED_KEY"):
        with pytest.raises(credentials.CredentialError):
            credentials.save(tmp_path, env_name, SECRET, configs)
    for bad_key in ("", "   ", "line\nbreak", "tab\there", None, "x" * 5000):
        with pytest.raises(credentials.CredentialError):
            credentials.save(tmp_path, ENV_NAME, bad_key, configs)
    assert not credentials.credentials_path(tmp_path).exists()


def test_credential_api_never_returns_or_logs_the_key(
    client: Any, authenticated: Any
) -> None:
    headers = authenticated()

    response = client.post(
        "/api/v1/models/credentials",
        headers=headers,
        json={"provider_id": "test-provider", "api_key": SECRET},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["provider_id"] == "test-provider"
    assert body["credential_configured"] is True
    assert SECRET not in response.text

    gateway = client.get("/api/v1/gateway", headers=headers)
    assert gateway.status_code == 200, gateway.text
    provider = next(
        item for item in gateway.json()["providers"] if item["id"] == "test-provider"
    )
    assert provider["credential_configured"] is True
    assert SECRET not in gateway.text

    audit = json.dumps([dict(row) for row in client.app.state.database.list_audit(50)])
    assert SECRET not in audit

    data_dir: Path = client.app.state.settings.data_dir
    stored = credentials.credentials_path(data_dir).read_text(encoding="utf-8")
    assert SECRET in stored
    assert stat.S_IMODE(credentials.credentials_path(data_dir).stat().st_mode) == 0o600

    removed = client.delete(
        "/api/v1/models/credentials/test-provider", headers=headers
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["credential_configured"] is False
    assert SECRET not in removed.text


def test_credential_api_requires_session_and_csrf(client: Any, authenticated: Any) -> None:
    payload = {"provider_id": "test-provider", "api_key": SECRET}
    denied = client.post("/api/v1/models/credentials", json=payload)
    assert denied.status_code in {401, 403}

    headers = authenticated()
    no_csrf = dict(headers)
    no_csrf.pop("X-CSRF-Token")
    denied_csrf = client.post("/api/v1/models/credentials", headers=no_csrf, json=payload)
    assert denied_csrf.status_code == 403


def test_credential_api_rejects_unknown_provider(client: Any, authenticated: Any) -> None:
    headers = authenticated()
    response = client.post(
        "/api/v1/models/credentials",
        headers=headers,
        json={"provider_id": "does-not-exist", "api_key": SECRET},
    )
    assert response.status_code == 404
    assert SECRET not in response.text


def test_template_list_is_curated_and_secret_free(client: Any, authenticated: Any) -> None:
    headers = authenticated()
    response = client.get("/api/v1/models/templates", headers=headers)
    assert response.status_code == 200, response.text
    ids = {item["id"] for item in response.json()["templates"]}
    assert {"kilo-gateway", "groq-auto", "openrouter-auto", "openai-auto", "unorouter-auto"} <= ids
    assert "github-models-auto" not in ids  # retired by GitHub on 2026-07-30
    assert SECRET not in response.text
    for item in response.json()["templates"]:
        assert item["base_url"].startswith("https://")
        assert item["env_var"].isupper()


def test_setup_replace_and_remove_a_curated_provider(
    client: Any, authenticated: Any
) -> None:
    headers = authenticated()
    first = client.post(
        "/api/v1/models/providers",
        headers=headers,
        json={"template_id": "groq-auto", "api_key": SECRET},
    )
    assert first.status_code == 200, first.text
    assert SECRET not in first.text
    providers = {item["id"]: item for item in first.json()["providers"]}
    assert providers["groq-auto"]["credential_configured"] is True
    assert any(
        item["id"] == "groq-auto" and item["user_setup"]
        for item in first.json()["templates"]
    )

    replacement = client.post(
        "/api/v1/models/providers",
        headers=headers,
        json={"template_id": "groq-auto", "api_key": "replacement-key-9283"},
    )
    assert replacement.status_code == 200, replacement.text
    assert SECRET not in replacement.text

    audit = json.dumps([dict(row) for row in client.app.state.database.list_audit(50)])
    assert SECRET not in audit
    assert "replacement-key-9283" not in audit

    removed = client.delete("/api/v1/models/providers/groq-auto", headers=headers)
    assert removed.status_code == 200, removed.text
    remaining = {item["id"]: item for item in removed.json()["providers"]}
    assert "groq-auto" not in remaining
    assert not any(item["id"] == "groq-auto" and item["user_setup"] for item in removed.json()["templates"])


def test_setup_rejects_unknown_template_and_requires_csrf(
    client: Any, authenticated: Any
) -> None:
    headers = authenticated()
    unknown = client.post(
        "/api/v1/models/providers",
        headers=headers,
        json={"template_id": "evil-template", "api_key": SECRET},
    )
    assert unknown.status_code == 404
    assert SECRET not in unknown.text

    no_csrf = dict(headers)
    no_csrf.pop("X-CSRF-Token")
    denied = client.post(
        "/api/v1/models/providers",
        headers=no_csrf,
        json={"template_id": "groq-auto", "api_key": SECRET},
    )
    assert denied.status_code == 403

    anonymous = client.post(
        "/api/v1/models/providers",
        json={"template_id": "groq-auto", "api_key": SECRET},
    )
    assert anonymous.status_code in {401, 403}


def test_key_check_reports_real_ping_latency_and_free_catalog(
    client: Any, authenticated: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xgpt_os.providers.base import ProviderFailure
    from xgpt_os.providers.openai_compatible import OpenAICompatibleProvider

    calls = 0

    async def fake_catalog(self: Any) -> list[dict[str, Any]]:
        nonlocal calls
        calls += 1
        return [
            {
                "id": "llama-3.3-70b-versatile",
                "name": "Llama 70B",
                "isFree": True,
                "context_length": 128000,
                "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
            },
            {"id": "paid-model", "isFree": False, "pricing": {"prompt": "1", "completion": "2"}},
        ]

    monkeypatch.setattr(OpenAICompatibleProvider, "fetch_catalog", fake_catalog)
    headers = authenticated()
    setup = client.post(
        "/api/v1/models/providers",
        headers=headers,
        json={"template_id": "groq-auto", "api_key": SECRET},
    )
    assert setup.status_code == 200, setup.text

    checked = client.post("/api/v1/models/providers/groq-auto/check", headers=headers)
    assert checked.status_code == 200, checked.text
    body = checked.json()
    check = body["check"]
    assert check["valid"] is True
    assert check["http_status"] == 200
    assert isinstance(check["latency_ms"], (int, float))
    assert check["model_count"] == 2
    assert check["free_models"] >= 1
    assert check["catalog_evidence"]["free"] >= 1
    assert calls == 1
    assert SECRET not in checked.text

    provider = next(item for item in body["providers"] if item["id"] == "groq-auto")
    assert provider["free_model_count"] >= 1
    assert provider["catalog_free_count"] >= 1
    audit = json.dumps([dict(row) for row in client.app.state.database.list_audit(50)])
    assert SECRET not in audit

    async def failing(self: Any) -> list[dict[str, Any]]:
        raise ProviderFailure("groq-auto", "Provider catalog is unreachable or timed out", kind="network")

    monkeypatch.setattr(OpenAICompatibleProvider, "fetch_catalog", failing)
    failed = client.post("/api/v1/models/providers/groq-auto/check", headers=headers)
    assert failed.status_code == 200, failed.text
    failed_check = failed.json()["check"]
    assert failed_check["valid"] is False
    assert "unreachable" in (failed_check["reason"] or "")
    assert SECRET not in failed.text


def test_remove_and_readd_never_keep_stale_catalog_evidence(
    client: Any, authenticated: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xgpt_os.providers.base import ProviderFailure
    from xgpt_os.providers.openai_compatible import OpenAICompatibleProvider

    async def good_catalog(self: Any) -> list[dict[str, Any]]:
        return [{"id": "llama-3.3-70b-versatile", "isFree": True}]

    monkeypatch.setattr(OpenAICompatibleProvider, "fetch_catalog", good_catalog)
    headers = authenticated()
    assert client.post(
        "/api/v1/models/providers",
        headers=headers,
        json={"template_id": "groq-auto", "api_key": SECRET},
    ).status_code == 200
    assert client.post(
        "/api/v1/models/providers/groq-auto/check", headers=headers
    ).status_code == 200

    removed = client.delete("/api/v1/models/providers/groq-auto", headers=headers)
    assert removed.status_code == 200, removed.text
    snapshot = client.get("/api/v1/models", headers=headers).json()
    assert all(item["id"] != "groq-auto" for item in snapshot["models"])
    assert all(row["provider_id"] != "groq-auto" for row in snapshot["catalog"])
    assert "groq-auto" not in client.app.state.model_router._catalog_evidence
    assert "groq-auto" not in client.app.state.model_router._catalog

    async def failing_catalog(self: Any) -> list[dict[str, Any]]:
        raise ProviderFailure("groq-auto", "Provider catalog is unreachable or timed out", kind="network")

    monkeypatch.setattr(OpenAICompatibleProvider, "fetch_catalog", failing_catalog)
    assert client.post(
        "/api/v1/models/providers",
        headers=headers,
        json={"template_id": "groq-auto", "api_key": "replacement-key-9283"},
    ).status_code == 200
    checked = client.post(
        "/api/v1/models/providers/groq-auto/check", headers=headers
    ).json()["check"]
    assert checked["valid"] is False
    evidence = checked["catalog_evidence"]
    assert evidence["free"] == 0
    assert evidence["models"] == 0
    assert evidence["error"]
    assert SECRET not in json.dumps(snapshot)
    assert "replacement-key-9283" not in json.dumps(checked)


def test_key_check_requires_session_and_csrf(client: Any, authenticated: Any) -> None:
    denied = client.post("/api/v1/models/providers/groq-auto/check")
    assert denied.status_code in {401, 403}
    headers = authenticated()
    no_csrf = dict(headers)
    no_csrf.pop("X-CSRF-Token")
    denied_csrf = client.post("/api/v1/models/providers/groq-auto/check", headers=no_csrf)
    assert denied_csrf.status_code == 403


def test_curated_unorouter_template_uses_base_url_not_completion_path() -> None:
    from xgpt_os.providers.templates import get_template

    source = get_template("unorouter-auto")
    assert source is not None
    assert source.base_url == "https://api.unorouter.com/v1"
    assert not source.base_url.endswith("/chat/completions")
    assert source.env_var == "UNOROUTER_API_KEY"
    assert get_template("github-models-auto") is None
