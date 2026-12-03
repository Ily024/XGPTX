from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from xgpt_os.database import Database
from xgpt_os.device.evidence import (
    probe_kind_for,
    sanitize_capability_evidence,
    transport_for,
)
from xgpt_os.device.registry import CapabilityRegistry
from xgpt_os.device.termux import ProbeResult


def test_sanitizer_drops_raw_output_paths_and_unknown_keys() -> None:
    cleaned = sanitize_capability_evidence(
        {
            "percentage": 80,
            "status": "CHARGING",
            "raw": "dumpsys battery: sensitive raw text",
            "rish": "/data/data/com.termux/files/usr/bin/rish",
            "command": "am start -n com.termux.api",
            "UNRELATED_SECRET": "must-not-leak",
            "transport": "shizuku",
            "primary_transport": "termux-api",
            "primary_failure": "blocked" * 100,
        }
    )
    assert cleaned is not None
    assert cleaned["percentage"] == 80
    assert cleaned["status"] == "CHARGING"
    assert cleaned["transport"] == "shizuku"
    assert cleaned["primary_transport"] == "termux-api"
    assert len(cleaned["primary_failure"]) <= 160
    for leaked in ("raw", "rish", "command", "UNRELATED_SECRET"):
        assert leaked not in cleaned
    assert "must-not-leak" not in json.dumps(cleaned)


def test_sanitizer_bounds_lists_strings_and_total_json() -> None:
    cleaned = sanitize_capability_evidence(
        {
            "streams": [
                {"stream": f"STREAM_{index}", "volume": index, "max_volume": 15, "extra": "x"}
                for index in range(20)
            ],
            "engines": [
                {"name": "n" * 500, "label": "l" * 500, "default": True} for _ in range(20)
            ],
            "packages": {f"com.example.pkg{index}": True for index in range(20)},
            "missing": [f"com.example.missing{index}" for index in range(20)],
            "note": "x" * 2000,
        }
    )
    assert cleaned is not None
    assert len(cleaned["streams"]) <= 8
    assert len(cleaned["engines"]) <= 8
    assert len(cleaned["packages"]) <= 8
    assert len(cleaned["missing"]) <= 8
    assert all("extra" not in row for row in cleaned["streams"])
    assert len(cleaned["engines"][0]["name"]) <= 80
    assert len(cleaned["note"]) <= 160
    assert len(json.dumps(cleaned, ensure_ascii=False)) <= 4096


def test_probe_kind_and_transport_mapping_is_evidence_based() -> None:
    native = {"prefix_visible": True, "environment": "termux"}
    assert probe_kind_for(native, "termux-host") == "native"
    assert transport_for(native, "termux-host") == "host"

    direct = {"percentage": 57, "status": "DISCHARGING"}
    assert probe_kind_for(direct, "termux-api") == "termux-api"
    assert transport_for(direct, "termux-api") == "termux-api"

    bridged = {"bridge": "rish", "model": "test"}
    assert probe_kind_for(bridged, "shizuku-rish") == "shizuku"
    assert transport_for(bridged, "shizuku-rish") == "rish"

    fallback = {
        **bridged,
        "transport": "shizuku",
        "primary_transport": "termux-api",
        "primary_failure": "blocked",
    }
    assert probe_kind_for(fallback, "termux-api") == "shizuku-fallback"
    assert transport_for(fallback, "termux-api") == "shizuku"

    hybrid = {"streams": [], "tts": {"engine_count": 1, "engines": []}}
    assert probe_kind_for(hybrid, "termux-api") == "hybrid"
    assert transport_for(hybrid, "termux-api") == "termux-api"
    assert probe_kind_for(None, "") == "none"
    assert transport_for(None, "") == "none"


def test_registry_persists_sanitized_evidence_and_labels_across_reload(
    tmp_path: Path, monkeypatch: Any
) -> None:
    path = tmp_path / "state" / "xgpt.sqlite3"
    database = Database(path)
    registry = CapabilityRegistry(database)
    monkeypatch.setattr(
        registry,
        "_probe",
        lambda _capability_id: ProbeResult(
            "AVAILABLE",
            "GRANTED",
            None,
            True,
            {
                "percentage": 57,
                "status": "CHARGING",
                "raw": "raw dumpsys output",
                "rish": "/data/data/com.termux/files/usr/bin/rish",
                "transport": "shizuku",
                "primary_transport": "termux-api",
                "primary_failure": "Termux:API bridge blocked",
            },
        ),
    )

    record, detail = registry.check("termux_api.battery.read")
    assert record is not None
    assert record["probe_kind"] == "shizuku-fallback"
    assert record["transport"] == "shizuku"
    assert detail is not None and detail["percentage"] == 57
    assert "raw" not in detail and "rish" not in detail

    reloaded = CapabilityRegistry(Database(path))
    saved = next(
        item
        for item in reloaded.list()
        if item["id"] == "termux_api.battery.read"
    )
    assert saved["probe_kind"] == "shizuku-fallback"
    assert saved["transport"] == "shizuku"
    assert saved["test_detail"] == detail
    assert "raw" not in json.dumps(saved)


def test_capabilities_endpoint_returns_persisted_evidence_without_a_new_probe(
    client: Any, authenticated: Any, monkeypatch: Any
) -> None:
    registry = client.app.state.capability_registry
    calls: list[str] = []

    def fake_probe(capability_id: str) -> ProbeResult:
        calls.append(capability_id)
        return ProbeResult(
            "AVAILABLE",
            "GRANTED",
            None,
            True,
            {"percentage": 64, "status": "DISCHARGING", "raw": "noop"},
        )

    monkeypatch.setattr(registry, "_probe", fake_probe)
    headers = authenticated()
    response = client.post(
        "/api/v1/capabilities/termux_api.battery.read/check", headers=headers
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["test_detail"]["percentage"] == 64
    assert "raw" not in payload["test_detail"]
    assert calls == ["termux_api.battery.read"]

    stored = client.get("/api/v1/capabilities", headers=headers).json()["capabilities"]
    saved = next(item for item in stored if item["id"] == "termux_api.battery.read")
    assert saved["probe_kind"] == "termux-api"
    assert saved["transport"] == "termux-api"
    assert saved["test_detail"] == payload["test_detail"]
    assert calls == ["termux_api.battery.read"]
