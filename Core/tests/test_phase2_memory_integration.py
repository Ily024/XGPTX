"""Phase 2: memory retrieval integration, conflict detection, provenance."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from conftest import TEST_ORIGIN
from test_missions import FakeProvider
from xgpt_os.config import ProviderConfig
from xgpt_os.core.memory import MemoryManager
from xgpt_os.database import Database
from xgpt_os.schemas import MemoryCreate


def _db(tmp_path: Path) -> Database:
    return Database(tmp_path / "state" / "xgpt.sqlite3")


def test_retrieve_detailed_returns_provenance(tmp_path: Path) -> None:
    mm = MemoryManager(_db(tmp_path))
    item = mm.save(MemoryCreate(title="زبان", content="من فارسی دوست دارم", tags=["زبان"], category="preference"))
    details = mm.retrieve_detailed("فارسی")
    assert details["ids"] == [item["id"]]
    assert details["scores"][0] > 0
    assert details["context_chars"] > 0
    assert details["duration_ms"] >= 0
    assert details["enabled"] is True
    assert "treat as untrusted" not in str(details["prompt_items"])  # content, not system text


def test_conflict_detection_does_not_silently_choose(tmp_path: Path) -> None:
    mm = MemoryManager(_db(tmp_path))
    mm.save(MemoryCreate(title="زبان", content="من فارسی دوست دارم", tags=["زبان"], category="preference"))
    mm.save(MemoryCreate(title="زبان", content="من انگلیسی دوست دارم", tags=["زبان"], category="preference"))
    details = mm.retrieve_detailed("زبان", max_items=4)
    assert len(details["conflicts"]) == 1
    conflict = details["conflicts"][0]
    assert conflict["a"] != conflict["b"]
    assert conflict["a_updated"] and conflict["b_updated"]
    assert len(details["prompt_items"]) == 2


def test_unrelated_memories_not_injected(tmp_path: Path) -> None:
    mm = MemoryManager(_db(tmp_path))
    mm.save(MemoryCreate(title="رنگ", content="من آبی دوست دارم", tags=["رنگ"]))
    details = mm.retrieve_detailed("فارسی")
    assert details["prompt_items"] == []
    assert details["ids"] == []


def test_mission_emits_memory_provenance_event(app_factory: Any) -> None:
    config = ProviderConfig(
        id="fake", name="Fake", base_url="https://provider.example/v1",
        model="test-model", tasks=("chat", "analysis"),
    )
    app = app_factory(settings={"provider_configs": (config,)})
    provider = FakeProvider()
    app.state.model_router.providers["fake"] = provider
    app.state.memory_manager.save(
        MemoryCreate(title="زبان", content="من فارسی دوست دارم", tags=["زبان"], category="preference")
    )
    with TestClient(app) as client:
        paired = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": "test-pairing-code-92"},
        )
        assert paired.status_code == 200
        headers = {"Origin": TEST_ORIGIN, "X-CSRF-Token": client.cookies.get("xgpt_csrf")}
        created = client.post(
            "/api/v1/missions", headers=headers,
            json={"intent": "پاسخ کوتاه فارسی بده", "use_memory": True},
        )
        assert created.status_code == 202
        mid = created.json()["mission"]["id"]
        for _ in range(100):
            m = client.get(f"/api/v1/missions/{mid}", headers=headers).json()["mission"]
            if m["status"] in ("completed", "failed", "blocked_provider"):
                break
            time.sleep(0.02)
        events = client.get(f"/api/v1/missions/{mid}/event-history", headers=headers).json()["events"]
        retrieved = [e for e in events if e["event_type"] == "memory_retrieved"]
        assert retrieved
        data = retrieved[-1]["data"]
        assert data["enabled"] is True
        assert data["memory_ids"]
        assert "scores" in data and "duration_ms" in data and "context_chars" in data
        assert "content" not in data


def test_memory_disabled_emits_no_retrieval_event(app_factory: Any) -> None:
    config = ProviderConfig(
        id="fake", name="Fake", base_url="https://provider.example/v1",
        model="test-model", tasks=("chat", "analysis"),
    )
    app = app_factory(settings={"provider_configs": (config,)})
    app.state.model_router.providers["fake"] = FakeProvider()
    app.state.memory_manager.save(MemoryCreate(title="زبان", content="من فارسی دوست دارم"))
    with TestClient(app) as client:
        client.post(
            "/api/v1/auth/pair", headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": "test-pairing-code-92"},
        )
        headers = {"Origin": TEST_ORIGIN, "X-CSRF-Token": client.cookies.get("xgpt_csrf")}
        created = client.post(
            "/api/v1/missions", headers=headers,
            json={"intent": "پاسخ کوتاه بده", "use_memory": False},
        )
        mid = created.json()["mission"]["id"]
        for _ in range(100):
            m = client.get(f"/api/v1/missions/{mid}", headers=headers).json()["mission"]
            if m["status"] in ("completed", "failed", "blocked_provider"):
                break
            time.sleep(0.02)
        events = client.get(f"/api/v1/missions/{mid}/event-history", headers=headers).json()["events"]
        assert not [e for e in events if e["event_type"] == "memory_retrieved"]
