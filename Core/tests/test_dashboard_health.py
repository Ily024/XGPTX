"""Regression tests for the section-level dashboard health agent."""

from __future__ import annotations

import time
from typing import Any

from xgpt_os.core.dashboard_health import (
    SECTION_LABELS,
    SECTION_SOURCES,
    SOURCE_REPAIRS,
)
from xgpt_os.core.diagnostics import REPAIRS

# Mirrors App.tsx NAV_ITEMS (order matters: the dashboard shows this order).
NAV_SECTIONS = [
    "assistant",
    "missions",
    "capabilities",
    "project",
    "gateway",
    "brain",
    "engineering",
    "terminal",
    "tools",
    "system",
    "settings",
]

STATUSES = {"PASS", "WARN", "FAIL", "UNKNOWN"}


def test_check_covers_every_nav_section_with_valid_evidence(app: Any) -> None:
    agent = app.state.dashboard_health
    report = agent.check()

    ids = [section["id"] for section in report["sections"]]
    assert ids == NAV_SECTIONS, "sections must mirror the dashboard navigation"
    assert tuple(SECTION_SOURCES) == tuple(NAV_SECTIONS)
    assert report["status"] in {"PASS", "WARN", "FAIL"}
    assert 0 <= report["score"] <= 100
    assert report["cache"] == "fresh"
    assert {item["id"] for item in report["repairs"]} == set(REPAIRS)

    for section in report["sections"]:
        assert section["status"] in STATUSES
        assert section["label"] == SECTION_LABELS[section["id"]]
        assert section["sources"], "every section needs at least one probe"
        for source in section["sources"]:
            assert source["status"] in STATUSES
            assert source["detail"], "probes must return human-readable evidence"
            if source["repair"]:
                assert source["repair"] in REPAIRS
                # A diagnostics-backed source may veto the default repair when
                # it cannot help (e.g. catalog.refresh vs a rejected key).
                assert source["repair"] == SOURCE_REPAIRS.get(source["id"]) or source[
                    "id"
                ] in {
                    "providers",
                }


def test_check_is_cached_for_cheap_repeated_calls(app: Any) -> None:
    agent = app.state.dashboard_health
    first = agent.check()
    second = agent.check()
    assert second["cache"] == "hit"
    assert second["sections"] == first["sections"]
    assert second["score"] == first["score"]


def test_crashed_probe_reports_fail_instead_of_raising(app: Any) -> None:
    agent = app.state.dashboard_health

    def boom(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("synthetic failure")

    app.state.mission_manager.list = boom  # type: ignore[union-attr]
    agent.invalidate()
    report = agent.check()
    missions = next(s for s in report["sections"] if s["id"] == "missions")
    assert missions["status"] == "FAIL"
    assert "RuntimeError" in missions["sources"][0]["detail"]


async def test_heal_uses_only_allowlisted_repairs(app: Any, monkeypatch: Any) -> None:
    agent = app.state.dashboard_health
    # Force one failing diagnostics-backed source that has a repair hint.
    agent.invalidate()
    agent._diag_cache = (
        time.monotonic(),
        {"providers": {"id": "providers", "status": "error", "detail": "synthetic"}},
    )

    attempted: list[str] = []

    async def fake_repair(repair_id: str) -> dict[str, Any]:
        assert repair_id in REPAIRS, "heal must never leave the allowlist"
        attempted.append(repair_id)
        return {"changed": True, "state": "HEALTHY"}

    monkeypatch.setattr(app.state.diagnostics, "repair", fake_repair)

    async def fake_audit_heal() -> dict[str, Any]:
        return {"performed": [], "skipped": []}

    monkeypatch.setattr(app.state.self_audit, "heal", fake_audit_heal)

    result = await agent.heal()

    assert attempted and attempted[0] == "catalog.refresh"
    assert "catalog.refresh" in attempted, "providers failure maps to catalog.refresh"
    assert set(attempted) <= set(REPAIRS)
    assert result["attempted"][0]["ok"] is True
    assert result["attempted"][0]["section"] == "assistant"
    assert result["audit"] == {"performed": [], "skipped": []}
    health = result["health"]
    assert health["status"] in {"PASS", "WARN", "FAIL"}
    assert [s["id"] for s in health["sections"]] == NAV_SECTIONS


async def test_heal_rejects_unknown_repair_and_stays_safe(app: Any, monkeypatch: Any) -> None:
    agent = app.state.dashboard_health
    agent.invalidate()
    agent._diag_cache = (
        time.monotonic(),
        {"capabilities": {"id": "capabilities", "status": "error", "detail": "synthetic"}},
    )

    async def fake_repair(repair_id: str) -> dict[str, Any]:
        if repair_id not in REPAIRS:
            raise ValueError("Unknown or forbidden repair")
        return {"changed": False}

    monkeypatch.setattr(app.state.diagnostics, "repair", fake_repair)

    async def fake_audit_heal() -> dict[str, Any]:
        return {"performed": [], "skipped": []}

    monkeypatch.setattr(app.state.self_audit, "heal", fake_audit_heal)

    result = await agent.heal()
    keys = {item["id"] for item in result["attempted"]}
    assert keys <= set(REPAIRS)
    assert "capabilities.recheck" in keys


def test_dashboard_health_requires_session(client: Any) -> None:
    response = client.get("/api/v1/dashboard/health")
    assert response.status_code == 401


def test_dashboard_health_heal_requires_session(client: Any) -> None:
    # Without Origin the CSRF layer rejects first (403); with a valid Origin
    # the route dependency must still demand an authenticated session (401).
    rejected = client.post("/api/v1/dashboard/health/heal", json={})
    assert rejected.status_code in {401, 403}
    response = client.post(
        "/api/v1/dashboard/health/heal",
        headers={"Origin": "http://testserver"},
        json={},
    )
    assert response.status_code == 401


def test_dashboard_health_endpoint_returns_sections(
    client: Any, authenticated: Any
) -> None:
    headers = authenticated()
    response = client.get("/api/v1/dashboard/health", headers=headers)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert [s["id"] for s in payload["sections"]] == NAV_SECTIONS
    assert payload["status"] in {"PASS", "WARN", "FAIL"}
    for section in payload["sections"]:
        assert section["status"] in STATUSES


def _diagnostics_with(models: list[dict[str, Any]], state: str = "DEGRADED") -> Any:
    from xgpt_os.core.diagnostics import SystemDiagnostics

    class FakeRouter:
        def aggregate_state(self) -> str:
            return state

        def list_models(self) -> list[dict[str, Any]]:
            return models

    return SystemDiagnostics(
        settings=None,
        database=None,
        registry=None,
        router=FakeRouter(),
        terminal=None,
        shell=None,
        gateway=None,
    )


def test_catalog_refresh_is_offered_only_when_the_catalog_is_the_cause() -> None:
    refresh = _diagnostics_with(
        [
            {
                "id": "groq-auto",
                "state": "DEGRADED",
                "failure_reason": "Configured model was not present in the provider catalog",
            }
        ]
    )._providers()
    assert refresh["repair"] == "catalog.refresh"

    auth = _diagnostics_with(
        [
            {
                "id": "openrouter-auto",
                "state": "DEGRADED",
                "failure_reason": "Provider returned HTTP 403 (authentication failed)",
            }
        ]
    )._providers()
    assert auth["repair"] is None
    assert auth["evidence"]["blocked_reason"] == "auth"
    assert "کاتالوگ" in auth["detail"]

    quota = _diagnostics_with(
        [{"id": "unorouter-auto", "state": "DEGRADED", "failure_reason": "429 quota exceeded"}]
    )._providers()
    assert quota["repair"] is None
    assert quota["evidence"]["blocked_reason"] == "quota"

    fine = _diagnostics_with([{"id": "kilo", "state": "AVAILABLE"}], state="AVAILABLE")._providers()
    assert fine["repair"] is None


async def test_heal_does_not_press_a_repair_the_subsystem_rejected(
    app: Any, monkeypatch: Any
) -> None:
    agent = app.state.dashboard_health
    agent.invalidate()
    agent._diag_cache = (
        time.monotonic(),
        {
            "providers": {
                "id": "providers",
                "status": "warning",
                "detail": "0 مسیر …",
                "repair": None,
            }
        },
    )

    attempted: list[str] = []

    async def fake_repair(repair_id: str) -> dict[str, Any]:
        attempted.append(repair_id)
        return {"changed": True}

    monkeypatch.setattr(app.state.diagnostics, "repair", fake_repair)

    async def fake_audit_heal() -> dict[str, Any]:
        return {"performed": [], "skipped": []}

    monkeypatch.setattr(app.state.self_audit, "heal", fake_audit_heal)
    result = await agent.heal()

    assert "catalog.refresh" not in attempted
    assert result["attempted"] == [] or all(
        item["id"] != "catalog.refresh" for item in result["attempted"]
    )
