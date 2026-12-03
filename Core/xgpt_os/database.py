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


# User-owned records that may live in an older XGPT SQLite file. Sessions and
# credentials are deliberately excluded: authentication state must not be
# imported from an untrusted legacy file.
LEGACY_IMPORT_TABLES = (
    "missions",
    "messages",
    "mission_events",
    "approvals",
    "memories",
)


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
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    owner_token_hash TEXT,
                    archived INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    csrf_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    revoked_at TEXT,
                    active_conversation_id TEXT
                );
                CREATE TABLE IF NOT EXISTS missions (
                    id TEXT PRIMARY KEY,
                    conversation_id TEXT REFERENCES conversations(id) ON DELETE CASCADE,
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
                    intent_json TEXT,
                    failure_reason TEXT,
                    pending_tool_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS missions_updated_idx ON missions(updated_at DESC);
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mission_id TEXT NOT NULL REFERENCES missions(id) ON DELETE CASCADE,
                    conversation_id TEXT REFERENCES conversations(id) ON DELETE CASCADE,
                    role TEXT NOT NULL CHECK(role IN ('user', 'assistant', 'system', 'tool')),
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
                    confidence REAL NOT NULL DEFAULT 0.8,
                    kind TEXT NOT NULL DEFAULT 'user',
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
                    failure_reason TEXT,
                    probe_kind TEXT NOT NULL DEFAULT '',
                    transport TEXT NOT NULL DEFAULT '',
                    evidence_json TEXT
                );
                CREATE TABLE IF NOT EXISTS model_usage (
                    route_key TEXT PRIMARY KEY,
                    provider_id TEXT NOT NULL,
                    model_id TEXT NOT NULL,
                    requests INTEGER NOT NULL DEFAULT 0,
                    successes INTEGER NOT NULL DEFAULT 0,
                    failures INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    total_latency_ms INTEGER NOT NULL DEFAULT 0,
                    last_latency_ms INTEGER,
                    last_error TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS model_probes (
                    route_key TEXT NOT NULL,
                    capability TEXT NOT NULL,
                    passed INTEGER NOT NULL,
                    detail_json TEXT NOT NULL,
                    checked_at TEXT NOT NULL,
                    PRIMARY KEY(route_key, capability)
                );
                CREATE TABLE IF NOT EXISTS shell_executions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    actor TEXT NOT NULL,
                    command TEXT NOT NULL,
                    cwd TEXT NOT NULL,
                    exit_code INTEGER NOT NULL,
                    duration_ms INTEGER NOT NULL,
                    truncated INTEGER NOT NULL DEFAULT 0,
                    output_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS shell_executions_created_idx
                    ON shell_executions(created_at DESC);
                CREATE TABLE IF NOT EXISTS knowledge_nodes (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL CHECK(kind IN (
                        'file','symbol','test','decision','memory'
                    )),
                    title TEXT NOT NULL,
                    path TEXT NOT NULL DEFAULT '',
                    summary TEXT NOT NULL DEFAULT '',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    evidence_json TEXT NOT NULL DEFAULT '{}',
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS knowledge_nodes_kind_idx ON knowledge_nodes(kind);
                CREATE TABLE IF NOT EXISTS knowledge_edges (
                    source_id TEXT NOT NULL REFERENCES knowledge_nodes(id) ON DELETE CASCADE,
                    relation TEXT NOT NULL CHECK(relation IN (
                        'defines','imports','tests','informs','mentions'
                    )),
                    target_id TEXT NOT NULL REFERENCES knowledge_nodes(id) ON DELETE CASCADE,
                    evidence_json TEXT NOT NULL DEFAULT '{}',
                    PRIMARY KEY(source_id, relation, target_id)
                );
                CREATE INDEX IF NOT EXISTS knowledge_edges_target_idx
                    ON knowledge_edges(target_id, relation);
                CREATE TABLE IF NOT EXISTS knowledge_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            # Legacy databases: widen the messages role CHECK and attach every
            # old mission/message to a durable conversation. Each pre-existing
            # mission becomes its own legacy conversation so no history is lost.
            conversation_columns = {
                row[1] for row in db.execute("PRAGMA table_info(conversations)")
            }
            if "owner_token_hash" not in conversation_columns:
                db.execute("ALTER TABLE conversations ADD COLUMN owner_token_hash TEXT")
            if "archived" not in conversation_columns:
                db.execute(
                    "ALTER TABLE conversations ADD COLUMN "
                    "archived INTEGER NOT NULL DEFAULT 0"
                )
            mission_columns = {row[1] for row in db.execute("PRAGMA table_info(missions)")}
            if "use_memory" not in mission_columns:
                db.execute("ALTER TABLE missions ADD COLUMN use_memory INTEGER NOT NULL DEFAULT 0")
            if "pending_tool_json" not in mission_columns:
                db.execute("ALTER TABLE missions ADD COLUMN pending_tool_json TEXT")
            if "intent_json" not in mission_columns:
                db.execute("ALTER TABLE missions ADD COLUMN intent_json TEXT")
            if "conversation_id" not in mission_columns:
                db.execute("ALTER TABLE missions ADD COLUMN conversation_id TEXT")
            session_columns = {row[1] for row in db.execute("PRAGMA table_info(sessions)")}
            if "active_conversation_id" not in session_columns:
                db.execute("ALTER TABLE sessions ADD COLUMN active_conversation_id TEXT")
            capability_columns = {
                row[1] for row in db.execute("PRAGMA table_info(capability_checks)")
            }
            if "probe_kind" not in capability_columns:
                db.execute(
                    "ALTER TABLE capability_checks ADD COLUMN "
                    "probe_kind TEXT NOT NULL DEFAULT ''"
                )
            if "transport" not in capability_columns:
                db.execute(
                    "ALTER TABLE capability_checks ADD COLUMN "
                    "transport TEXT NOT NULL DEFAULT ''"
                )
            if "evidence_json" not in capability_columns:
                db.execute("ALTER TABLE capability_checks ADD COLUMN evidence_json TEXT")
            db.execute(
                """INSERT OR IGNORE INTO conversations
                (id, title, created_at, updated_at)
                SELECT id, title, created_at, updated_at FROM missions"""
            )
            db.execute(
                "UPDATE missions SET conversation_id=id "
                "WHERE conversation_id IS NULL OR conversation_id=''"
            )
            memory_columns = {row[1] for row in db.execute("PRAGMA table_info(memories)")}
            if "confidence" not in memory_columns:
                db.execute(
                    "ALTER TABLE memories ADD COLUMN confidence REAL NOT NULL DEFAULT 0.8"
                )
            if "kind" not in memory_columns:
                db.execute(
                    "ALTER TABLE memories ADD COLUMN kind TEXT NOT NULL DEFAULT 'user'"
                )
            # Phase 1 memory lifecycle columns (additive, idempotent).
            for column, ddl in (
                ("state", "ALTER TABLE memories ADD COLUMN state TEXT NOT NULL DEFAULT 'active'"),
                ("sensitivity", "ALTER TABLE memories ADD COLUMN sensitivity TEXT NOT NULL DEFAULT 'normal'"),
                ("version", "ALTER TABLE memories ADD COLUMN version INTEGER NOT NULL DEFAULT 1"),
                ("supersedes_id", "ALTER TABLE memories ADD COLUMN supersedes_id TEXT"),
                ("source_mission_id", "ALTER TABLE memories ADD COLUMN source_mission_id TEXT"),
                ("consent_actor", "ALTER TABLE memories ADD COLUMN consent_actor TEXT NOT NULL DEFAULT 'user'"),
                ("updated_by", "ALTER TABLE memories ADD COLUMN updated_by TEXT"),
            ):
                if column not in memory_columns:
                    db.execute(ddl)
            db.execute(
                """CREATE TABLE IF NOT EXISTS memory_versions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    memory_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
                    version INTEGER NOT NULL,
                    category TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags_json TEXT NOT NULL,
                    confidence REAL NOT NULL DEFAULT 0.8,
                    kind TEXT NOT NULL DEFAULT 'user',
                    state TEXT NOT NULL DEFAULT 'active',
                    sensitivity TEXT NOT NULL DEFAULT 'normal',
                    change_type TEXT NOT NULL,
                    changed_at TEXT NOT NULL,
                    changed_by TEXT NOT NULL
                )"""
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS memory_versions_memory_idx ON memory_versions(memory_id, version)"
            )
            # Optional FTS5 (probe at runtime; never a startup gate).
            try:
                db.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5("
                    "title, content, tags, content='memories', content_rowid='rowid')"
                )
            except Exception:
                pass
            ddl_row = db.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='messages'"
            ).fetchone()
            message_ddl = ddl_row[0] if ddl_row is not None else ""
            if "'tool'" not in message_ddl or "conversation_id" not in message_ddl:
                db.execute("ALTER TABLE messages RENAME TO messages_legacy")
                db.execute(
                    """CREATE TABLE messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        mission_id TEXT NOT NULL REFERENCES missions(id) ON DELETE CASCADE,
                        conversation_id TEXT REFERENCES conversations(id) ON DELETE CASCADE,
                        role TEXT NOT NULL CHECK(role IN ('user', 'assistant', 'system', 'tool')),
                        content TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    )"""
                )
                db.execute(
                    """INSERT INTO messages
                    (id, mission_id, conversation_id, role, content, created_at)
                    SELECT m.id, m.mission_id,
                           COALESCE(missions.conversation_id, missions.id, m.mission_id),
                           m.role, m.content, m.created_at
                    FROM messages_legacy m
                    LEFT JOIN missions ON missions.id=m.mission_id"""
                )
                db.execute("DROP TABLE messages_legacy")
            db.execute(
                "UPDATE messages SET conversation_id=("
                "SELECT conversation_id FROM missions WHERE missions.id=messages.mission_id"
                ") WHERE conversation_id IS NULL OR conversation_id=''"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS messages_mission_idx ON messages(mission_id, id)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS messages_conversation_idx "
                "ON messages(conversation_id, id)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS missions_conversation_idx "
                "ON missions(conversation_id, updated_at DESC)"
            )
            db.execute("PRAGMA user_version=9")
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

    def import_legacy_database(self, source_path: Path) -> dict[str, int]:
        """Import missing user records from an older XGPT SQLite file.

        The source is opened read-only and is never modified or deleted. Rows
        are matched by their original primary key, so repeated runs are safe.
        """

        source = Path(source_path).expanduser().resolve()
        if not source.is_file():
            raise FileNotFoundError(f"Legacy database not found: {source}")
        if source == self.path.resolve():
            raise ValueError("Legacy source must be a different database file")
        imported = {name: 0 for name in LEGACY_IMPORT_TABLES}
        legacy = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
        legacy.row_factory = sqlite3.Row
        try:
            source_tables = {
                row[0]
                for row in legacy.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            with self.connect() as db:
                if "missions" in source_tables:
                    mission_columns = {
                        row[1] for row in db.execute("PRAGMA table_info(missions)")
                    }
                    for row in legacy.execute("SELECT * FROM missions"):
                        mission_id = str(row["id"])
                        if db.execute(
                            "SELECT 1 FROM missions WHERE id=?", (mission_id,)
                        ).fetchone():
                            continue
                        conversation_id = mission_id
                        if "conversation_id" in row.keys() and row["conversation_id"]:
                            conversation_id = str(row["conversation_id"])
                        db.execute(
                            """INSERT OR IGNORE INTO conversations
                            (id, title, created_at, updated_at) VALUES(?,?,?,?)""",
                            (
                                conversation_id,
                                str(row["title"])[:160],
                                row["created_at"],
                                row["updated_at"],
                            ),
                        )
                        keys = [key for key in row.keys() if key in mission_columns]
                        db.execute(
                            f"INSERT OR IGNORE INTO missions ({','.join(keys)}) "
                            f"VALUES ({','.join('?' for _ in keys)})",
                            [row[key] for key in keys],
                        )
                        db.execute(
                            """UPDATE missions SET conversation_id=?
                            WHERE id=? AND (conversation_id IS NULL OR conversation_id='')""",
                            (conversation_id, mission_id),
                        )
                        imported["missions"] += 1

                for table in LEGACY_IMPORT_TABLES:
                    if table == "missions" or table not in source_tables:
                        continue
                    primary_keys = [
                        row[1]
                        for row in legacy.execute(f"PRAGMA table_info({table})")
                        if row[5]
                    ]
                    if len(primary_keys) != 1:
                        continue
                    key_column = primary_keys[0]
                    target_columns = {
                        row[1] for row in db.execute(f"PRAGMA table_info({table})")
                    }
                    for row in legacy.execute(f"SELECT * FROM {table}"):
                        identifier = row[key_column]
                        if db.execute(
                            f"SELECT 1 FROM {table} WHERE {key_column}=?",
                            (identifier,),
                        ).fetchone():
                            continue
                        keys = [key for key in row.keys() if key in target_columns]
                        if not keys:
                            continue
                        db.execute(
                            f"INSERT OR IGNORE INTO {table} ({','.join(keys)}) "
                            f"VALUES ({','.join('?' for _ in keys)})",
                            [row[key] for key in keys],
                        )
                        imported[table] += 1

                db.execute(
                    """UPDATE messages SET conversation_id=(
                        SELECT conversation_id FROM missions
                        WHERE missions.id=messages.mission_id
                    ) WHERE conversation_id IS NULL OR conversation_id=''"""
                )
        finally:
            legacy.close()
        return imported

    def backup_to(self, destination: Path) -> Path:
        """Create a consistent, verified SQLite backup without touching live data."""

        destination = Path(destination).expanduser()
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        source = sqlite3.connect(self.path)
        target = sqlite3.connect(destination)
        try:
            source.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            source.backup(target)
        finally:
            target.close()
            source.close()
        verification = sqlite3.connect(f"file:{destination}?mode=ro", uri=True)
        try:
            if verification.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("backup failed integrity check")
            if verification.execute("PRAGMA foreign_key_check").fetchall():
                raise sqlite3.DatabaseError("backup failed foreign key check")
        finally:
            verification.close()
        try:
            os.chmod(destination, 0o600)
        except OSError:
            pass
        return destination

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

    def set_session_conversation(self, token_hash: str, conversation_id: str) -> None:
        with self.connect() as db:
            db.execute(
                "UPDATE sessions SET active_conversation_id=? WHERE token_hash=?",
                (conversation_id, token_hash),
            )

    def get_session_conversation(self, token_hash: str) -> str | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT active_conversation_id FROM sessions WHERE token_hash=?",
                (token_hash,),
            ).fetchone()
        return str(row[0]) if row is not None and row[0] else None

    def create_conversation(self, record: dict[str, Any]) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT INTO conversations
                (id, title, owner_token_hash, created_at, updated_at)
                VALUES(:id, :title, :owner_token_hash, :created_at, :updated_at)""",
                record,
            )

    def get_conversation(self, conversation_id: str) -> sqlite3.Row | None:
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM conversations WHERE id=?", (conversation_id,)
            ).fetchone()

    def list_conversations(
        self,
        token_hash: str | None = None,
        limit: int = 50,
        query: str = "",
        include_archived: bool = False,
    ) -> list[sqlite3.Row]:
        conditions: list[str] = []
        params: list[Any] = []
        if token_hash:
            conditions.append("(owner_token_hash=? OR owner_token_hash IS NULL)")
            params.append(token_hash)
        if not include_archived:
            conditions.append("archived=0")
        if query.strip():
            conditions.append("title LIKE ?")
            params.append(f"%{query.strip()[:120]}%")
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        params.append(max(1, min(limit, 200)))
        with self.connect() as db:
            return list(
                db.execute(
                    f"SELECT * FROM conversations{where} "
                    "ORDER BY updated_at DESC LIMIT ?",
                    params,
                ).fetchall()
            )

    def claim_conversation(self, token_hash: str, conversation_id: str) -> bool:
        with self.connect() as db:
            cursor = db.execute(
                """UPDATE conversations SET owner_token_hash=?
                WHERE id=? AND (owner_token_hash IS NULL OR owner_token_hash=?)""",
                (token_hash, conversation_id, token_hash),
            )
            return cursor.rowcount > 0

    def touch_conversation(self, conversation_id: str) -> None:
        with self.connect() as db:
            db.execute(
                "UPDATE conversations SET updated_at=? WHERE id=?",
                (utc_now(), conversation_id),
            )

    def rename_conversation(self, conversation_id: str, title: str) -> bool:
        with self.connect() as db:
            cursor = db.execute(
                "UPDATE conversations SET title=?, updated_at=? WHERE id=?",
                (title[:120], utc_now(), conversation_id),
            )
            return cursor.rowcount > 0

    def set_conversation_archived(self, conversation_id: str, archived: bool) -> bool:
        with self.connect() as db:
            cursor = db.execute(
                "UPDATE conversations SET archived=?, updated_at=? WHERE id=?",
                (1 if archived else 0, utc_now(), conversation_id),
            )
            return cursor.rowcount > 0

    def delete_conversation(self, conversation_id: str) -> bool:
        with self.connect() as db:
            cursor = db.execute(
                "DELETE FROM conversations WHERE id=?", (conversation_id,)
            )
            return cursor.rowcount > 0

    def create_mission(self, record: dict[str, Any]) -> None:
        payload = dict(record)
        # Direct callers and older tests may omit the conversation; keep the
        # mission usable by falling back to a legacy conversation with its id.
        payload.setdefault("conversation_id", payload["id"])
        with self.connect() as db:
            db.execute(
                """INSERT OR IGNORE INTO conversations
                (id, title, created_at, updated_at) VALUES(?,?,?,?)""",
                (
                    payload["conversation_id"],
                    str(payload.get("title") or payload["id"])[:160],
                    payload["created_at"],
                    payload["created_at"],
                ),
            )
            db.execute(
                """INSERT INTO missions
                (id,conversation_id,title,intent,mode,use_memory,status,language,task_kind,
                 provider_id,model_id,result,plan_json,intent_json,failure_reason,
                 created_at,updated_at)
                VALUES(:id,:conversation_id,:title,:intent,:mode,:use_memory,:status,:language,
                       :task_kind,:provider_id,:model_id,:result,:plan_json,:intent_json,
                       :failure_reason,:created_at,:updated_at)""",
                payload,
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
            "intent_json",
            "failure_reason",
            "pending_tool_json",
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

    def list_missions(
        self, limit: int = 50, token_hash: str | None = None
    ) -> list[sqlite3.Row]:
        with self.connect() as db:
            if token_hash:
                # Mission ownership is inherited from its conversation. Only the
                # owning session (or an unclaimed conversation) may list it.
                return list(
                    db.execute(
                        """SELECT missions.* FROM missions
                        JOIN conversations ON conversations.id = missions.conversation_id
                        WHERE conversations.owner_token_hash=?
                           OR conversations.owner_token_hash IS NULL
                        ORDER BY missions.updated_at DESC LIMIT ?""",
                        (token_hash, limit),
                    ).fetchall()
                )
            return list(
                db.execute(
                    "SELECT * FROM missions ORDER BY updated_at DESC LIMIT ?", (limit,)
                ).fetchall()
            )

    def delete_mission(self, mission_id: str) -> bool:
        with self.connect() as db:
            cursor = db.execute("DELETE FROM missions WHERE id=?", (mission_id,))
            return cursor.rowcount > 0

    def add_message(self, mission_id: str, role: str, content: str) -> int:
        with self.connect() as db:
            conversation = db.execute(
                "SELECT conversation_id FROM missions WHERE id=?", (mission_id,)
            ).fetchone()
            conversation_id = (
                str(conversation[0]) if conversation is not None and conversation[0] else mission_id
            )
            cursor = db.execute(
                """INSERT INTO messages
                (mission_id, conversation_id, role, content, created_at)
                VALUES(?,?,?,?,?)""",
                (mission_id, conversation_id, role, content, utc_now()),
            )
            return int(cursor.lastrowid)

    def list_messages(self, mission_id: str) -> list[sqlite3.Row]:
        with self.connect() as db:
            return list(
                db.execute(
                    "SELECT id,role,content,created_at FROM messages "
                    "WHERE mission_id=? ORDER BY id",
                    (mission_id,),
                ).fetchall()
            )

    def list_conversation_messages(
        self,
        conversation_id: str,
        before_id: int | None = None,
        limit: int = 100,
    ) -> list[sqlite3.Row]:
        with self.connect() as db:
            if before_id is not None:
                return list(
                    db.execute(
                        """SELECT id,mission_id,role,content,created_at FROM messages
                        WHERE conversation_id=? AND id<? ORDER BY id DESC LIMIT ?""",
                        (conversation_id, max(0, before_id), max(1, min(limit, 500))),
                    ).fetchall()[::-1]
                )
            return list(
                db.execute(
                    """SELECT id,mission_id,role,content,created_at FROM messages
                    WHERE conversation_id=? ORDER BY id DESC LIMIT ?""",
                    (conversation_id, max(1, min(limit, 500))),
                ).fetchall()[::-1]
            )

    def add_shell_execution(self, record: dict[str, Any]) -> int:
        with self.connect() as db:
            cursor = db.execute(
                """INSERT INTO shell_executions
                (actor,command,cwd,exit_code,duration_ms,truncated,output_json,created_at)
                VALUES(:actor,:command,:cwd,:exit_code,:duration_ms,:truncated,
                       :output_json,:created_at)""",
                record,
            )
            return int(cursor.lastrowid)

    def list_shell_executions(self, limit: int = 100) -> list[sqlite3.Row]:
        with self.connect() as db:
            return list(
                db.execute(
                    "SELECT * FROM shell_executions ORDER BY id DESC LIMIT ?",
                    (max(1, min(limit, 500)),),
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
                (id,category,title,content,tags_json,source,confidence,kind,created_at,updated_at)
                VALUES(:id,:category,:title,:content,:tags_json,:source,:confidence,:kind,
                       :created_at,:updated_at)""",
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

    def update_memory(self, memory_id: str, record: dict[str, Any]) -> bool:
        with self.connect() as db:
            cursor = db.execute(
                """UPDATE memories SET category=:category, title=:title, content=:content,
                   tags_json=:tags_json, source=:source, confidence=:confidence, kind=:kind,
                   state=:state, sensitivity=:sensitivity, version=:version,
                   supersedes_id=:supersedes_id, source_mission_id=:source_mission_id,
                   consent_actor=:consent_actor, updated_by=:updated_by, updated_at=:updated_at
                   WHERE id=:id""",
                record,
            )
            return cursor.rowcount > 0

    def soft_delete_memory(self, memory_id: str, updated_at: str, updated_by: str) -> bool:
        with self.connect() as db:
            cursor = db.execute(
                "UPDATE memories SET state='deleted', updated_at=?, updated_by=? WHERE id=?",
                (updated_at, updated_by, memory_id),
            )
            return cursor.rowcount > 0

    def restore_memory(self, memory_id: str, updated_at: str, updated_by: str) -> bool:
        with self.connect() as db:
            cursor = db.execute(
                "UPDATE memories SET state='active', updated_at=?, updated_by=? WHERE id=? AND state='deleted'",
                (updated_at, updated_by, memory_id),
            )
            return cursor.rowcount > 0

    def list_memory_versions(self, memory_id: str) -> list[sqlite3.Row]:
        with self.connect() as db:
            return list(
                db.execute(
                    "SELECT * FROM memory_versions WHERE memory_id=? ORDER BY version ASC",
                    (memory_id,),
                ).fetchall()
            )

    def create_memory_version(self, record: dict[str, Any]) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT INTO memory_versions
                (memory_id,version,category,title,content,tags_json,confidence,kind,state,sensitivity,change_type,changed_at,changed_by)
                VALUES(:memory_id,:version,:category,:title,:content,:tags_json,:confidence,:kind,:state,:sensitivity,:change_type,:changed_at,:changed_by)""",
                record,
            )

    def fts_available(self) -> bool:
        try:
            with self.connect() as db:
                db.execute("SELECT 1 FROM memories_fts LIMIT 1")
            return True
        except sqlite3.Error:
            return False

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
        payload = {
            "capability_id": record["capability_id"],
            "state": record["state"],
            "permission_state": record["permission_state"],
            "user_consent": record["user_consent"],
            "last_checked_at": record.get("last_checked_at"),
            "last_successful_test_at": record.get("last_successful_test_at"),
            "failure_reason": record.get("failure_reason"),
            "probe_kind": record.get("probe_kind", ""),
            "transport": record.get("transport", ""),
            "evidence_json": record.get("evidence_json"),
        }
        with self.connect() as db:
            db.execute(
                """INSERT INTO capability_checks
                (capability_id,state,permission_state,user_consent,last_checked_at,
                 last_successful_test_at,failure_reason,probe_kind,transport,evidence_json)
                VALUES(:capability_id,:state,:permission_state,:user_consent,:last_checked_at,
                       :last_successful_test_at,:failure_reason,:probe_kind,:transport,
                       :evidence_json)
                ON CONFLICT(capability_id) DO UPDATE SET
                state=excluded.state,permission_state=excluded.permission_state,
                user_consent=excluded.user_consent,last_checked_at=excluded.last_checked_at,
                last_successful_test_at=excluded.last_successful_test_at,
                failure_reason=excluded.failure_reason,probe_kind=excluded.probe_kind,
                transport=excluded.transport,evidence_json=excluded.evidence_json""",
                payload,
            )

    def record_model_usage(
        self,
        route_key: str,
        provider_id: str,
        model_id: str,
        *,
        success: bool,
        tokens: int,
        latency_ms: int,
        error: str | None,
    ) -> None:
        now = utc_now()
        with self.connect() as db:
            db.execute(
                """INSERT INTO model_usage
                (route_key,provider_id,model_id,requests,successes,failures,total_tokens,
                 total_latency_ms,last_latency_ms,last_error,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(route_key) DO UPDATE SET
                provider_id=excluded.provider_id,model_id=excluded.model_id,
                requests=model_usage.requests+1,
                successes=model_usage.successes+excluded.successes,
                failures=model_usage.failures+excluded.failures,
                total_tokens=model_usage.total_tokens+excluded.total_tokens,
                total_latency_ms=model_usage.total_latency_ms+excluded.total_latency_ms,
                last_latency_ms=excluded.last_latency_ms,
                last_error=excluded.last_error,updated_at=excluded.updated_at""",
                (
                    route_key,
                    provider_id,
                    model_id,
                    1,
                    1 if success else 0,
                    0 if success else 1,
                    max(0, tokens),
                    max(0, latency_ms),
                    max(0, latency_ms),
                    (error or "")[:300] if error else None,
                    now,
                ),
            )

    def list_model_usage(self, limit: int = 200) -> list[sqlite3.Row]:
        with self.connect() as db:
            return list(
                db.execute(
                    "SELECT * FROM model_usage ORDER BY updated_at DESC LIMIT ?",
                    (max(1, min(limit, 500)),),
                ).fetchall()
            )

    def save_model_probe(
        self, route_key: str, capability: str, passed: bool, detail: dict[str, Any]
    ) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT INTO model_probes(route_key,capability,passed,detail_json,checked_at)
                VALUES(?,?,?,?,?)
                ON CONFLICT(route_key,capability) DO UPDATE SET
                passed=excluded.passed,detail_json=excluded.detail_json,
                checked_at=excluded.checked_at""",
                (route_key, capability, 1 if passed else 0, _json(detail), utc_now()),
            )

    def get_model_probes(self, route_key: str) -> list[sqlite3.Row]:
        with self.connect() as db:
            return list(
                db.execute(
                    "SELECT * FROM model_probes WHERE route_key=? ORDER BY capability",
                    (route_key,),
                ).fetchall()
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

    def replace_knowledge_graph(
        self,
        nodes: list[dict[str, Any]],
        edges: list[dict[str, Any]],
        built_at: str,
        fingerprint: str = "",
    ) -> None:
        """Swap in a freshly built, fully bounded snapshot in one transaction."""

        with self.connect() as db:
            db.execute("DELETE FROM knowledge_edges")
            db.execute("DELETE FROM knowledge_nodes")
            db.executemany(
                """INSERT INTO knowledge_nodes
                (id,kind,title,path,summary,tags_json,evidence_json,updated_at)
                VALUES(:id,:kind,:title,:path,:summary,:tags_json,:evidence_json,:updated_at)""",
                nodes,
            )
            db.executemany(
                """INSERT INTO knowledge_edges
                (source_id,relation,target_id,evidence_json)
                VALUES(:source_id,:relation,:target_id,:evidence_json)""",
                edges,
            )
            db.execute(
                "INSERT INTO knowledge_meta(key,value) VALUES('built_at',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (built_at,),
            )
            db.execute(
                "INSERT INTO knowledge_meta(key,value) VALUES('fingerprint',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (fingerprint,),
            )

    def knowledge_nodes(self) -> list[sqlite3.Row]:
        with self.connect() as db:
            return list(
                db.execute(
                    "SELECT id,kind,title,path,summary,tags_json,evidence_json,updated_at "
                    "FROM knowledge_nodes ORDER BY id"
                ).fetchall()
            )

    def knowledge_edges(self) -> list[sqlite3.Row]:
        with self.connect() as db:
            return list(
                db.execute(
                    "SELECT source_id,relation,target_id,evidence_json "
                    "FROM knowledge_edges ORDER BY source_id,relation,target_id"
                ).fetchall()
            )

    def knowledge_meta_value(self, key: str) -> str | None:
        with self.connect() as db:
            row = db.execute("SELECT value FROM knowledge_meta WHERE key=?", (key,)).fetchone()
        return str(row[0]) if row is not None else None

    def knowledge_built_at(self) -> str | None:
        return self.knowledge_meta_value("built_at")
