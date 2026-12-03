from __future__ import annotations

import json
import os
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class Database:
    """Small single-user SQLite store; each operation uses its own connection."""

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            self.path.parent.chmod(0o700)
        except OSError:
            pass
        self.initialize()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=10, isolation_level="DEFERRED")
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=10000")
        connection.execute("PRAGMA secure_delete=ON")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    csrf_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    revoked_at TEXT
                );
                CREATE TABLE IF NOT EXISTS missions (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    intent TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    use_memory INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL,
                    language TEXT NOT NULL,
                    task_kind TEXT NOT NULL,
                    provider_id TEXT,
                    model_id TEXT,
                    result TEXT,
                    plan_json TEXT,
                    failure_reason TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS missions_updated_idx ON missions(updated_at DESC);
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mission_id TEXT NOT NULL REFERENCES missions(id) ON DELETE CASCADE,
                    role TEXT NOT NULL CHECK(role IN ('user', 'assistant', 'system')),
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS messages_mission_idx ON messages(mission_id, id);
                CREATE TABLE IF NOT EXISTS mission_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mission_id TEXT NOT NULL REFERENCES missions(id) ON DELETE CASCADE,
                    event_type TEXT NOT NULL,
                    message TEXT NOT NULL,
                    data_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS events_mission_idx ON mission_events(mission_id, id);
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    category TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags_json TEXT NOT NULL,
                    source TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS memories_updated_idx ON memories(updated_at DESC);
                CREATE TABLE IF NOT EXISTS approvals (
                    id TEXT PRIMARY KEY,
                    action_id TEXT NOT NULL,
                    params_hash TEXT NOT NULL,
                    params_json TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(
                        status IN ('PENDING','APPROVED','DENIED','CONSUMED','EXPIRED')
                    ),
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    used_at TEXT
                );
                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    actor TEXT NOT NULL,
                    action TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    mission_id TEXT,
                    details_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS audit_created_idx ON audit_log(id DESC);
                CREATE TABLE IF NOT EXISTS capability_checks (
                    capability_id TEXT PRIMARY KEY,
                    state TEXT NOT NULL,
                    permission_state TEXT NOT NULL,
                    user_consent TEXT NOT NULL,
                    last_checked_at TEXT,
                    last_successful_test_at TEXT,
                    failure_reason TEXT
                );
                """
            )
            mission_columns = {row[1] for row in db.execute("PRAGMA table_info(missions)")}
            if "use_memory" not in mission_columns:
                db.execute("ALTER TABLE missions ADD COLUMN use_memory INTEGER NOT NULL DEFAULT 0")
            db.execute("PRAGMA user_version=2")
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def health(self) -> bool:
        try:
            with self.connect() as db:
                return db.execute("SELECT 1").fetchone()[0] == 1
        except sqlite3.Error:
            return False

    def create_session(self, token_hash: str, csrf_hash: str, expires_at: str) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO sessions(token_hash,csrf_hash,created_at,expires_at) VALUES(?,?,?,?)",
                (token_hash, csrf_hash, utc_now(), expires_at),
            )

    def get_session(self, token_hash: str) -> sqlite3.Row | None:
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM sessions WHERE token_hash=? AND revoked_at IS NULL",
                (token_hash,),
            ).fetchone()

    def revoke_session(self, token_hash: str) -> None:
        with self.connect() as db:
            db.execute(
                "UPDATE sessions SET revoked_at=? WHERE token_hash=? AND revoked_at IS NULL",
                (utc_now(), token_hash),
            )

    def create_mission(self, record: dict[str, Any]) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT INTO missions
                (id,title,intent,mode,use_memory,status,language,task_kind,provider_id,model_id,result,
                 plan_json,failure_reason,created_at,updated_at)
                VALUES(:id,:title,:intent,:mode,:use_memory,:status,:language,:task_kind,:provider_id,
                       :model_id,:result,:plan_json,:failure_reason,:created_at,:updated_at)""",
                record,
            )

    def update_mission(self, mission_id: str, **fields: Any) -> None:
        allowed = {
            "title",
            "status",
            "language",
            "task_kind",
            "provider_id",
            "model_id",
            "result",
            "plan_json",
            "failure_reason",
            "updated_at",
        }
        if not fields or not fields.keys() <= allowed:
            raise ValueError("Unsupported mission update fields")
        fields["updated_at"] = utc_now()
        assignments = ",".join(f"{key}=:{key}" for key in fields)
        fields["id"] = mission_id
        with self.connect() as db:
            db.execute(f"UPDATE missions SET {assignments} WHERE id=:id", fields)

    def get_mission(self, mission_id: str) -> sqlite3.Row | None:
        with self.connect() as db:
            return db.execute("SELECT * FROM missions WHERE id=?", (mission_id,)).fetchone()

    def list_missions(self, limit: int = 50) -> list[sqlite3.Row]:
        with self.connect() as db:
            return list(
                db.execute(
                    "SELECT * FROM missions ORDER BY updated_at DESC LIMIT ?", (limit,)
                ).fetchall()
            )

    def delete_mission(self, mission_id: str) -> bool:
        with self.connect() as db:
            cursor = db.execute("DELETE FROM missions WHERE id=?", (mission_id,))
            return cursor.rowcount > 0

    def add_message(self, mission_id: str, role: str, content: str) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO messages(mission_id,role,content,created_at) VALUES(?,?,?,?)",
                (mission_id, role, content, utc_now()),
            )

    def list_messages(self, mission_id: str) -> list[sqlite3.Row]:
        with self.connect() as db:
            return list(
                db.execute(
                    "SELECT id,role,content,created_at FROM messages "
                    "WHERE mission_id=? ORDER BY id",
                    (mission_id,),
                ).fetchall()
            )

    def add_event(
        self, mission_id: str, event_type: str, message: str, data: dict[str, Any]
    ) -> int:
        with self.connect() as db:
            cursor = db.execute(
                """INSERT INTO mission_events(mission_id,event_type,message,data_json,created_at)
                VALUES(?,?,?,?,?)""",
                (mission_id, event_type, message[:500], _json(data), utc_now()),
            )
            return int(cursor.lastrowid)

    def list_events(
        self, mission_id: str, after_id: int = 0, limit: int = 200
    ) -> list[sqlite3.Row]:
        with self.connect() as db:
            return list(
                db.execute(
                    """SELECT * FROM mission_events WHERE mission_id=? AND id>? """
                    """ORDER BY id LIMIT ?""",
                    (mission_id, after_id, limit),
                ).fetchall()
            )

    def create_memory(self, record: dict[str, Any]) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT INTO memories
                (id,category,title,content,tags_json,source,created_at,updated_at)
                VALUES(:id,:category,:title,:content,:tags_json,:source,:created_at,:updated_at)""",
                record,
            )

    def search_memories(self, query: str = "", limit: int = 50) -> list[sqlite3.Row]:
        terms = list(dict.fromkeys(re.findall(r"[^\s]+", query.strip()[:100])))[:8]
        safe_limit = max(1, min(limit, 50))
        with self.connect() as db:
            if terms:
                clauses: list[str] = []
                parameters: list[str | int] = []
                for term in terms:
                    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                    needle = f"%{escaped}%"
                    clauses.append(
                        "(title LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\' "
                        "OR tags_json LIKE ? ESCAPE '\\')"
                    )
                    parameters.extend((needle, needle, needle))
                parameters.append(safe_limit)
                sql = (
                    "SELECT * FROM memories WHERE "
                    + " OR ".join(clauses)
                    + " ORDER BY updated_at DESC LIMIT ?"
                )
                rows = db.execute(sql, parameters)
            else:
                rows = db.execute(
                    "SELECT * FROM memories ORDER BY updated_at DESC LIMIT ?", (safe_limit,)
                )
            return list(rows.fetchall())

    def delete_memory(self, memory_id: str) -> bool:
        with self.connect() as db:
            cursor = db.execute("DELETE FROM memories WHERE id=?", (memory_id,))
            return cursor.rowcount > 0

    def memory_count(self) -> int:
        with self.connect() as db:
            return int(db.execute("SELECT COUNT(*) FROM memories").fetchone()[0])

    def add_audit(
        self,
        actor: str,
        action: str,
        decision: str,
        details: dict[str, Any],
        mission_id: str | None = None,
    ) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT INTO audit_log(actor,action,decision,mission_id,details_json,created_at)
                VALUES(?,?,?,?,?,?)""",
                (actor, action, decision, mission_id, _json(details), utc_now()),
            )

    def list_audit(self, limit: int = 100) -> list[sqlite3.Row]:
        with self.connect() as db:
            return list(
                db.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            )

    def get_capability_check(self, capability_id: str) -> sqlite3.Row | None:
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM capability_checks WHERE capability_id=?", (capability_id,)
            ).fetchone()

    def save_capability_check(self, record: dict[str, Any]) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT INTO capability_checks
                (capability_id,state,permission_state,user_consent,last_checked_at,
                 last_successful_test_at,failure_reason)
                VALUES(:capability_id,:state,:permission_state,:user_consent,:last_checked_at,
                       :last_successful_test_at,:failure_reason)
                ON CONFLICT(capability_id) DO UPDATE SET
                state=excluded.state,permission_state=excluded.permission_state,
                user_consent=excluded.user_consent,last_checked_at=excluded.last_checked_at,
                last_successful_test_at=excluded.last_successful_test_at,
                failure_reason=excluded.failure_reason""",
                record,
            )

    def interrupt_running_missions(self) -> int:
        now = utc_now()
        with self.connect() as db:
            rows = db.execute(
                "SELECT id FROM missions "
                "WHERE status IN ('queued','classifying','running','verifying')"
            ).fetchall()
            if not rows:
                return 0
            db.executemany(
                "UPDATE missions SET status='interrupted',failure_reason=?,updated_at=? WHERE id=?",
                [
                    ("Runtime restarted before the mission completed", now, row["id"])
                    for row in rows
                ],
            )
            return len(rows)
