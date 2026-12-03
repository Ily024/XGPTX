from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from xgpt_os.config import ProviderConfig, Settings
from xgpt_os.providers.openai_compatible import OpenAICompatibleProvider


class ModelRouter:
    """Provider-independent registry and bounded priority/fallback selection."""

    def __init__(self, settings: Settings):
        self.providers = {
            config.id: OpenAICompatibleProvider(config, settings.provider_timeout_seconds)
            for config in settings.provider_configs
        }
        self.configs: dict[str, ProviderConfig] = {
            config.id: config for config in settings.provider_configs
        }
        self._health: dict[str, dict[str, Any]] = {
            provider_id: {
                "state": "UNVERIFIED" if provider.configured else "NOT_CONFIGURED",
                "last_checked_at": None,
                "last_successful_request_at": None,
                "last_successful_check_at": None,
                "catalog_verified": False,
                "failure_reason": None,
            }
            for provider_id, provider in self.providers.items()
        }

    def list_models(self) -> list[dict[str, Any]]:
        return [
            {
                **self.configs[provider_id].public_dict(),
                **self._health[provider_id],
                "cost_verified": False,
            }
            for provider_id in sorted(
                self.providers,
                key=lambda key: (self.configs[key].priority, key),
            )
        ]

    def candidates(self, task_kind: str) -> list[OpenAICompatibleProvider]:
        ids = sorted(
            (
                provider_id
                for provider_id, config in self.configs.items()
                if config.enabled and config.configured and task_kind in config.tasks
            ),
            key=lambda key: (self.configs[key].priority, key),
        )
        return [self.providers[provider_id] for provider_id in ids]

    async def verify(self, provider_id: str) -> dict[str, Any] | None:
        provider = self.providers.get(provider_id)
        if provider is None:
            return None
        now = datetime.now(UTC).isoformat()
        success, failure_reason = await provider.probe()
        status = self._health[provider_id]
        status["last_checked_at"] = now
        status["failure_reason"] = failure_reason
        status["catalog_verified"] = success
        if not provider.configured:
            status["state"] = "NOT_CONFIGURED"
        elif success:
            status["state"] = "AVAILABLE" if status["last_successful_request_at"] else "UNVERIFIED"
        else:
            status["state"] = "DEGRADED"
        if success:
            status["last_successful_check_at"] = now
        return next(model for model in self.list_models() if model["id"] == provider_id)

    def record_request(self, provider_id: str, success: bool, reason: str | None = None) -> None:
        status = self._health.get(provider_id)
        if status is None:
            return
        now = datetime.now(UTC).isoformat()
        status["last_checked_at"] = now
        status["failure_reason"] = reason
        status["state"] = "AVAILABLE" if success else "DEGRADED"
        if success:
            status["last_successful_request_at"] = now

    def aggregate_state(self) -> str:
        if not self.providers or not any(config.configured for config in self.configs.values()):
            return "NOT_CONFIGURED"
        states = [item["state"] for item in self._health.values()]
        if "AVAILABLE" in states:
            return "AVAILABLE"
        if "DEGRADED" in states:
            return "DEGRADED"
        return "UNVERIFIED"
