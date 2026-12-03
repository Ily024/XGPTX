from __future__ import annotations

import asyncio
from typing import Any

from xgpt_os.core.diagnostics import REPAIRS


def test_diagnostics_reports_real_checks(app: Any) -> None:
    report = app.state.diagnostics.run()
    ids = {item["id"] for item in report["checks"]}
    assert {"database", "data_dir", "disk", "port", "imports", "providers", "capabilities", "terminal", "gateway"} <= ids
    assert report["state"] in {"HEALTHY", "DEGRADED", "ERROR"}
    assert report["counts"]["total"] == len(report["checks"])
    assert {item["id"] for item in report["repairs"]} == set(REPAIRS)


def test_only_allowlisted_repairs_are_accepted(app: Any) -> None:
    async def run() -> None:
        try:
            await app.state.diagnostics.repair("rm-rf-everything")
        except ValueError:
            return
        raise AssertionError("unknown repair must be rejected")

    asyncio.run(run())


def test_dirs_repair_is_recorded(app: Any) -> None:
    result = asyncio.run(app.state.diagnostics.repair("dirs.ensure"))
    assert result["repair_id"] == "dirs.ensure"
    assert result["after"] in {"HEALTHY", "DEGRADED", "ERROR"}
    assert result["evidence"]["ensured"]


def test_intelligence_api_exposes_real_state(client: Any, authenticated: Any) -> None:
    headers = authenticated()

    intent = client.post(
        "/api/v1/intent/analyze",
        headers=headers,
        json={"text": "ترمینالمو حرفه‌ای‌تر کن"},
    )
    assert intent.status_code == 200, intent.text
    body = intent.json()
    assert body["executed"] is False
    assert body["intent"]["id"] == "terminal.profile.audit"
    assert body["intent"]["autonomous"] is True

    tools = client.get("/api/v1/tools", headers=headers)
    assert tools.status_code == 200
    tool_ids = {item["id"] for item in tools.json()["tools"]}
    assert "workspace.file.read" in tool_ids
    assert "terminal.profile.apply" in tool_ids

    terminal = client.get("/api/v1/terminal", headers=headers)
    assert terminal.status_code == 200
    assert len(terminal.json()["profiles"]) == 4

    preview = client.get("/api/v1/terminal/profiles/cyber", headers=headers)
    assert preview.status_code == 200
    assert "snippet" in preview.json()["profile"]

    missing = client.get("/api/v1/terminal/profiles/nope", headers=headers)
    assert missing.status_code == 404

    brain = client.get("/api/v1/brain", headers=headers)
    assert brain.status_code == 200
    assert "project" in brain.json()
    assert brain.json()["tools"]

    diagnostics = client.get("/api/v1/diagnostics", headers=headers)
    assert diagnostics.status_code == 200
    assert diagnostics.json()["checks"]


def test_intent_analyze_requires_session(client: Any) -> None:
    response = client.post("/api/v1/intent/analyze", json={"text": "سلام"})
    assert response.status_code in {401, 403}
