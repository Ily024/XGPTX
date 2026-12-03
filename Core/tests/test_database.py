from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from xgpt_os.database import LEGACY_IMPORT_TABLES, Database


def test_database_directory_and_file_are_private_and_secure_delete_is_enabled(
    tmp_path: Path,
) -> None:
    path = tmp_path / "private" / "xgpt.sqlite3"
    database = Database(path)
    assert path.parent.stat().st_mode & 0o777 == 0o700
    assert path.stat().st_mode & 0o777 == 0o600
    with database.connect() as connection:
        assert connection.execute("PRAGMA secure_delete").fetchone()[0] == 1


def test_capability_checks_schema_has_probe_evidence_columns(tmp_path: Path) -> None:
    database = Database(tmp_path / "schema" / "xgpt.sqlite3")
    with database.connect() as connection:
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(capability_checks)")
        }
        assert {"probe_kind", "transport", "evidence_json"} <= columns
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 9


def test_capability_probe_evidence_survives_database_reopen(tmp_path: Path) -> None:
    path = tmp_path / "evidence" / "xgpt.sqlite3"
    database = Database(path)
    database.save_capability_check(
        {
            "capability_id": "termux_api.battery.read",
            "state": "AVAILABLE",
            "permission_state": "GRANTED",
            "user_consent": "NOT_REQUESTED",
            "last_checked_at": "2026-01-01T00:00:00+00:00",
            "last_successful_test_at": "2026-01-01T00:00:00+00:00",
            "failure_reason": None,
            "probe_kind": "shizuku-fallback",
            "transport": "shizuku",
            "evidence_json": json.dumps({"percentage": 57, "transport": "shizuku"}),
        }
    )

    reopened = Database(path)
    row = reopened.get_capability_check("termux_api.battery.read")
    assert row is not None
    assert row["probe_kind"] == "shizuku-fallback"
    assert row["transport"] == "shizuku"
    assert json.loads(row["evidence_json"]) == {"percentage": 57, "transport": "shizuku"}


def test_legacy_capability_checks_migration_preserves_rows(tmp_path: Path) -> None:
    path = tmp_path / "legacy" / "xgpt.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as connection:
        connection.execute(
            """CREATE TABLE capability_checks (
                capability_id TEXT PRIMARY KEY,
                state TEXT NOT NULL,
                permission_state TEXT NOT NULL,
                user_consent TEXT NOT NULL,
                last_checked_at TEXT,
                last_successful_test_at TEXT,
                failure_reason TEXT
            )"""
        )
        connection.execute(
            """INSERT INTO capability_checks VALUES(
                'termux.runtime', 'AVAILABLE', 'NOT_REQUIRED', 'NOT_REQUESTED',
                '2026-01-01', '2026-01-01', NULL)"""
        )

    database = Database(path)
    row = database.get_capability_check("termux.runtime")
    assert row is not None
    assert row["state"] == "AVAILABLE"
    assert row["probe_kind"] == ""
    assert row["transport"] == ""
    assert row["evidence_json"] is None
    with database.connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 9

    Database(path)


def test_import_legacy_database_preserves_unique_history_and_is_idempotent(
    tmp_path: Path,
) -> None:
    legacy_path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(legacy_path) as connection:
        connection.executescript(
            """
            CREATE TABLE missions(id TEXT PRIMARY KEY, title TEXT NOT NULL,
                intent TEXT NOT NULL, mode TEXT NOT NULL, status TEXT NOT NULL,
                language TEXT NOT NULL, task_kind TEXT NOT NULL, provider_id TEXT,
                model_id TEXT, result TEXT, plan_json TEXT, failure_reason TEXT,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
            CREATE TABLE messages(id INTEGER PRIMARY KEY AUTOINCREMENT,
                mission_id TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL,
                created_at TEXT NOT NULL);
            INSERT INTO missions VALUES('legacy-m1','old','hello','assistant',
                'blocked_provider','en','chat',NULL,NULL,NULL,NULL,NULL,
                '2026-11-22T15:43:57+00:00','2026-11-22T15:43:58+00:00');
            INSERT INTO messages VALUES(1,'legacy-m1','user','hello',
                '2026-11-22T15:43:57+00:00');
            """
        )

    database = Database(tmp_path / "live" / "xgpt.sqlite3")
    result = database.import_legacy_database(legacy_path)

    assert result["missions"] == 1
    assert result["messages"] == 1
    mission = database.get_mission("legacy-m1")
    assert mission is not None
    assert mission["conversation_id"] == "legacy-m1"
    assert mission["created_at"] == "2026-11-22T15:43:57+00:00"
    messages = database.list_conversation_messages("legacy-m1")
    assert [(row["role"], row["content"]) for row in messages] == [("user", "hello")]
    assert messages[0]["created_at"] == "2026-11-22T15:43:57+00:00"

    # The source stays intact and a second import must not duplicate rows.
    with sqlite3.connect(legacy_path) as connection:
        assert connection.execute("SELECT count(*) FROM missions").fetchone()[0] == 1
    assert database.import_legacy_database(legacy_path) == {
        name: 0 for name in LEGACY_IMPORT_TABLES
    }
    assert len(database.list_conversation_messages("legacy-m1")) == 1


def test_conversation_rename_search_archive_and_restore(tmp_path: Path) -> None:
    database = Database(tmp_path / "conversations" / "xgpt.sqlite3")
    now = "2026-01-01T00:00:00+00:00"
    for conversation_id, title in (("c1", "First"), ("c2", "Second")):
        database.create_conversation(
            {
                "id": conversation_id,
                "title": title,
                "owner_token_hash": "tok",
                "created_at": now,
                "updated_at": now,
            }
        )

    assert database.rename_conversation("c1", "Renamed thread") is True
    assert database.get_conversation("c1")["title"] == "Renamed thread"
    assert [row["id"] for row in database.list_conversations("tok", query="renamed")] == ["c1"]

    assert database.set_conversation_archived("c1", True) is True
    assert [row["id"] for row in database.list_conversations("tok")] == ["c2"]
    assert [
        row["id"]
        for row in database.list_conversations("tok", include_archived=True, query="renamed")
    ] == ["c1"]

    assert database.set_conversation_archived("c1", False) is True
    assert {row["id"] for row in database.list_conversations("tok")} == {"c1", "c2"}


def test_backup_to_creates_a_verified_independent_copy(tmp_path: Path) -> None:
    database = Database(tmp_path / "live" / "xgpt.sqlite3")
    now = "2026-01-01T00:00:00+00:00"
    database.create_conversation(
        {
            "id": "backup-me",
            "title": "Persisted",
            "owner_token_hash": "tok",
            "created_at": now,
            "updated_at": now,
        }
    )
    destination = tmp_path / "backups" / "xgpt.sqlite3"

    assert database.backup_to(destination) == destination
    assert destination.stat().st_mode & 0o777 == 0o600

    restored = Database(destination)
    assert [row["id"] for row in restored.list_conversations()] == ["backup-me"]
    with sqlite3.connect(f"file:{destination}?mode=ro", uri=True) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
