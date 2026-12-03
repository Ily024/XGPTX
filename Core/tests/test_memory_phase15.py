"""Adversarial Phase 1.5 memory regression tests (offline, temp DB only)."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from xgpt_os.core.intent import IntentEngine
from xgpt_os.core.memory import MemoryManager, SensitiveDataError, register_memory_actions
from xgpt_os.core.policy import ApprovalRequired, ExecutionGateway, PolicyDenied, PolicyEngine, ApprovalManager
from xgpt_os.database import Database, utc_now
from xgpt_os.schemas import MemoryCreate


def _db(tmp_path: Path) -> Database:
    return Database(tmp_path / "state" / "xgpt.sqlite3")


@pytest.mark.parametrize("text,expected", [
    ("یادت باشه من فارسی دوست دارم", "memory.save"),
    ("این رو به خاطر بسپار", "memory.save"),
    ("من قبلاً چه زبانی رو ترجیح داده بودم؟", "memory.recall"),
    ("ترجیح زبانم رو تغییر بده", "memory.update"),
    ("حافظهام رو پاک کن", "memory.delete"),
    ("این اطلاعات رو فراموش کن", "memory.delete"),
    ("باتری گوشیم چطوره؟", "device.inspect"),
])
def test_memory_intents(text: str, expected: str) -> None:
    assert IntentEngine().analyze(text).id == expected


def test_conversation_and_recall_are_not_save() -> None:
    assert IntentEngine().analyze("این گفتگو رو ذخیره کن").id == "conversation_act"
    assert IntentEngine().analyze("یادت هست چی گفتم؟").id == "memory.recall"


def test_arabic_yeh_kaf_and_zwnj_route_to_save() -> None:
    # Arabic Yeh + ZWNJ variant
    assert IntentEngine().analyze("یادت باشه من فارسی دوست دارم".replace("ی", "ي").replace(" ", "\u200c")).id == "memory.save"


def test_secret_rejected_and_benign_allowed(tmp_path: Path) -> None:
    mm = MemoryManager(_db(tmp_path))
    with pytest.raises(SensitiveDataError):
        mm.save(MemoryCreate(title="token", content="api_key=sk-abcdefghijklmnopqrstuvwxyz012345"))
    item = mm.save(MemoryCreate(title="ترجیح", content="من فارسی دوست دارم"))
    assert item["state"] == "active" and item["version"] == 1
    assert item["sensitivity"] in ("normal", "sensitive")


def test_version_state_machine(tmp_path: Path) -> None:
    mm = MemoryManager(_db(tmp_path))
    item = mm.save(MemoryCreate(title="زبان", content="فارسی"))
    mid = item["id"]
    updated = mm.update(mid, {"content": "انگلیسی"})
    assert updated is not None and updated["version"] == 2
    versions = mm.versions(mid)
    assert [v["version"] for v in versions] == [1, 1]
    assert mm.soft_delete(mid) is True
    assert mid not in [m["id"] for m in mm.search("زبان")]
    assert mm.restore(mid) is True
    assert mid in [m["id"] for m in mm.search("زبان")]
    assert mm.delete(mid) is True
    assert mm.versions(mid) == []


def test_retrieval_ranking_and_normalization(tmp_path: Path) -> None:
    mm = MemoryManager(_db(tmp_path))
    mm.save(MemoryCreate(title="زبان", content="من فارسی دوست دارم", tags=["زبان"], category="preference"))
    mm.save(MemoryCreate(title="رنگ", content="من آبی دوست دارم", tags=["رنگ"]))
    results = mm.search("فارسی")
    assert results and "زبان" in results[0]["title"]
    assert mm.normalize_persian("يك") == "یک"
    assert mm.normalize_persian("١٢") == "۱۲"
    assert mm.normalize_persian("یادت\u200cباشه") == "یادت باشه"


def test_model_cannot_mutate_memory(tmp_path: Path) -> None:
    db = _db(tmp_path)
    gateway = ExecutionGateway(db, PolicyEngine(), ApprovalManager(db))
    register_memory_actions(gateway, MemoryManager(db))
    with pytest.raises(PolicyDenied):
        gateway.execute("memory.save", {"title": "x", "content": "y"}, actor="model")
    with pytest.raises(ApprovalRequired):
        gateway.execute("memory.save", {"title": "x", "content": "y"}, actor="user")


def test_migration_v8_to_v9(tmp_path: Path) -> None:
    path = tmp_path / "legacy" / "xgpt.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as db:
        db.executescript(
            """
            CREATE TABLE memories (
                id TEXT PRIMARY KEY, category TEXT NOT NULL, title TEXT NOT NULL,
                content TEXT NOT NULL, tags_json TEXT NOT NULL, source TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE conversations (id TEXT PRIMARY KEY, title TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
            CREATE TABLE missions (id TEXT PRIMARY KEY, conversation_id TEXT, title TEXT NOT NULL,
                intent TEXT NOT NULL, mode TEXT NOT NULL, status TEXT NOT NULL, language TEXT NOT NULL,
                task_kind TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
            CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, mission_id TEXT NOT NULL,
                role TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE mission_events (id INTEGER PRIMARY KEY AUTOINCREMENT, mission_id TEXT NOT NULL,
                event_type TEXT NOT NULL, message TEXT NOT NULL, data_json TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE approvals (id TEXT PRIMARY KEY, action_id TEXT NOT NULL, params_hash TEXT NOT NULL,
                params_json TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL);
            CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT NOT NULL, action TEXT NOT NULL,
                decision TEXT NOT NULL, details_json TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE capability_checks (capability_id TEXT PRIMARY KEY, state TEXT NOT NULL,
                permission_state TEXT NOT NULL, user_consent TEXT NOT NULL);
            PRAGMA user_version=8;
            """
        )
        db.execute(
            "INSERT INTO memories (id,category,title,content,tags_json,source,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
            ("m1", "preference", "زبان", "فارسی", "[]", "old", utc_now(), utc_now()),
        )
    database = Database(path)
    with database.connect() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 9
        cols = {r[1] for r in db.execute("PRAGMA table_info(memories)")}
        assert {"state", "sensitivity", "version", "supersedes_id"} <= cols
        row = db.execute("SELECT state, version FROM memories WHERE id='m1'").fetchone()
        assert (row["state"], row["version"]) == ("active", 1)
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "memory_versions" in tables
    # repeated init safe
    Database(path)
    with database.connect() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 9
