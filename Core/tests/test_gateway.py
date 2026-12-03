from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import httpx
import pytest

from xgpt_os.config import ProviderConfig, Settings
from xgpt_os.providers.base import ChatMessage, ProviderFailure
from xgpt_os.providers.catalog import (
    descriptor_from_metadata,
    is_free_model,
    score_descriptor,
)
from xgpt_os.providers.discovery import (
    KILO_BASE_URL,
    discover_providers,
    kilo_enabled,
    kilo_provider_config,
)
from xgpt_os.providers.openai_compatible import OpenAICompatibleProvider
from xgpt_os.providers.router import (
    GatewayError,
    GatewayRequest,
    ModelRouter,
    _looks_garbled,
)
from xgpt_os.security import redact_secrets, sanitize_for_model


def _config(
    provider_id: str = "fake",
    model: str = "test-model",
    *,
    priority: int = 100,
    api_key_env: str = "",
) -> ProviderConfig:
    return ProviderConfig(
        id=provider_id,
        name=provider_id,
        base_url="https://provider.example/v1",
        model=model,
        tasks=("chat", "analysis", "code"),
        priority=priority,
        api_key_env=api_key_env,
    )


def _settings(*configs: ProviderConfig, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "provider_configs": configs,
        "provider_retry_base_seconds": 0.05,
        "provider_retry_max_seconds": 0.06,
        **overrides,
    }
    return Settings(**values)


def _completion(text: str, *, finish_reason: str = "stop") -> dict[str, Any]:
    return {
        "id": "chatcmpl-test",
        "model": "test-model",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": finish_reason,
            }
        ],
        "usage": {"total_tokens": 12},
    }


# --------------------------------------------------------------- catalog logic


def test_free_model_detection_requires_live_evidence() -> None:
    assert is_free_model({"isFree": True}) is True
    assert is_free_model({"pricing": {"prompt": "0", "completion": "0"}}) is True
    assert is_free_model({"pricing": {"prompt": "0", "completion": "0.5"}}) is False
    assert is_free_model({}) is False
    assert is_free_model({"pricing": "free"}) is False


def test_descriptor_uses_hard_metadata_not_marketing_names() -> None:
    descriptor = descriptor_from_metadata(
        "kilo-gateway",
        "kilo-auto/free",
        {
            "id": "kilo-auto/free",
            "name": "Kilo Auto Free",
            "context_length": 256000,
            "top_provider": {"max_completion_tokens": 32768},
            "architecture": {
                "input_modalities": ["text", "image"],
                "output_modalities": ["text"],
            },
            "supported_parameters": ["tools", "response_format", "reasoning"],
            "isFree": True,
            "mayTrainOnYourPrompts": True,
            "pricing": {"prompt": "0", "completion": "0"},
        },
        provider_priority=10,
    )
    assert descriptor.is_free is True
    assert descriptor.may_train_on_prompts is True
    assert descriptor.context_length == 256000
    assert descriptor.max_output_tokens == 32768
    assert descriptor.supports_tools is True
    assert descriptor.supports_json is True
    assert descriptor.vision_input is True
    assert descriptor.supports("long_context") is True
    assert descriptor.supports("vision") is True

    score = score_descriptor(
        descriptor, task_kind="chat", language="fa", needs=frozenset({"json"})
    )
    plain = score_descriptor(
        descriptor_from_metadata("kilo-gateway", "plain", {"id": "plain"}),
        task_kind="chat",
        language="fa",
    )
    assert score > plain


def test_family_ranking_hint_prefers_strong_families_but_never_beats_evidence() -> None:
    """A curated name hint only orders already-eligible free routes.

    It must never outrank a model with real inference evidence, and it must not
    make a paid/unknown-priced model eligible (that decision stays in
    ``is_free_model``).
    """

    def route(model_id: str) -> Any:
        return descriptor_from_metadata(
            "unorouter-auto", model_id, {"id": model_id, "isFree": True}
        )

    neutral = route("neutral-model")
    claude = route("claude-sonnet-4:free")
    gemini = route("gemini-2.5-flash:free")
    deepseek = route("deepseek-chat:free")
    for candidate in (claude, gemini, deepseek):
        assert score_descriptor(candidate, task_kind="chat", language="en") > score_descriptor(
            neutral, task_kind="chat", language="en"
        )

    neutral.verified["inference"] = True
    assert score_descriptor(neutral, task_kind="chat", language="en") > score_descriptor(
        claude, task_kind="chat", language="en"
    )


def test_catalog_added_route_loads_persisted_capability_evidence() -> None:
    class FakeDatabase:
        def get_model_probes(self, route_key: str) -> list[dict[str, Any]]:
            if route_key.endswith("new-model"):
                return [
                    {
                        "capability": "inference",
                        "passed": 1,
                        "checked_at": "2026-01-01T00:00:00+00:00",
                    }
                ]
            return []

    router = ModelRouter(_settings(_config()), database=FakeDatabase())
    route = router._add_route(router.configs["fake"], "new-model")
    assert route.descriptor.verified["inference"] is True
    assert router._health[route.route_key]["state"] == "AVAILABLE"


def test_provider_state_reflects_any_available_route() -> None:
    """Any usable route keeps the provider available, but only while fresh.

    The freshness timestamp is part of the contract: an AVAILABLE flag with no
    recent success is exactly what made the dashboard green while every live
    chat failed.
    """

    from datetime import UTC, datetime

    router = ModelRouter(_settings(_config()))
    route = router.routes["fake::test-model"]
    router._health[route.route_key]["state"] = "AVAILABLE"
    router._health[route.route_key]["last_successful_request_at"] = (
        datetime.now(UTC).isoformat()
    )
    assert router.list_models()[0]["state"] == "AVAILABLE"
    assert router.aggregate_state() == "AVAILABLE"


# ------------------------------------------------------------ Kilo opt-in only


def test_kilo_is_opt_in_and_key_optional(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("XGPT_ENABLE_KILO_FREE", raising=False)
    monkeypatch.delenv("KILO_API_KEY", raising=False)
    assert kilo_enabled({}) is False
    assert kilo_enabled({"XGPT_ENABLE_KILO_FREE": "1"}) is True
    assert kilo_enabled({"KILO_API_KEY": "sk-test"}) is True

    config = kilo_provider_config({})
    assert config.base_url == KILO_BASE_URL
    assert config.model == "kilo-auto/free"
    assert config.key_optional is True
    assert config.cost_class == "free"


def test_kilo_appears_only_when_enabled_and_explicit_providers_survive(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    monkeypatch.setenv("XGPT_DATA_DIR", str(tmp_path))
    explicit = json.dumps(
        [
            {
                "id": "manual-explicit",
                "base_url": "https://models.example/v1",
                "model": "openai/gpt-4o-mini",
                "api_key_env": "MANUAL_TEST_KEY",
            }
        ]
    )
    monkeypatch.setenv("XGPT_PROVIDERS_JSON", explicit)
    monkeypatch.setenv("MANUAL_TEST_KEY", "test-token")
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    monkeypatch.delenv("XGPT_ENABLE_KILO_FREE", raising=False)
    monkeypatch.delenv("KILO_API_KEY", raising=False)
    disabled = Settings.from_env()
    assert [config.id for config in disabled.provider_configs] == ["manual-explicit"]

    monkeypatch.setenv("XGPT_ENABLE_KILO_FREE", "1")
    enabled = Settings.from_env()
    ids = [config.id for config in enabled.provider_configs]
    assert ids == ["manual-explicit", "kilo-gateway"]
    kilo = next(config for config in enabled.provider_configs if config.id == "kilo-gateway")
    assert kilo.configured is True
    assert kilo.key_optional is True


def test_discovery_does_not_add_kilo_without_consent() -> None:
    assert discover_providers({}) == ()
    found = discover_providers({"XGPT_ENABLE_KILO_FREE": "1"})
    assert [config.id for config in found] == ["kilo-gateway"]


# --------------------------------------------------------- error normalization


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "expected_kind", "retryable", "auth", "stale"),
    [
        (401, "auth", False, True, False),
        (403, "auth", False, True, False),
        (404, "not_found", False, False, True),
        (429, "rate_limited", True, False, False),
        (500, "transient", True, False, False),
        (503, "transient", True, False, False),
        (400, "bad_request", False, False, False),
    ],
)
async def test_provider_status_is_normalized_safely(
    status: int, expected_kind: str, retryable: bool, auth: bool, stale: bool
) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status,
            headers={"retry-after": "7"},
            text="raw provider body with sk-secret-value-12345",
        )

    provider = OpenAICompatibleProvider(
        _config(api_key_env=""), transport=httpx.MockTransport(handler)
    )
    with pytest.raises(ProviderFailure) as error:
        await provider.complete([ChatMessage("user", "hello")])
    failure = error.value
    assert failure.kind == expected_kind
    assert failure.retryable is retryable
    assert failure.auth_error is auth
    assert failure.catalog_stale is stale
    assert failure.status_code == status
    assert "sk-secret-value-12345" not in str(failure)
    if status == 429:
        assert failure.retry_after == 7.0


@pytest.mark.asyncio
async def test_reasoning_exhausted_content_is_a_safe_retryable_failure() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "reasoning": "thinking forever",
                        },
                        "finish_reason": "length",
                    }
                ],
                "usage": {
                    "completion_tokens_details": {"reasoning_tokens": 4096}
                },
            },
        )

    provider = OpenAICompatibleProvider(
        _config(), transport=httpx.MockTransport(handler)
    )
    with pytest.raises(ProviderFailure) as error:
        await provider.complete([ChatMessage("user", "hello")], max_tokens=32)
    assert error.value.kind == "reasoning_exhausted"
    assert error.value.empty_content is True
    assert error.value.retryable is True


def test_task_specialization_uses_verified_capability_evidence() -> None:
    class Route:
        def __init__(self, verified: dict[str, bool], priority: int = 100) -> None:
            self.descriptor = descriptor_from_metadata(
                "kilo-gateway",
                "m" if priority == 100 else "n",
                {
                    "id": "m",
                    "context_length": 200000,
                    "architecture": {
                        "input_modalities": ["text"],
                        "output_modalities": ["text"],
                    },
                    "supported_parameters": ["tools", "response_format"],
                    "isFree": True,
                },
                provider_priority=priority,
            )
            self.descriptor.verified.update(verified)
            self.route_key = self.descriptor.route_key

    chatter = Route({"inference": True, "tools": False, "json": False})
    tool_model = Route({"inference": True, "tools": True, "json": True}, priority=99)

    def score(route: Route, task: str) -> float:
        return score_descriptor(
            route.descriptor,
            task_kind=task,
            language="fa",
            needs=frozenset({"tools"}) if task == "tools" else frozenset(),
        )

    assert score(tool_model, "tools") > score(chatter, "tools")
    assert score(tool_model, "json") > score(chatter, "json")
    assert score(chatter, "chat") >= score(tool_model, "chat") - 30


# ------------------------------------------------------------------- retry/run


@pytest.mark.asyncio
async def test_transient_failure_retries_same_route_then_succeeds() -> None:
    calls = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503, text="busy")
        return httpx.Response(200, json=_completion("ok"))

    router = ModelRouter(_settings(_config()))
    router.providers["fake"].transport = httpx.MockTransport(handler)
    events: list[str] = []

    async def on_event(event_type: str, message: str, data: dict[str, Any]) -> None:
        events.append(event_type)

    result = await router.run(
        GatewayRequest(messages=[ChatMessage("user", "hi")], stream=False),
        on_event=on_event,
    )
    assert result.text == "ok"
    assert result.attempts == 2
    assert calls == 2
    assert "provider_retry" in events
    assert "provider_succeeded" in events


@pytest.mark.asyncio
async def test_empty_reasoning_model_falls_back_to_verified_model() -> None:
    async def empty_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "reasoning": "spent all tokens",
                        },
                        "finish_reason": "length",
                    }
                ]
            },
        )

    async def good_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion("پاسخ درست"))

    router = ModelRouter(
        _settings(_config("first", priority=1), _config("second", priority=2))
    )
    router.providers["first"].transport = httpx.MockTransport(empty_handler)
    router.providers["second"].transport = httpx.MockTransport(good_handler)
    events: list[str] = []

    async def on_event(event_type: str, message: str, data: dict[str, Any]) -> None:
        events.append(event_type)

    result = await router.run(
        GatewayRequest(messages=[ChatMessage("user", "سلام")], language="fa"),
        on_event=on_event,
    )
    assert result.provider_id == "second"
    assert result.text == "پاسخ درست"
    assert result.fallback_used is True
    assert "fallback_selected" in events


@pytest.mark.asyncio
async def test_empty_content_falls_back_without_wasting_retries() -> None:
    calls = 0

    async def empty_handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=_completion(""))

    async def good_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion("پاسخ درست"))

    router = ModelRouter(
        _settings(
            _config("first", priority=1),
            _config("second", priority=2),
            provider_max_attempts=3,
        )
    )
    router.providers["first"].transport = httpx.MockTransport(empty_handler)
    router.providers["second"].transport = httpx.MockTransport(good_handler)

    result = await router.run(
        GatewayRequest(messages=[ChatMessage("user", "سلام")], language="fa")
    )
    assert result.provider_id == "second"
    assert calls == 1


@pytest.mark.asyncio
async def test_fourth_route_is_used_when_first_three_fail() -> None:
    async def bad_request(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400)

    async def good(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion("چهارمین مسیر"))

    router = ModelRouter(
        _settings(
            _config("a", priority=1),
            _config("b", priority=2),
            _config("c", priority=3),
            _config("d", priority=4),
            provider_max_attempts=1,
        )
    )
    for provider_id in ("a", "b", "c"):
        router.providers[provider_id].transport = httpx.MockTransport(bad_request)
    router.providers["d"].transport = httpx.MockTransport(good)

    result = await router.run(
        GatewayRequest(messages=[ChatMessage("user", "سلام")], language="fa")
    )
    assert result.provider_id == "d"
    assert result.text == "چهارمین مسیر"


def test_live_success_evidence_beats_larger_context_window() -> None:
    router = ModelRouter(
        _settings(_config("small", priority=10), _config("large", priority=10))
    )
    small = router.routes["small::test-model"]
    large = router.routes["large::test-model"]
    small.descriptor.context_length = 1_000
    large.descriptor.context_length = 1_000_000
    router._health[small.route_key]["last_successful_request_at"] = (
        "2026-11-25T00:00:00+00:00"
    )

    assert router.candidates("chat")[0].route_key == small.route_key


def test_garbled_detector_ignores_real_persian_and_english() -> None:
    # Persian half-spaces (ZWNJ) and ordinary prose must never be flagged.
    assert _looks_garbled("می‌کنیم وappen‌(crate) و نیم‌فاصله درست") is False
    assert _looks_garbled("Normal English answer, nothing hidden.") is False
    assert _looks_garbled("ok") is False
    # Private-use and zero-width glyph clusters are garbage.
    assert _looks_garbled("\ue000" * 40) is True
    assert _looks_garbled("\uf000" * 30) is True
    assert _looks_garbled("\u200d" * 40) is True


@pytest.mark.asyncio
async def test_garbled_glyph_response_falls_back_to_verified_model() -> None:
    async def garbled_handler(request: httpx.Request) -> httpx.Response:
        # Non-empty but unreadable: zero-width joiners and private-use glyphs.
        return httpx.Response(200, json=_completion("‍" * 40 + "\ue000" * 40))

    async def good_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion("پاسخ سالم از مدل جایگزین"))

    router = ModelRouter(
        _settings(_config("first", priority=1), _config("second", priority=2))
    )
    router.providers["first"].transport = httpx.MockTransport(garbled_handler)
    router.providers["second"].transport = httpx.MockTransport(good_handler)

    result = await router.run(
        GatewayRequest(messages=[ChatMessage("user", "سلام")], language="fa")
    )
    assert result.provider_id == "second"
    assert result.text == "پاسخ سالم از مدل جایگزین"
    assert result.fallback_used is True


@pytest.mark.asyncio
async def test_rate_limit_cools_down_and_falls_back() -> None:
    async def limited(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"retry-after": "30"})

    async def good(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion("from second"))

    router = ModelRouter(
        _settings(_config("first", priority=1), _config("second", priority=2))
    )
    router.providers["first"].transport = httpx.MockTransport(limited)
    router.providers["second"].transport = httpx.MockTransport(good)

    result = await router.run(
        GatewayRequest(messages=[ChatMessage("user", "hi")], stream=False)
    )
    assert result.provider_id == "second"
    first_route = router.routes["first::test-model"]
    assert router._circuits[first_route.route_key].state == "COOLDOWN"
    assert "first::test-model" not in [
        route.route_key for route in router.candidates("chat")
    ]


@pytest.mark.asyncio
async def test_not_found_model_triggers_catalog_refresh_and_fallback() -> None:
    catalog_requests = 0

    async def stale(request: httpx.Request) -> httpx.Response:
        nonlocal catalog_requests
        if request.url.path.endswith("/models"):
            catalog_requests += 1
            return httpx.Response(200, json={"data": [{"id": "test-model"}]})
        return httpx.Response(404, text="model not found")

    async def good(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion("fallback after 404"))

    router = ModelRouter(
        _settings(_config("first", priority=1), _config("second", priority=2))
    )
    router.providers["first"].transport = httpx.MockTransport(stale)
    router.providers["second"].transport = httpx.MockTransport(good)

    result = await router.run(
        GatewayRequest(messages=[ChatMessage("user", "hi")], stream=False)
    )
    assert result.provider_id == "second"
    assert result.text == "fallback after 404"
    assert catalog_requests == 1
    assert "404" in (router._usage["first::test-model"].snapshot()["last_error"] or "")
    assert router._health["first::test-model"]["catalog_verified"] is True


@pytest.mark.asyncio
async def test_authentication_failure_is_surfaced_but_verified_fallback_answers() -> None:
    async def denied(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401)

    async def good(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion("verified fallback"))

    router = ModelRouter(
        _settings(_config("first", priority=1), _config("second", priority=2))
    )
    router.providers["first"].transport = httpx.MockTransport(denied)
    router.providers["second"].transport = httpx.MockTransport(good)
    events: list[tuple[str, dict[str, Any]]] = []

    async def on_event(event_type: str, message: str, data: dict[str, Any]) -> None:
        events.append((event_type, data))

    result = await router.run(
        GatewayRequest(messages=[ChatMessage("user", "hi")]), on_event=on_event
    )
    assert result.provider_id == "second"
    assert result.fallback_used is True
    assert any(event == "provider_auth_failed" for event, _ in events)
    assert router._health["first::test-model"]["state"] == "AUTH_FAILED"


@pytest.mark.asyncio
async def test_all_authentication_failures_raise_auth_error() -> None:
    async def denied(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403)

    router = ModelRouter(_settings(_config("only"), provider_max_attempts=1))
    router.providers["only"].transport = httpx.MockTransport(denied)

    with pytest.raises(GatewayError) as error:
        await router.run(GatewayRequest(messages=[ChatMessage("user", "hi")]))
    assert error.value.kind == "auth"
    assert "احراز هویت" in error.value.message
    assert error.value.provider_id == "only"


@pytest.mark.asyncio
async def test_auth_failed_route_stays_excluded_after_circuit_recovery() -> None:
    async def denied(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403)

    async def good(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion("پاسخ سالم"))

    router = ModelRouter(
        _settings(_config("first", priority=1), _config("second", priority=2))
    )
    router.providers["first"].transport = httpx.MockTransport(denied)
    router.providers["second"].transport = httpx.MockTransport(good)

    first = await router.run(
        GatewayRequest(messages=[ChatMessage("user", "سلام")], language="fa")
    )
    assert first.provider_id == "second"

    first_key = "first::test-model"
    # Simulate the circuit recovering after its cooldown. A confirmed auth
    # failure is stronger evidence than the circuit timer and must persist.
    router._circuits[first_key].record_success()
    assert router._circuits[first_key].can_attempt() is True
    assert first_key not in [route.route_key for route in router.candidates("chat")]

    # Even if the upstream key were repaired, automatic routing must not
    # retry it before an explicit verification clears AUTH_FAILED.
    router.providers["first"].transport = httpx.MockTransport(good)
    second = await router.run(
        GatewayRequest(messages=[ChatMessage("user", "سلام")], language="fa")
    )
    assert second.provider_id == "second"
    assert router._health[first_key]["state"] == "AUTH_FAILED"


@pytest.mark.asyncio
async def test_all_auth_blocked_routes_raise_auth_error_without_request() -> None:
    async def denied(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401)

    router = ModelRouter(_settings(_config("only"), provider_max_attempts=1))
    router.providers["only"].transport = httpx.MockTransport(denied)
    with pytest.raises(GatewayError) as first:
        await router.run(GatewayRequest(messages=[ChatMessage("user", "hi")]))
    assert first.value.kind == "auth"

    router._circuits["only::test-model"].record_success()
    with pytest.raises(GatewayError) as second:
        await router.run(GatewayRequest(messages=[ChatMessage("user", "hi")]))
    assert second.value.kind == "auth"
    assert second.value.attempts == 0


@pytest.mark.asyncio
async def test_explicit_verification_clears_auth_failed_state() -> None:
    async def denied(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403)

    async def healthy(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "test-model"}]})
        return httpx.Response(200, json=_completion("XGPT-READY"))

    router = ModelRouter(_settings(_config("only"), provider_max_attempts=1))
    router.providers["only"].transport = httpx.MockTransport(denied)
    with pytest.raises(GatewayError):
        await router.run(GatewayRequest(messages=[ChatMessage("user", "hi")]))

    key = "only::test-model"
    assert router._health[key]["state"] == "AUTH_FAILED"
    assert key not in [route.route_key for route in router.candidates("chat")]

    router.providers["only"].transport = httpx.MockTransport(healthy)
    verified = await router.verify_route(key, deep=True)
    assert verified is not None
    assert router._health[key]["state"] == "AVAILABLE"
    assert key in [route.route_key for route in router.candidates("chat")]


def test_real_tool_execution_marks_capability_without_advertising() -> None:
    router = ModelRouter(_settings(_config()))
    route = router.routes["fake::test-model"]
    assert route.descriptor.verified.get("tools") is not True

    assert router.record_execution_capability("fake", "test-model", "tools") is True
    assert route.descriptor.verified["tools"] is True
    assert router.record_execution_capability("missing", "model", "tools") is False


@pytest.mark.asyncio
async def test_tool_probe_rejects_wrong_ping_arguments() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "test-model"}]})
        body = json.loads(request.content)
        if any("ping tool" in str(item.get("content", "")) for item in body["messages"]):
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-tools",
                    "model": "test-model",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_wrong",
                                        "type": "function",
                                        "function": {
                                            "name": "ping",
                                            "arguments": '{"value":2}',
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"total_tokens": 12},
                },
            )
        return httpx.Response(200, json=_completion("ready"))

    router = ModelRouter(_settings(_config()))
    router.providers["fake"].transport = httpx.MockTransport(handler)
    route = router.routes["fake::test-model"]
    results = await router.probe_capabilities(route)
    assert results["tools"] is False
    assert route.descriptor.verified["tools"] is False


@pytest.mark.asyncio
async def test_probe_suite_rate_limit_keeps_earlier_capability_evidence() -> None:
    calls: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        prompt = str(body["messages"][-1].get("content", ""))
        calls.append(prompt)
        if "فقط بنویس" in prompt:
            return httpx.Response(429, headers={"retry-after": "60"})
        return httpx.Response(200, json=_completion("XGPT-READY"))

    router = ModelRouter(_settings(_config()))
    router.providers["fake"].transport = httpx.MockTransport(handler)
    route = router.routes["fake::test-model"]
    route.descriptor.verified.update(
        {"inference": True, "persian": True, "json": True, "code": True, "tools": True}
    )

    results = await router.probe_capabilities(route)

    # The 429 stops the remaining probes instead of burning the free-model cap.
    assert len(calls) == 2
    assert "Return only a JSON object" not in " ".join(calls)
    assert results["inference"] is True
    assert results["persian"] is True
    assert "json" not in results
    assert route.descriptor.verified["persian"] is True
    assert route.descriptor.verified["json"] is True


@pytest.mark.asyncio
async def test_live_probe_caps_per_provider_and_defers_the_rest_without_requests() -> None:
    completions: dict[str, int] = {"alpha": 0, "beta": 0}

    def make_handler(provider_id: str):
        async def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "GET" and request.url.path.endswith("/models"):
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {"id": f"{provider_id}-free-{index}", "isFree": True}
                            for index in range(9)
                        ]
                    },
                )
            completions[provider_id] += 1
            return httpx.Response(200, json=_completion("XGPT-READY"))

        return handler

    router = ModelRouter(_settings(_config("alpha"), _config("beta")))
    for provider_id in ("alpha", "beta"):
        router.providers[provider_id].transport = httpx.MockTransport(
            make_handler(provider_id)
        )
    await router.refresh_catalog(["alpha", "beta"])
    # Multi-model routes use their own adapter instance, so the mock must be
    # attached there too (that is the adapter the live probe really calls).
    for route in router.routes.values():
        route.adapter.transport = httpx.MockTransport(make_handler(route.provider_id))

    report = await router.live_models()

    # 9 free routes per provider exist, but only the 6 strongest are probed per
    # provider. The cap is per provider, not global: both providers are probed.
    assert report["checked"] == 12
    assert completions == {"alpha": 6, "beta": 6}
    assert report["responsive_count"] == 12
    assert report["excluded"]["deferred_probe_budget"] == 6
    assert len(report["deferred"]) == 6
    assert {item["provider_id"] for item in report["deferred"]} == {"alpha", "beta"}
    assert all(item["failure_kind"] == "probe_budget" for item in report["deferred"])
    assert all(item["ping_kind"] == "skipped" for item in report["deferred"])


@pytest.mark.asyncio
async def test_provider_429_stops_remaining_completion_probes_in_the_run() -> None:
    completions = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal completions
        if request.method == "GET" and request.url.path.endswith("/models"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": f"free-{index}", "isFree": True} for index in range(10)
                    ]
                },
            )
        completions += 1
        return httpx.Response(429, headers={"retry-after": "30"})

    transport = httpx.MockTransport(handler)
    router = ModelRouter(_settings(_config("limited")))
    router.providers["limited"].transport = transport
    await router.refresh_catalog(["limited"])
    for route in router.routes.values():
        if route.provider_id == "limited":
            route.adapter.transport = transport

    report = await router.live_models()

    # At most the concurrency window (4) may reach the network; once a 429 is
    # observed, every remaining probe of that provider must short-circuit
    # instead of burning the same exhausted quota.
    assert 1 <= completions <= 4
    assert completions < 6
    assert report["checked"] == 6
    assert report["responsive_count"] == 0
    skipped = [item for item in report["rejected"] if item["ping_kind"] == "skipped"]
    attempted = [
        item for item in report["rejected"] if item["ping_kind"] == "completion"
    ]
    assert len(attempted) == completions
    assert len(skipped) == 6 - completions
    assert len(skipped) >= 2
    assert all(item["failure_kind"] == "rate_limited" for item in skipped)
    assert all(item["failure_kind"] == "rate_limited" for item in attempted)


async def test_stale_catalog_404_continues_to_next_free_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(
                200, json={"data": [{"id": "stale"}, {"id": "good"}]}
            )
        body = json.loads(request.content)
        if body.get("model") == "stale":
            return httpx.Response(404)
        return httpx.Response(200, json=_completion("fallback-ok"))

    stale = replace(_config("stale", "stale"), priority=10)
    backup = replace(_config("backup", "good"), priority=20)
    router = ModelRouter(
        _settings(stale, backup, provider_max_attempts=1)
    )
    router.providers["stale"].transport = httpx.MockTransport(handler)
    router.providers["backup"].transport = httpx.MockTransport(handler)

    refreshed: list[list[str] | None] = []

    async def refresh(ids: list[str] | None = None) -> dict[str, Any]:
        refreshed.append(ids)
        return {}

    monkeypatch.setattr(router, "refresh_catalog", refresh)
    monkeypatch.setattr(
        router,
        "candidates",
        lambda *args, **kwargs: [
            router.routes["stale::stale"],
            router.routes["backup::good"],
        ],
    )

    result = await router.run(
        GatewayRequest(messages=[ChatMessage("user", "hi")])
    )
    assert result.route_key == "backup::good"
    assert result.text == "fallback-ok"
    assert refreshed == [["stale"]]


@pytest.mark.asyncio
async def test_circuit_breaker_opens_after_threshold() -> None:
    async def broken(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    router = ModelRouter(
        _settings(_config(), circuit_failure_threshold=2, provider_max_attempts=2)
    )
    router.providers["fake"].transport = httpx.MockTransport(broken)
    with pytest.raises(GatewayError):
        await router.run(GatewayRequest(messages=[ChatMessage("user", "hi")]))
    circuit = router._circuits["fake::test-model"]
    assert circuit.state == "OPEN"
    assert router.candidates("chat") == []


@pytest.mark.asyncio
async def test_tool_call_stream_is_reassembled_and_preserved() -> None:
    chunks = [
        {
            "id": "chatcmpl-tool",
            "model": "test-model",
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call_abc",
                                "type": "function",
                                "function": {"name": "ping", "arguments": ""},
                            }
                        ]
                    },
                }
            ],
        },
        {
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "function": {"arguments": '{"value":'},
                            }
                        ]
                    },
                }
            ]
        },
        {
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "tool_calls": [
                            {"index": 0, "function": {"arguments": "1}"}}
                        ]
                    },
                    "finish_reason": "tool_calls",
                }
            ]
        },
    ]
    body = "".join(
        f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n" for chunk in chunks
    ) + "data: [DONE]\n\n"

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=body.encode()
        )

    router = ModelRouter(_settings(_config()))
    router.providers["fake"].transport = httpx.MockTransport(handler)
    result = await router.run(
        GatewayRequest(
            messages=[ChatMessage("user", "call ping")],
            tools=[
                {
                    "type": "function",
                    "function": {
                        "name": "ping",
                        "parameters": {"type": "object", "properties": {}},
                    },
                }
            ],
            stream=True,
        ),
        on_delta=lambda text: None,
    )
    assert result.tool_calls
    call = result.tool_calls[0]
    assert call["id"] == "call_abc"
    assert call["function"]["name"] == "ping"
    assert json.loads(call["function"]["arguments"]) == {"value": 1}
    assert result.finish_reason == "tool_calls"


@pytest.mark.asyncio
async def test_sse_stream_emits_deltas_and_usage() -> None:
    chunks = [
        {
            "id": "chatcmpl-stream",
            "model": "test-model",
            "choices": [{"index": 0, "delta": {"content": "سلام "}}],
        },
        {
            "choices": [{"index": 0, "delta": {"content": "دنیا"}}],
        },
        {
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            "usage": {"total_tokens": 9},
        },
    ]
    body = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)
    body += "data: [DONE]\n\n"

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=body.encode()
        )

    router = ModelRouter(_settings(_config()))
    router.providers["fake"].transport = httpx.MockTransport(handler)
    deltas: list[str] = []
    result = await router.run(
        GatewayRequest(messages=[ChatMessage("user", "سلام")], stream=True),
        on_delta=deltas.append,
    )
    assert "".join(deltas) == "سلام دنیا"
    assert result.text == "سلام دنیا"
    assert result.usage["total_tokens"] == 9


@pytest.mark.asyncio
async def test_all_candidates_failing_returns_safe_error_without_secrets() -> None:
    secret = "sk-super-secret-value-98765"

    async def broken(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text=secret)

    router = ModelRouter(
        _settings(_config(api_key_env=""), provider_max_attempts=1)
    )
    router.providers["fake"].transport = httpx.MockTransport(broken)
    with pytest.raises(GatewayError) as error:
        await router.run(GatewayRequest(messages=[ChatMessage("user", "hi")]))
    assert secret not in str(error.value)
    assert "HTTP 500" in str(error.value)


# -------------------------------------------------------------------- redaction


def test_secrets_are_redacted_before_leaving_the_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("XGPT_GATEWAY_TEST_KEY", "super-secret-env-value")
    text = (
        "Authorization: Bearer abc123token\n"
        "api_key=plain-secret\n"
        "token: ghp_abcdefghijklmnopqrstuvwxyz0123456789\n"
        "value super-secret-env-value\n"
        "-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----"
    )
    cleaned = redact_secrets(text)
    for secret in (
        "abc123token",
        "plain-secret",
        "ghp_abcdefghijklmnopqrstuvwxyz0123456789",
        "super-secret-env-value",
        "MIIE",
    ):
        assert secret not in cleaned
    assert sanitize_for_model(text) == cleaned


def test_redaction_covers_groq_and_quoted_provider_json() -> None:
    from xgpt_os.security import redact_secrets

    text = (
        '{"id":"groq","api_key":"gsk_FAKEFAKEFAKEFAKEFAKEFAKEFAKE1234"}\n'
        'gsk_FAKEFAKEFAKEFAKEFAKEFAKEFAKE1234\n'
        'token: "quoted-secret-value-123"\n'
    )
    cleaned = redact_secrets(text)
    assert "gsk_FAKEFAKEFAKEFAKEFAKEFAKEFAKE1234" not in cleaned
    assert "quoted-secret-value-123" not in cleaned
    assert "[REDACTED]" in cleaned


@pytest.mark.asyncio
async def test_hanging_route_is_tried_once_before_fallback() -> None:
    """A connect/TLS stall must not be retried three times on the same route.

    Measured on a real device: a dead gateway cost 45s (3 x 15s connect
    timeout) before the first fallback, which the owner experiences as the
    assistant hanging.
    """
    calls = {"first": 0}

    async def hanging(request: httpx.Request) -> httpx.Response:
        calls["first"] += 1
        raise httpx.ConnectTimeout("connect timed out", request=request)

    async def good(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion("پاسخ سالم"))

    router = ModelRouter(
        _settings(_config("first", priority=1), _config("second", priority=2))
    )
    router.providers["first"].transport = httpx.MockTransport(hanging)
    router.providers["second"].transport = httpx.MockTransport(good)

    result = await router.run(GatewayRequest(messages=[ChatMessage("user", "hi")]))
    assert result.provider_id == "second"
    assert result.fallback_used is True
    assert calls["first"] == 1
