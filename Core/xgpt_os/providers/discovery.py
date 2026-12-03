"""Secret-free, environment-based provider auto-discovery.

XGPT OS never writes an API key to ``.env``, Git, logs, or the browser.  This
module only checks whether a *named* environment variable has a non-empty
value and builds a :class:`~xgpt_os.config.ProviderConfig` that refers to that
variable by name.  The runtime later reads the actual secret from the process
environment through ``ProviderConfig.api_key``.

Explicit ``XGPT_PROVIDERS_JSON`` always wins.  Auto-discovery runs only when
that variable is empty, so advanced users keep full control.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from xgpt_os.config import ProviderConfig, validate_provider_url

TASKS = ("chat", "analysis", "code")


@dataclass(frozen=True, slots=True)
class ProviderSource:
    """A known credential variable and its OpenAI-compatible endpoint."""

    id: str
    name: str
    env_var: str
    base_url: str
    model: str
    model_env: str
    priority: int
    cost_class: str = "unknown"
    key_optional: bool = False
    enabled_env: str = ""
    retired: bool = False


KILO_BASE_URL = "https://ai-gateway.kilo.ai/api/v1"
KILO_MODEL_ENV = "XGPT_KILO_MODEL"
KILO_ENABLE_ENV = "XGPT_ENABLE_KILO_FREE"

# The GitHub Models service used both endpoints before its 2026-07-30
# retirement. Both are refused from explicit registries without deleting the
# operator's file.
RETIRED_BASE_URLS = frozenset(
    {
        "https://models.github.ai/inference",
        "https://models.inference.ai.azure.com",
    }
)

KILO_SOURCE = ProviderSource(
    id="kilo-gateway",
    name="Kilo AI Gateway",
    env_var="KILO_API_KEY",
    base_url=KILO_BASE_URL,
    model="kilo-auto/free",
    model_env=KILO_MODEL_ENV,
    priority=10,
    cost_class="free",
    key_optional=True,
    enabled_env=KILO_ENABLE_ENV,
)


def kilo_enabled(environ: Mapping[str, str] | None = None) -> bool:
    """Kilo free routing is opt-in; a real key also counts as consent."""

    env: Mapping[str, str] = os.environ if environ is None else environ
    return bool(env.get(KILO_ENABLE_ENV, "").strip() == "1" or env.get("KILO_API_KEY", "").strip())


def kilo_provider_config(environ: Mapping[str, str] | None = None) -> ProviderConfig:
    env: Mapping[str, str] = os.environ if environ is None else environ
    model = env.get(KILO_MODEL_ENV, "").strip() or KILO_SOURCE.model
    return ProviderConfig(
        id=KILO_SOURCE.id,
        name=KILO_SOURCE.name,
        base_url=KILO_SOURCE.base_url,
        model=model[:200],
        api_key_env=KILO_SOURCE.env_var,
        tasks=("chat", "analysis", "code"),
        cost_class="free",
        priority=KILO_SOURCE.priority,
        enabled=True,
        key_optional=True,
        catalog_discovery=True,
    )


KNOWN_SOURCES: tuple[ProviderSource, ...] = (
    KILO_SOURCE,
    ProviderSource(
        id="github-models-auto",
        name="GitHub Models (retired 2026-07-30)",
        env_var="GITHUB_TOKEN",
        base_url="https://models.github.ai/inference",
        model="gpt-4o-mini",
        model_env="XGPT_GITHUB_MODEL",
        priority=20,
        retired=True,
    ),
    ProviderSource(
        id="groq-auto",
        name="Groq (auto-discovered)",
        env_var="GROQ_API_KEY",
        base_url="https://api.groq.com/openai/v1",
        model="llama-3.3-70b-versatile",
        model_env="XGPT_GROQ_MODEL",
        priority=25,
    ),
    ProviderSource(
        id="openrouter-auto",
        name="OpenRouter Free",
        env_var="OPENROUTER_API_KEY",
        base_url="https://openrouter.ai/api/v1",
        model="meta-llama/llama-3.1-8b-instruct:free",
        model_env="XGPT_OPENROUTER_MODEL",
        priority=30,
        cost_class="free",
    ),
    ProviderSource(
        id="unorouter-auto",
        name="Unorouter Free",
        env_var="UNOROUTER_API_KEY",
        base_url="https://api.unorouter.com/v1",
        model="nemotron-3.5-lightning-30b-a3b:free",
        model_env="XGPT_UNOROUTER_MODEL",
        priority=32,
        cost_class="unknown",
    ),
    ProviderSource(
        id="openai-auto",
        name="OpenAI-compatible (auto-discovered)",
        env_var="OPENAI_API_KEY",
        base_url="https://api.openai.com/v1",
        model="gpt-4o-mini",
        model_env="XGPT_OPENAI_MODEL",
        priority=40,
        cost_class="paid",
    ),
    # Reachable where OpenAI/Groq/OpenRouter are refused by country policy.
    # Measured on-device: api.deepseek.com answers in under a second.
    ProviderSource(
        id="deepseek-auto",
        name="DeepSeek",
        env_var="DEEPSEEK_API_KEY",
        base_url="https://api.deepseek.com/v1",
        model="deepseek-chat",
        model_env="XGPT_DEEPSEEK_MODEL",
        priority=22,
        cost_class="unknown",
    ),
)

CUSTOM_BASE_ENV = "XGPT_CUSTOM_PROVIDER_BASE_URL"
CUSTOM_MODEL_ENV = "XGPT_CUSTOM_PROVIDER_MODEL"
CUSTOM_KEY_ENV = "XGPT_CUSTOM_PROVIDER_KEY_ENV"


def _configured(env: Mapping[str, str], name: str) -> bool:
    return bool(env.get(name, "").strip())


def discover_providers(environ: Mapping[str, str] | None = None) -> tuple[ProviderConfig, ...]:
    """Return configs for credentials that are actually present in ``environ``.

    No value is ever copied into the returned config; only the variable *name*
    is stored.  Invalid custom endpoints are ignored instead of crashing the
    runtime at start-up.
    """

    env: Mapping[str, str] = os.environ if environ is None else environ
    providers: list[ProviderConfig] = []
    seen: set[str] = set()

    for source in KNOWN_SOURCES:
        if source.retired:
            continue
        credential = _configured(env, source.env_var)
        gate_open = bool(source.enabled_env and env.get(source.enabled_env, "").strip() == "1")
        if source.id in seen or not (credential or gate_open):
            continue
        if source.id == KILO_SOURCE.id and not kilo_enabled(env):
            continue
        model = env.get(source.model_env, "").strip() or source.model
        seen.add(source.id)
        providers.append(
            ProviderConfig(
                id=source.id,
                name=source.name,
                base_url=source.base_url,
                model=model[:200],
                api_key_env=source.env_var,
                tasks=TASKS,  # type: ignore[arg-type]
                cost_class=source.cost_class,  # type: ignore[arg-type]
                priority=source.priority,
                enabled=True,
                key_optional=source.key_optional,
                catalog_discovery=True,
            )
        )

    base_url = env.get(CUSTOM_BASE_ENV, "").strip()
    model = env.get(CUSTOM_MODEL_ENV, "").strip()
    key_env = env.get(CUSTOM_KEY_ENV, "").strip()
    if base_url and model and (not key_env or _configured(env, key_env)):
        try:
            safe_url = validate_provider_url(base_url)
        except ValueError:
            safe_url = ""
        if safe_url:
            providers.append(
                ProviderConfig(
                    id="custom-auto",
                    name="Custom OpenAI-compatible (auto-discovered)",
                    base_url=safe_url,
                    model=model[:200],
                    api_key_env=key_env,
                    tasks=TASKS,  # type: ignore[arg-type]
                    cost_class="unknown",
                    priority=15,
                    enabled=True,
                )
            )

    return tuple(providers)


def discovery_report(environ: Mapping[str, str] | None = None) -> list[dict[str, object]]:
    """Status-only view for ``Xgpt provider detect`` (never includes secrets)."""

    env: Mapping[str, str] = os.environ if environ is None else environ
    detected = {config.api_key_env: config for config in discover_providers(env)}
    rows: list[dict[str, object]] = []
    for source in KNOWN_SOURCES:
        config = None if source.retired else detected.get(source.env_var)
        gate_open = bool(source.enabled_env and env.get(source.enabled_env, "").strip() == "1")
        rows.append(
            {
                "env_var": source.env_var,
                "present": (not source.retired)
                and (_configured(env, source.env_var) or gate_open),
                "enabled": bool(config),
                "key_optional": source.key_optional,
                "provider_id": config.id if config else None,
                "model": config.model if config else None,
                "retired": bool(source.retired),
                "status": "retired" if source.retired else ("active" if config else "idle"),
            }
        )
    custom = next((config for config in detected.values() if config.id == "custom-auto"), None)
    rows.append(
        {
            "env_var": f"{CUSTOM_BASE_ENV} + {CUSTOM_MODEL_ENV}",
            "present": custom is not None,
            "provider_id": custom.id if custom else None,
            "model": custom.model if custom else None,
        }
    )
    return rows
