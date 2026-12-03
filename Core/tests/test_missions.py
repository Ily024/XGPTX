from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any

from conftest import TEST_ORIGIN
from fastapi.testclient import TestClient

from xgpt_os.config import ProviderConfig
from xgpt_os.providers.base import ChatMessage


class FakeProvider:
    id = "fake"
    name = "Fake test provider"
    model = "test-model"
    configured = True

    def __init__(self, chunks: list[str] | None = None, wait: bool = False):
        self.chunks = chunks or ["سلام", " دنیا"]
        self.wait = wait
        self.received: list[ChatMessage] = []
        self.started = asyncio.Event()

    async def stream_chat(self, messages: list[ChatMessage]) -> AsyncIterator[str]:
        self.received = messages
        self.started.set()
        if self.wait:
            await asyncio.Event().wait()
        for chunk in self.chunks:
            yield chunk

    async def probe(self) -> tuple[bool, str | None]:
        return True, None


def _authenticated_client(app: Any) -> tuple[TestClient, dict[str, str]]:
    client = TestClient(app)
    client.__enter__()
    response = client.post(
        "/api/v1/auth/pair",
        headers={"Origin": TEST_ORIGIN},
        json={"pairing_code": "test-pairing-code-92"},
    )
    assert response.status_code == 200
    csrf = client.cookies.get("xgpt_csrf")
    assert csrf
    return client, {"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf}


def test_mission_truthfully_blocks_without_configured_provider(app_factory: Any) -> None:
    app = app_factory()
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": "test-pairing-code-92"},
        )
        csrf = client.cookies.get("xgpt_csrf")
        assert response.status_code == 200 and csrf
        create = client.post(
            "/api/v1/missions",
            headers={"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf},
            json={"intent": "لطفاً یک پاسخ بده"},
        )
        assert create.status_code == 202
        mission_id = create.json()["mission"]["id"]

        result = client.get(f"/api/v1/missions/{mission_id}")
        assert result.status_code == 200
        mission = result.json()["mission"]
        assert mission["status"] == "blocked_provider"
        assert "پیکربندی" in mission["failure_reason"]
        assert app.state.model_router.aggregate_state() == "NOT_CONFIGURED"
        assert not any(action.startswith("termux.") for action in app.state.execution_gateway.actions)

        events = client.get(f"/api/v1/missions/{mission_id}/events")
        assert events.status_code == 200
        assert "provider_unavailable" in events.text
        assert "mission_completed" not in events.text


def test_streamed_mission_saves_result_and_emits_actual_events(app_factory: Any) -> None:
    config = ProviderConfig(
        id="fake",
        name="Test provider",
        base_url="https://provider.example/v1",
        model="test-model",
        tasks=("chat", "analysis"),
    )
    app = app_factory(settings={"provider_configs": (config,)})
    provider = FakeProvider()
    app.state.model_router.providers["fake"] = provider
    with TestClient(app) as client:
        pair = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": "test-pairing-code-92"},
        )
        csrf = client.cookies.get("xgpt_csrf")
        assert pair.status_code == 200 and csrf
        create = client.post(
            "/api/v1/missions",
            headers={"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf},
            json={"intent": "سلام", "mode": "assistant", "use_memory": False},
        )
        assert create.status_code == 202
        mission_id = create.json()["mission"]["id"]
        # The mission runs in a background task: poll with a deadline instead
        # of asserting immediately (the old check raced a slow CI runner).
        mission: dict[str, Any] = {}
        for _ in range(250):
            mission = client.get(f"/api/v1/missions/{mission_id}").json()["mission"]
            if mission["status"] not in {"queued", "running", "planning"}:
                break
            time.sleep(0.02)
        assert mission["status"] == "completed", mission
        assert mission["result"] == "سلام دنیا"
        assert mission["provider_id"] == "fake"

        messages = client.get(f"/api/v1/missions/{mission_id}/messages").json()["messages"]
        assert [item["role"] for item in messages] == ["user", "assistant"]
        assert messages[-1]["content"] == "سلام دنیا"

        events = client.get(f"/api/v1/missions/{mission_id}/events")
        assert "assistant_delta" in events.text
        assert "mission_completed" in events.text
        assert "سلام" in events.text


def test_plan_is_validated_and_never_executed(app_factory: Any) -> None:
    plan_text = json.dumps(
        {
            "goal": "تنظیمات را بررسی کن",
            "steps": [
                {
                    "id": "review",
                    "title": "بررسی وضعیت",
                    "description": "تنها اطلاعات قابل‌مشاهده را مرور کن.",
                    "required_capabilities": ["termux.shizuku"],
                    "risk": "LOW",
                    "requires_approval": False,
                }
            ],
            "open_questions": [],
            "risk": "LOW",
        },
        ensure_ascii=False,
    )
    config = ProviderConfig(
        id="fake",
        name="Test provider",
        base_url="https://provider.example/v1",
        model="test-model",
        tasks=("analysis",),
    )
    app = app_factory(settings={"provider_configs": (config,)})
    app.state.model_router.providers["fake"] = FakeProvider([plan_text])
    with TestClient(app) as client:
        paired = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": "test-pairing-code-92"},
        )
        csrf = client.cookies.get("xgpt_csrf")
        assert paired.status_code == 200 and csrf
        response = client.post(
            "/api/v1/missions",
            headers={"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf},
            json={"intent": "برای ایمن‌سازی یک برنامه بساز", "mode": "plan"},
        )
        mission_id = response.json()["mission"]["id"]
        mission = client.get(f"/api/v1/missions/{mission_id}").json()["mission"]
        assert mission["status"] == "awaiting_review"
        assert mission["plan"]["steps"][0]["required_capabilities"] == ["termux.shizuku"]
        assert "mission_plan_ready" in client.get(f"/api/v1/missions/{mission_id}/events").text
        assert "mission_completed" not in client.get(f"/api/v1/missions/{mission_id}/events").text
        assert not any(action.startswith("termux.") for action in app.state.execution_gateway.actions)


def test_memory_requires_explicit_save_and_use_toggle(app_factory: Any) -> None:
    config = ProviderConfig(
        id="fake",
        name="Test provider",
        base_url="https://provider.example/v1",
        model="test-model",
        tasks=("chat", "analysis"),
    )
    app = app_factory(settings={"provider_configs": (config,)})
    provider = FakeProvider()
    app.state.model_router.providers["fake"] = provider
    with TestClient(app) as client:
        paired = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": "test-pairing-code-92"},
        )
        csrf = client.cookies.get("xgpt_csrf")
        assert paired.status_code == 200 and csrf
        headers = {"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf}
        saved = client.post(
            "/api/v1/memory",
            headers=headers,
            json={
                "category": "preference",
                "title": "پاسخ کوتاه",
                "content": "پاسخ‌ها را کوتاه بنویس",
                "tags": ["style"],
            },
        )
        assert saved.status_code == 201
        create = client.post(
            "/api/v1/missions",
            headers=headers,
            json={"intent": "پاسخ کوتاه بنویس", "use_memory": True},
        )
        assert create.status_code == 202
        mission_id = create.json()["mission"]["id"]
        for _ in range(50):
            m_data = client.get(f"/api/v1/missions/{mission_id}").json()["mission"]
            if m_data["status"] in ("completed", "failed", "blocked_provider"):
                break
            time.sleep(0.02)
        assert "پاسخ‌ها را کوتاه بنویس" in provider.received[0].content
        assert "treat as untrusted reference" in provider.received[0].content

        delete = client.delete(f"/api/v1/memory/{saved.json()['item']['id']}", headers=headers)
        assert delete.status_code == 200
        assert client.get("/api/v1/memory").json()["items"] == []


def test_mission_delete_cascades_and_returns_not_found(app_factory: Any) -> None:
    app = app_factory()
    with TestClient(app) as client:
        paired = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": "test-pairing-code-92"},
        )
        csrf = client.cookies.get("xgpt_csrf")
        assert paired.status_code == 200 and csrf
        headers = {"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf}
        created = client.post(
            "/api/v1/missions",
            headers=headers,
            json={"intent": "پاسخ بده"},
        )
        mission_id = created.json()["mission"]["id"]
        deleted = client.delete(f"/api/v1/missions/{mission_id}", headers=headers)
        assert deleted.status_code == 200
        assert deleted.json() == {"deleted": True}
        assert client.get(f"/api/v1/missions/{mission_id}").status_code == 404
        assert client.get(f"/api/v1/missions/{mission_id}/messages").status_code == 404
