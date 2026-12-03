from __future__ import annotations

import ipaddress
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

TaskKind = Literal["chat", "analysis", "code", "vision", "voice"]
CostClass = Literal["free", "paid", "unknown"]


@dataclass(frozen=True, slots=True)
class ProviderConfig:
    id: str
    name: str
    base_url: str
    model: str
    api_key_env: str = ""
    tasks: tuple[TaskKind, ...] = ("chat", "analysis")
    cost_class: CostClass = "unknown"
    cost_evidence_url: str = ""
    priority: int = 100
    enabled: bool = True
    # A gateway (such as Kilo) can expose many models.  ``models`` is an
    # optional seed list; live free models are added by catalog discovery.
    models: tuple[str, ...] = ()
    # Some gateways serve free models without a key while paid models require
    # one.  A key remains optional only when the operator explicitly opts in.
    key_optional: bool = False
    catalog_discovery: bool = True

    @property
    def api_key(self) -> str | None:
        if not self.api_key_env:
            return None
        return os.environ.get(self.api_key_env) or None

    @property
    def configured(self) -> bool:
        return (
            self.enabled
            and bool(self.base_url and self.model)
            and (not self.api_key_env or self.key_optional or bool(self.api_key))
        )

    def public_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": self.name,
            "model": self.model,
            "models": list(self.models),
            "api_key_env": self.api_key_env,
            "tasks": list(self.tasks),
            "cost_class": self.cost_class,
            "cost_evidence_url": self.cost_evidence_url or None,
            "priority": self.priority,
            "configured": self.configured,
            "credential_configured": bool(self.api_key),
            "key_optional": self.key_optional,
            "catalog_discovery": self.catalog_discovery,
        }


def _is_loopback_host(host: str | None) -> bool:
    if not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _is_termux_host() -> bool:
    """Detect the Termux host environment this Runtime runs inside."""
    if os.getenv("TERMUX_VERSION") or os.getenv("TERMUX_APP_PID"):
        return True
    prefix = os.getenv("PREFIX", "")
    return "/com.termux/" in prefix or "/data/data/com.termux/" in prefix


def validate_provider_url(value: str) -> str:
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Provider base_url must be an absolute http(s) URL")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Provider base_url must not contain userinfo, query, or fragment")
    if parsed.scheme != "https" and not _is_loopback_host(parsed.hostname):
        raise ValueError("Non-loopback model providers must use HTTPS")
    return value.rstrip("/")


def _retired_provider_signatures() -> tuple[frozenset[str], frozenset[str]]:
    """Ids and base URLs of upstream-retired providers, from one source of truth."""

    from xgpt_os.providers.discovery import KNOWN_SOURCES, RETIRED_BASE_URLS

    return (
        frozenset(source.id for source in KNOWN_SOURCES if source.retired),
        RETIRED_BASE_URLS
        | frozenset(source.base_url for source in KNOWN_SOURCES if source.retired),
    )


def _load_providers(raw: str) -> tuple[ProviderConfig, ...]:
    if not raw.strip():
        return ()
    try:
        values = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("XGPT_PROVIDERS_JSON must be valid JSON") from exc
    if not isinstance(values, list) or len(values) > 16:
        raise ValueError("XGPT_PROVIDERS_JSON must be an array of at most 16 providers")

    providers: list[ProviderConfig] = []
    seen: set[str] = set()
    retired_ids, retired_urls = _retired_provider_signatures()
    for item in values:
        if not isinstance(item, dict):
            raise ValueError("Each provider entry must be an object")
        provider_id = str(item.get("id", "")).strip()
        base_url = str(item.get("base_url", "")).strip().rstrip("/")
        # A stale .env entry must not resurrect a service retired upstream.
        # The operator's file is preserved; only runtime activation is skipped.
        if provider_id in retired_ids or base_url in retired_urls:
            continue
        if not provider_id or len(provider_id) > 64 or provider_id in seen:
            raise ValueError("Provider IDs must be unique and 1–64 characters")
        seen.add(provider_id)
        task_values = item.get("tasks", ["chat", "analysis"])
        if not isinstance(task_values, list) or not task_values:
            raise ValueError(f"Provider {provider_id} must define at least one task")
        allowed_tasks = {"chat", "analysis", "code", "vision", "voice"}
        if any(task not in allowed_tasks for task in task_values):
            raise ValueError(f"Provider {provider_id} has an unsupported task capability")
        cost_class = item.get("cost_class", "unknown")
        if cost_class not in {"free", "paid", "unknown"}:
            raise ValueError(f"Provider {provider_id} has an invalid cost_class")
        api_key_env = str(item.get("api_key_env", "")).strip()
        if api_key_env and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", api_key_env):
            raise ValueError(f"Provider {provider_id} has an invalid api_key_env name")
        enabled = item.get("enabled", True)
        if not isinstance(enabled, bool):
            raise ValueError(f"Provider {provider_id} enabled must be a boolean")
        models_raw = item.get("models", [])
        if not isinstance(models_raw, list) or len(models_raw) > 200:
            raise ValueError(f"Provider {provider_id} models must be an array of at most 200")
        models = tuple(
            str(value).strip()[:200] for value in models_raw if str(value).strip()
        )
        key_optional = item.get("key_optional", False)
        if not isinstance(key_optional, bool):
            raise ValueError(f"Provider {provider_id} key_optional must be a boolean")
        catalog_discovery = item.get("catalog_discovery", True)
        if not isinstance(catalog_discovery, bool):
            raise ValueError(f"Provider {provider_id} catalog_discovery must be a boolean")
        providers.append(
            ProviderConfig(
                id=provider_id,
                name=str(item.get("name", provider_id))[:100],
                base_url=validate_provider_url(str(item.get("base_url", ""))),
                model=str(item.get("model", "")).strip()[:200],
                api_key_env=api_key_env,
                tasks=tuple(task_values),  # type: ignore[arg-type]
                cost_class=cost_class,  # type: ignore[arg-type]
                cost_evidence_url=str(item.get("cost_evidence_url", ""))[:500],
                priority=max(0, min(int(item.get("priority", 100)), 10000)),
                enabled=enabled,
                models=models,
                key_optional=key_optional,
                catalog_discovery=catalog_discovery,
            )
        )
    return tuple(providers)


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number") from exc


@dataclass(frozen=True, slots=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 41813
    data_dir: Path = field(default_factory=lambda: Path.home() / ".local/share/xgpt-os")
    environment: str = "production"
    provider_configs: tuple[ProviderConfig, ...] = ()
    trusted_origins: tuple[str, ...] = ()
    allow_preview_origin: bool = False
    session_ttl_seconds: int = 8 * 60 * 60
    pairing_ttl_seconds: int = 30 * 60
    max_request_bytes: int = 1024 * 1024
    rate_limit_per_minute: int = 60
    provider_timeout_seconds: float = 90.0
    provider_max_attempts: int = 3
    provider_retry_base_seconds: float = 0.5
    provider_retry_max_seconds: float = 8.0
    circuit_failure_threshold: int = 3
    circuit_recovery_seconds: float = 30.0
    rate_limit_cooldown_seconds: float = 60.0
    catalog_refresh_on_start: bool = True
    # Device capability probing on startup is an enhancement, never a
    # correctness gate. It costs a real Termux/Shizuku probe (seconds) on every
    # app start, so tests and CI turn it off explicitly.
    startup_capability_probe: bool = True
    enable_termux_actions: bool = False
    enable_shell_exec: bool = False
    self_audit_interval_seconds: int = 900

    @property
    def shell_workspace(self) -> Path:
        return self.data_dir / "shell-workspace"

    def __post_init__(self) -> None:
        if self.host != "localhost" and not _is_loopback_host(self.host):
            raise ValueError("XGPT_HOST must be a loopback address; public binding is disabled")
        if not 1 <= self.port <= 65535:
            raise ValueError("XGPT_PORT must be between 1 and 65535")
        if self.session_ttl_seconds < 60 or self.session_ttl_seconds > 7 * 24 * 60 * 60:
            raise ValueError("Session lifetime must be between one minute and seven days")
        if self.pairing_ttl_seconds < 30 or self.pairing_ttl_seconds > 60 * 60:
            raise ValueError("Pairing lifetime must be between 30 seconds and one hour")
        if self.max_request_bytes < 256 or self.max_request_bytes > 16 * 1024 * 1024:
            raise ValueError("Request size limit must be between 256 bytes and 16 MiB")
        if self.rate_limit_per_minute < 1 or self.rate_limit_per_minute > 100_000:
            raise ValueError("Rate limit must be between 1 and 100,000 requests per minute")
        if self.provider_timeout_seconds <= 0 or self.provider_timeout_seconds > 600:
            raise ValueError("Provider timeout must be greater than 0 and at most 600 seconds")
        if not 1 <= self.provider_max_attempts <= 8:
            raise ValueError("Provider max attempts must be between 1 and 8")
        if not 0.05 <= self.provider_retry_base_seconds <= 30:
            raise ValueError("Provider retry base must be between 0.05 and 30 seconds")
        if not self.provider_retry_base_seconds <= self.provider_retry_max_seconds <= 120:
            raise ValueError("Provider retry max must be at least the base and at most 120 seconds")
        if not 1 <= self.circuit_failure_threshold <= 20:
            raise ValueError("Circuit failure threshold must be between 1 and 20")
        if not 1 <= self.circuit_recovery_seconds <= 3600:
            raise ValueError("Circuit recovery must be between 1 and 3600 seconds")
        if not 1 <= self.rate_limit_cooldown_seconds <= 3600:
            raise ValueError("Rate-limit cooldown must be between 1 and 3600 seconds")
        if not 60 <= self.self_audit_interval_seconds <= 86400:
            raise ValueError("Self-audit interval must be between one minute and one day")
        if not isinstance(self.data_dir, Path):
            object.__setattr__(self, "data_dir", Path(self.data_dir))
        for origin in self.trusted_origins:
            parsed = urlsplit(origin)
            try:
                _ = parsed.port
            except ValueError as exc:
                raise ValueError("Trusted origins must contain a valid port") from exc
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.path
                or parsed.query
                or parsed.fragment
                or (parsed.scheme == "http" and not _is_loopback_host(parsed.hostname))
            ):
                raise ValueError("Trusted origins must be exact HTTPS or loopback HTTP origins")

    @classmethod
    def from_env(cls) -> Settings:
        host = os.getenv("XGPT_HOST", "127.0.0.1").strip()
        if host != "localhost" and not _is_loopback_host(host):
            raise ValueError("XGPT_HOST must be a loopback address; public binding is disabled")
        try:
            port = int(os.getenv("XGPT_PORT", "41813"))
        except ValueError as exc:
            raise ValueError("XGPT_PORT must be an integer") from exc
        if not 1 <= port <= 65535:
            raise ValueError("XGPT_PORT must be between 1 and 65535")
        data_dir = Path(
            os.path.expandvars(
                os.path.expanduser(os.getenv("XGPT_DATA_DIR", "~/.local/share/xgpt-os"))
            )
        )
        origins = tuple(
            origin.strip().rstrip("/")
            for origin in os.getenv("XGPT_TRUSTED_ORIGINS", "").split(",")
            if origin.strip()
        )
        providers = _load_providers(os.getenv("XGPT_PROVIDERS_JSON", ""))
        if not providers:
            # v0.3.0: no explicit registry -> auto-discover from named credential
            # variables. Only variable *names* are stored in the config.
            from xgpt_os.providers.discovery import discover_providers

            providers = discover_providers(os.environ)
        # Kilo is a built-in gateway, not a replacement for the provider
        # abstraction. It is added only when the operator explicitly enables
        # free routing (or supplies a Kilo key); explicit providers are kept.
        from xgpt_os.providers.discovery import kilo_enabled, kilo_provider_config

        if kilo_enabled(os.environ) and not any(
            config.id == "kilo-gateway" for config in providers
        ):
            providers = (*providers, kilo_provider_config(os.environ))
        # Providers set up from the dashboard are additive and never override
        # an explicit or auto-discovered configuration with the same key name.
        from xgpt_os.providers.user_providers import configs as user_configs

        known_ids = {config.id for config in providers}
        known_envs = {config.api_key_env for config in providers if config.api_key_env}
        for config in user_configs(data_dir):
            if config.id in known_ids or config.api_key_env in known_envs:
                continue
            providers = (*providers, config)
            known_ids.add(config.id)
            known_envs.add(config.api_key_env)
        environment = os.getenv("XGPT_ENV", "production").strip().lower()
        if environment not in {"development", "production", "test"}:
            raise ValueError("XGPT_ENV must be development, production, or test")
        return cls(
            host=host,
            port=port,
            data_dir=data_dir,
            environment=environment,
            provider_configs=providers,
            trusted_origins=origins,
            allow_preview_origin=os.getenv("XGPT_ALLOW_PREVIEW_ORIGIN", "0") == "1",
            provider_max_attempts=_env_int("XGPT_PROVIDER_MAX_ATTEMPTS", 3),
            provider_retry_base_seconds=_env_float("XGPT_PROVIDER_RETRY_BASE", 0.5),
            provider_retry_max_seconds=_env_float("XGPT_PROVIDER_RETRY_MAX", 8.0),
            circuit_failure_threshold=_env_int("XGPT_CIRCUIT_FAILURE_THRESHOLD", 3),
            circuit_recovery_seconds=_env_float("XGPT_CIRCUIT_RECOVERY_SECONDS", 30.0),
            rate_limit_cooldown_seconds=_env_float("XGPT_RATE_LIMIT_COOLDOWN_SECONDS", 60.0),
            self_audit_interval_seconds=_env_int("XGPT_SELF_AUDIT_INTERVAL", 900),
            catalog_refresh_on_start=os.getenv("XGPT_CATALOG_REFRESH_ON_START", "1") == "1",
            startup_capability_probe=os.getenv("XGPT_STARTUP_CAPABILITY_PROBE", "1") == "1",
            enable_termux_actions=os.getenv("XGPT_ENABLE_TERMUX_ACTIONS", "0") == "1",
            enable_shell_exec=(
                os.getenv("XGPT_ENABLE_SHELL_EXEC", "1" if _is_termux_host() else "0")
                == "1"
            ),
        )

    @property
    def database_path(self) -> Path:
        return self.data_dir / "xgpt.sqlite3"

    @property
    def is_development(self) -> bool:
        return self.environment in {"development", "test"}


def default_origins(settings: Settings) -> set[str]:
    port = settings.port
    origins = {
        f"http://localhost:{port}",
        f"http://127.0.0.1:{port}",
        f"http://[::1]:{port}",
    }
    if settings.is_development:
        origins.update({"http://localhost:5173", "http://127.0.0.1:5173"})
    if settings.environment == "test":
        origins.add("http://testserver")
    origins.update(origin.rstrip("/") for origin in settings.trusted_origins)
    return origins
