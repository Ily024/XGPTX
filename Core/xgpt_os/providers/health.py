"""Per-model health, circuit breaking, cooldown and usage accounting."""

from __future__ import annotations

import random
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from xgpt_os.providers.base import ProviderFailure


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(slots=True)
class CircuitBreaker:
    failure_threshold: int = 3
    recovery_seconds: float = 30.0
    failures: int = 0
    opened_at: float | None = None
    cooldown_until: float = 0.0
    last_error: str | None = None
    last_failure_at: str | None = None
    last_success_at: str | None = None
    total_failures: int = 0
    total_successes: int = 0

    def can_attempt(self, now: float | None = None) -> bool:
        current = time.monotonic() if now is None else now
        if self.cooldown_until > current:
            return False
        if self.opened_at is None:
            return True
        return current - self.opened_at >= self.recovery_seconds

    def record_success(self) -> None:
        self.failures = 0
        self.opened_at = None
        self.last_error = None
        self.last_success_at = _now_iso()
        self.total_successes += 1

    def record_failure(self, reason: str) -> None:
        self.failures += 1
        self.total_failures += 1
        self.last_error = reason[:300]
        self.last_failure_at = _now_iso()
        if self.failures >= self.failure_threshold:
            self.opened_at = time.monotonic()

    def record_rate_limit(self, retry_after: float | None, base_cooldown: float) -> None:
        delay = max(retry_after or 0.0, base_cooldown)
        self.cooldown_until = max(self.cooldown_until, time.monotonic() + delay)
        self.last_error = "Rate limited by provider"

    @property
    def state(self) -> str:
        current = time.monotonic()
        if self.cooldown_until > current:
            return "COOLDOWN"
        if self.opened_at is not None and current - self.opened_at < self.recovery_seconds:
            return "OPEN"
        if self.opened_at is not None:
            return "HALF_OPEN"
        return "CLOSED"

    def snapshot(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "failures": self.failures,
            "total_failures": self.total_failures,
            "total_successes": self.total_successes,
            "last_error": self.last_error,
            "last_failure_at": self.last_failure_at,
            "last_success_at": self.last_success_at,
            "cooldown_remaining_seconds": max(
                0.0, round(self.cooldown_until - time.monotonic(), 2)
            ),
            "recovery_remaining_seconds": (
                max(0.0, round(self.opened_at + self.recovery_seconds - time.monotonic(), 2))
                if self.opened_at is not None
                else 0.0
            ),
        }


@dataclass(slots=True)
class UsageStats:
    requests: int = 0
    successes: int = 0
    failures: int = 0
    total_tokens: int = 0
    total_latency_ms: int = 0
    last_latency_ms: int = 0
    ewma_latency_ms: float = 0.0
    last_error: str | None = None
    updated_at: str | None = None

    def record(
        self,
        *,
        success: bool,
        latency_ms: int,
        tokens: int = 0,
        error: str | None = None,
    ) -> None:
        self.requests += 1
        self.last_latency_ms = max(0, latency_ms)
        self.total_latency_ms += max(0, latency_ms)
        self.ewma_latency_ms = (
            float(self.last_latency_ms)
            if self.ewma_latency_ms <= 0
            else (self.ewma_latency_ms * 0.7) + (self.last_latency_ms * 0.3)
        )
        if success:
            self.successes += 1
            self.last_error = None
        else:
            self.failures += 1
            self.last_error = (error or "request failed")[:300]
        self.total_tokens += max(0, tokens)
        self.updated_at = _now_iso()

    def snapshot(self) -> dict[str, Any]:
        return {
            "requests": self.requests,
            "successes": self.successes,
            "failures": self.failures,
            "total_tokens": self.total_tokens,
            "average_latency_ms": (
                round(self.total_latency_ms / self.requests, 1) if self.requests else 0.0
            ),
            "ewma_latency_ms": round(self.ewma_latency_ms, 1),
            "last_latency_ms": self.last_latency_ms,
            "last_error": self.last_error,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_attempts: int = 3
    base_seconds: float = 0.5
    max_seconds: float = 8.0

    def delay(self, attempt: int) -> float:
        exponent = max(0, attempt - 1)
        raw = min(self.base_seconds * (2**exponent), self.max_seconds)
        # Small jitter avoids a thundering herd when several missions fall back
        # at the same time.  It never exceeds the configured ceiling.
        return min(raw * random.uniform(0.85, 1.15), self.max_seconds)


def normalize_failure(exc: BaseException, provider_id: str) -> ProviderFailure:
    if isinstance(exc, ProviderFailure):
        return exc
    return ProviderFailure(
        provider_id,
        "Provider request failed",
        retryable=False,
        kind="internal_error",
    )


def tokens_from_usage(usage: dict[str, Any] | None) -> int:
    if not isinstance(usage, dict):
        return 0
    try:
        return int(usage.get("total_tokens") or 0)
    except (TypeError, ValueError):
        return 0
