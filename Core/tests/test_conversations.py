from __future__ import annotations

import sqlite3
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from conftest import PAIRING_CODE, TEST_ORIGIN
from fastapi.testclient import TestClient

from xgpt_os.app import create_app
from xgpt_os.config import ProviderConfig, Settings
from xgpt_os.database import Database
from xgpt_os.providers.base import ChatMessage
from xgpt_os.security import issue_handoff_token


class EchoProvider:
    id = "fake"
    name = "Fake echo provider"
    model = "test-model"
    configured = True

    def __init__(self) -> None:
        self.received: list[ChatMessage] = []

    async def stream_chat(self, messages: list[ChatMessage]) -> AsyncIterator[str]:
        self.received = messages
        yield messages[-1].content

    async def probe(self) -> tuple[bool, str | None]:
        return True, None


def _headers(client: TestClient) -> dict[str, str]:
    csrf = client.cookies.get("xgpt_csrf")
    assert csrf
    return {"Origin": TEST_ORIGIN, "X-CSRF-Token": csrf}


def _pair(client: TestClient) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/pair",
        headers={"Origin": TEST_ORIGIN},
        json={"pairing_code": PAIRING_CODE},
    )
    assert response.status_code == 200, response.text
    return _headers(client)


def _wait_terminal(client: TestClient, headers: dict[str, str], mission_id: str) -> dict[str, Any]:
    for _ in range(200):
        mission = client.get(
            f"/api/v1/missions/{mission_id}", headers=headers
        ).json()["mission"]
        if mission["status"] in {"completed", "failed", "blocked_provider", "awaiting_review"}:
            return mission
        time.sleep(0.01)
    raise AssertionError(f"mission {mission_id} did not settle")


def _echo_app(app_factory: Any) -> tuple[Any, EchoProvider]:
    config = ProviderConfig(
        id="fake",
        name="Test provider",
        base_url="https://provider.example/v1",
        model="test-model",
        tasks=("chat", "analysis"),
    )
    app = app_factory(settings={"provider_configs": (config,)})
    provider = EchoProvider()
    app.state.model_router.providers["fake"] = provider
    return app, provider


def test_legacy_database_migration_preserves_history_and_creates_conversations(tmp_path: Path) -> None:
    path = tmp_path / "legacy.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        PRAGMA foreign_keys=OFF;
        CREATE TABLE sessions(token_hash TEXT PRIMARY KEY, csrf_hash TEXT NOT NULL,
            created_at TEXT NOT NULL, expires_at TEXT NOT NULL, revoked_at TEXT);
        CREATE TABLE missions(id TEXT PRIMARY KEY, title TEXT NOT NULL, intent TEXT NOT NULL,
            mode TEXT NOT NULL, status TEXT NOT NULL, language TEXT NOT NULL,
            task_kind TEXT NOT NULL, provider_id TEXT, model_id TEXT, result TEXT,
            plan_json TEXT, failure_reason TEXT, created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL);
        CREATE TABLE messages(id INTEGER PRIMARY KEY AUTOINCREMENT, mission_id TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('user','assistant','system')),
            content TEXT NOT NULL, created_at TEXT NOT NULL);
        INSERT INTO sessions VALUES('tok','csrf','2026-01-01','2027-01-01',NULL);
        INSERT INTO missions VALUES('m1','old','hello','assistant','completed','en','chat',
            NULL,NULL,'ok',NULL,NULL,'2026-01-01','2026-01-01');
        INSERT INTO messages VALUES(1,'m1','user','hello','2026-01-01');
        INSERT INTO messages VALUES(2,'m1','assistant','ok','2026-01-01');
        """
    )
    connection.commit()
    connection.close()

    database = Database(path)

    mission = database.get_mission("m1")
    assert mission is not None and mission["conversation_id"] == "m1"
    conversations = database.list_conversations()
    assert [row["id"] for row in conversations] == ["m1"]
    messages = database.list_conversation_messages("m1")
    assert [(row["role"], row["content"]) for row in messages] == [
        ("user", "hello"),
        ("assistant", "ok"),
    ]
    with database.connect() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 9
    # Reopening the migrated file must be idempotent.
    Database(path)


def test_twenty_consecutive_messages_share_one_conversation_with_bounded_context(
    app_factory: Any,
) -> None:
    app, provider = _echo_app(app_factory)
    with TestClient(app) as client:
        headers = _pair(client)
        first = client.post(
            "/api/v1/missions", headers=headers, json={"intent": "msg-0"}
        ).json()["mission"]
        conversation_id = first["conversation_id"]

        for index in range(1, 20):
            response = client.post(
                "/api/v1/missions",
                headers=headers,
                json={"intent": f"msg-{index}", "conversation_id": conversation_id},
            )
            assert response.status_code == 202
            mission = _wait_terminal(client, headers, response.json()["mission"]["id"])
            assert mission["conversation_id"] == conversation_id

        current = client.get("/api/v1/conversations/current", headers=headers).json()
        assert current["conversation"]["id"] == conversation_id
        messages = current["messages"]
        assert len(messages) == 40
        assert [row["role"] for row in messages] == ["user", "assistant"] * 20
        assert [row["content"] for row in messages[::2]] == [
            f"msg-{index}" for index in range(20)
        ]
        assert len({row["mission_id"] for row in messages}) == 20
        assert provider.received[-1].content == "msg-19"
        prior_contents = [item.content for item in provider.received[1:-1]]
        assert "msg-18" in prior_contents
        assert "msg-0" not in prior_contents
        assert prior_contents.count("msg-19") == 0


def test_new_conversation_and_activate_restore_separate_histories(app_factory: Any) -> None:
    app, _ = _echo_app(app_factory)
    with TestClient(app) as client:
        headers = _pair(client)
        first_response = client.post(
            "/api/v1/missions", headers=headers, json={"intent": "first-thread"}
        )
        first_id = first_response.json()["mission"]["conversation_id"]
        _wait_terminal(client, headers, first_response.json()["mission"]["id"])

        created = client.post("/api/v1/conversations", headers=headers)
        assert created.status_code == 201
        second_id = created.json()["conversation"]["id"]
        assert second_id != first_id
        current = client.get("/api/v1/conversations/current", headers=headers).json()
        assert current["conversation"]["id"] == second_id
        assert current["messages"] == []

        second_response = client.post(
            "/api/v1/missions",
            headers=headers,
            json={"intent": "second-thread", "conversation_id": second_id},
        )
        _wait_terminal(client, headers, second_response.json()["mission"]["id"])
        assert second_response.json()["mission"]["conversation_id"] == second_id

        old = client.get(
            f"/api/v1/conversations/{first_id}/messages", headers=headers
        ).json()["messages"]
        assert [row["content"] for row in old] == ["first-thread", "first-thread"]

        activated = client.post(
            f"/api/v1/conversations/{first_id}/activate", headers=headers
        )
        assert activated.status_code == 200
        assert client.get(
            "/api/v1/conversations/current", headers=headers
        ).json()["conversation"]["id"] == first_id


def test_conversation_is_not_accessible_to_another_session(app_factory: Any) -> None:
    app, _ = _echo_app(app_factory)
    with TestClient(app) as first:
        headers = _pair(first)
        response = first.post(
            "/api/v1/missions", headers=headers, json={"intent": "private-thread"}
        )
        conversation_id = response.json()["mission"]["conversation_id"]
        _wait_terminal(first, headers, response.json()["mission"]["id"])

        with TestClient(app) as second:
            token = issue_handoff_token(app.state.settings.data_dir)
            second.post(
                "/api/v1/auth/handoff",
                headers={"Origin": TEST_ORIGIN},
                json={"token": token},
            )
            other_headers = _headers(second)
            assert second.get(
                f"/api/v1/conversations/{conversation_id}/messages",
                headers=other_headers,
            ).status_code == 403
            assert second.post(
                f"/api/v1/conversations/{conversation_id}/activate",
                headers=other_headers,
            ).status_code == 403
            rejected = second.post(
                "/api/v1/missions",
                headers=other_headers,
                json={"intent": "steal", "conversation_id": conversation_id},
            )
            assert rejected.status_code == 403
            assert second.get(
                "/api/v1/conversations/current", headers=other_headers
            ).json()["conversation"]["id"] != conversation_id


def test_missions_are_not_accessible_to_another_session(app_factory: Any) -> None:
    app, _ = _echo_app(app_factory)
    with TestClient(app) as first:
        headers = _pair(first)
        response = first.post(
            "/api/v1/missions", headers=headers, json={"intent": "private-thread"}
        )
        mission_id = response.json()["mission"]["id"]
        _wait_terminal(first, headers, mission_id)

        with TestClient(app) as second:
            token = issue_handoff_token(app.state.settings.data_dir)
            second.post(
                "/api/v1/auth/handoff",
                headers={"Origin": TEST_ORIGIN},
                json={"token": token},
            )
            other = _headers(second)

            listed = second.get("/api/v1/missions", headers=other)
            assert listed.status_code == 200
            assert all(row["id"] != mission_id for row in listed.json()["missions"])

            # Every mission-scoped endpoint must reject a foreign session.
            assert second.get(
                f"/api/v1/missions/{mission_id}", headers=other
            ).status_code == 403
            assert second.get(
                f"/api/v1/missions/{mission_id}/messages", headers=other
            ).status_code == 403
            assert second.get(
                f"/api/v1/missions/{mission_id}/event-history", headers=other
            ).status_code == 403
            assert second.post(
                f"/api/v1/missions/{mission_id}/cancel", headers=other
            ).status_code == 403
            assert second.delete(
                f"/api/v1/missions/{mission_id}", headers=other
            ).status_code == 403
            assert second.post(
                f"/api/v1/missions/{mission_id}/approve-tool",
                headers=other,
                json={},
            ).status_code == 403
            assert second.post(
                f"/api/v1/missions/{mission_id}/deny-tool",
                headers=other,
                json={},
            ).status_code == 403

            # The owner retains full access.
            assert first.get(
                f"/api/v1/missions/{mission_id}", headers=headers
            ).status_code == 200
            assert first.get(
                f"/api/v1/missions/{mission_id}/messages", headers=headers
            ).status_code == 200


def test_conversation_survives_runtime_restart_with_same_session_cookie(tmp_path: Path) -> None:
    config = ProviderConfig(
        id="fake",
        name="Test provider",
        base_url="https://provider.example/v1",
        model="test-model",
        tasks=("chat", "analysis"),
    )
    settings = Settings(
        environment="test",
        data_dir=tmp_path / "restart-state",
        provider_configs=(config,),
    )
    first_app = create_app(settings, pairing_code=PAIRING_CODE)
    first_app.state.model_router.providers["fake"] = EchoProvider()
    conversation_id = ""
    with TestClient(first_app) as first:
        headers = _pair(first)
        response = first.post(
            "/api/v1/missions", headers=headers, json={"intent": "before-restart"}
        )
        conversation_id = response.json()["mission"]["conversation_id"]
        _wait_terminal(first, headers, response.json()["mission"]["id"])
        cookies = dict(first.cookies)

    second_app = create_app(settings, pairing_code=PAIRING_CODE)
    with TestClient(second_app) as second:
        second.cookies.update(cookies)
        headers = _headers(second)
        current = second.get("/api/v1/conversations/current", headers=headers)
        assert current.status_code == 200
        body = current.json()
        assert body["conversation"]["id"] == conversation_id
        assert [row["content"] for row in body["messages"]] == [
            "before-restart",
            "before-restart",
        ]


def test_conversation_management_persists_and_requires_explicit_delete(
    app_factory: Any,
) -> None:
    app, _ = _echo_app(app_factory)
    with TestClient(app) as client:
        headers = _pair(client)
        created = client.post(
            "/api/v1/missions",
            headers=headers,
            json={"intent": "manage-me"},
        )
        conversation_id = created.json()["mission"]["conversation_id"]
        _wait_terminal(client, headers, created.json()["mission"]["id"])

        renamed = client.patch(
            f"/api/v1/conversations/{conversation_id}",
            headers=headers,
            json={"title": "  renamed thread  "},
        )
        assert renamed.status_code == 200
        assert renamed.json()["conversation"]["title"] == "renamed thread"
        assert renamed.json()["conversation"]["archived"] is False

        found = client.get(
            "/api/v1/conversations?query=renamed", headers=headers
        ).json()["conversations"]
        assert [row["id"] for row in found] == [conversation_id]

        archived = client.post(
            f"/api/v1/conversations/{conversation_id}/archive", headers=headers
        )
        assert archived.status_code == 200
        assert archived.json()["conversation"]["archived"] is True
        assert client.get(
            "/api/v1/conversations", headers=headers
        ).json()["conversations"] == []

        visible_again = client.get(
            "/api/v1/conversations?archived=1", headers=headers
        ).json()["conversations"]
        assert [row["id"] for row in visible_again] == [conversation_id]

        restored = client.post(
            f"/api/v1/conversations/{conversation_id}/restore", headers=headers
        )
        assert restored.status_code == 200
        assert restored.json()["conversation"]["archived"] is False
        assert len(
            client.get("/api/v1/conversations", headers=headers).json()["conversations"]
        ) == 1

        assert client.delete(
            f"/api/v1/conversations/{conversation_id}", headers=headers
        ).status_code == 400
        deleted = client.delete(
            f"/api/v1/conversations/{conversation_id}?confirm=1", headers=headers
        )
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True
        assert client.get(
            f"/api/v1/conversations/{conversation_id}/messages", headers=headers
        ).status_code == 404
