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
            and (not self.api_key_env or bool(self.api_key))
        )

    def public_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": self.name,
            "model": self.model,
            "tasks": list(self.tasks),
            "cost_class": self.cost_class,
            "cost_evidence_url": self.cost_evidence_url or None,
            "priority": self.priority,
            "configured": self.configured,
            "credential_configured": bool(self.api_key),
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


def validate_provider_url(value: str) -> str:
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Provider base_url must be an absolute http(s) URL")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Provider base_url must not contain userinfo, query, or fragment")
    if parsed.scheme != "https" and not _is_loopback_host(parsed.hostname):
        raise ValueError("Non-loopback model providers must use HTTPS")
    return value.rstrip("/")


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
    for item in values:
        if not isinstance(item, dict):
            raise ValueError("Each provider entry must be an object")
        provider_id = str(item.get("id", "")).strip()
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
            )
        )
    return tuple(providers)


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
    pairing_ttl_seconds: int = 10 * 60
    max_request_bytes: int = 1024 * 1024
    rate_limit_per_minute: int = 60
    provider_timeout_seconds: float = 90.0
    enable_termux_actions: bool = False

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
            allow_preview_origin=os.getenv("XGPT_ALLOW_PREVIEW_ORIGIN", "0").strip().lower()
            in {"1", "true", "yes"},
            enable_termux_actions=os.getenv("XGPT_ENABLE_TERMUX_ACTIONS", "0") == "1",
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
