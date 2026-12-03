"""Lightweight device-provider registry for XGPT.

Tracks the health of each independent access provider (native Termux, Termux:API,
Shizuku/rish) so that a failure in one does not silently disable the others and
so that a dropped bridge can be re-probed with backoff instead of being
declared dead forever.

This is *not* a new access path: every probe still goes through the existing
CapabilityRegistry / adapters. The registry only records state and drives
recovery scheduling.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Callable


@dataclass
class ProviderState:
    id: str
    name: str
    healthy: bool = False
    last_checked_at: float | None = None
    last_success_at: float | None = None
    consecutive_failures: int = 0
    backoff_until: float | None = None
    last_error: str | None = None
    # Wall-clock ISO companions: monotonic values are meaningless outside this
    # process, so the public snapshot must never expose them (D11).
    last_checked_iso: str | None = None
    last_success_iso: str | None = None
    backoff_until_iso: str | None = None


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


class DeviceProviderRegistry:
    """Tracks provider health and schedules re-probes with exponential backoff."""

    _MAX_BACKOFF = 300.0  # 5 minutes

    def __init__(self) -> None:
        self._providers: dict[str, ProviderState] = {}
        self._probes: dict[str, Callable[[], bool]] = {}

    def register(self, provider_id: str, name: str, probe: Callable[[], bool]) -> None:
        if provider_id in self._providers:
            return
        self._providers[provider_id] = ProviderState(id=provider_id, name=name)
        self._probes[provider_id] = probe

    def refresh(self, provider_id: str, *, force: bool = False) -> ProviderState:
        state = self._providers[provider_id]
        now = time.monotonic()
        if not force and state.backoff_until is not None and now < state.backoff_until:
            return state
        state.last_checked_at = now
        state.last_checked_iso = _now_iso()
        try:
            ok = bool(self._probes[provider_id]())
        except Exception as exc:  # noqa: BLE001 - probe failures must not crash
            ok = False
            state.last_error = str(exc)[:200]
        if ok:
            state.healthy = True
            state.last_success_at = now
            state.last_success_iso = _now_iso()
            state.consecutive_failures = 0
            state.backoff_until = None
            state.backoff_until_iso = None
            state.last_error = None
        else:
            state.healthy = False
            state.consecutive_failures += 1
            delay = min(self._MAX_BACKOFF, 2.0 ** min(state.consecutive_failures, 8))
            state.backoff_until = now + delay
            state.backoff_until_iso = (
                datetime.now(UTC) + timedelta(seconds=delay)
            ).isoformat()
        return state

    def refresh_all(self, *, force: bool = False) -> list[ProviderState]:
        return [self.refresh(pid, force=force) for pid in list(self._providers)]

    def get(self, provider_id: str) -> ProviderState | None:
        return self._providers.get(provider_id)

    def snapshot(self) -> list[dict[str, Any]]:
        return [
            {
                "id": s.id,
                "name": s.name,
                "healthy": s.healthy,
                "consecutive_failures": s.consecutive_failures,
                "last_checked_at": s.last_checked_iso,
                "last_success_at": s.last_success_iso,
                "backoff_until": s.backoff_until_iso,
                "last_error": s.last_error,
            }
            for s in self._providers.values()
        ]

    def healthy_ids(self) -> list[str]:
        return [pid for pid, s in self._providers.items() if s.healthy]
