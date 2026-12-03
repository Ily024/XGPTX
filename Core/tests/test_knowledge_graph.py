from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from xgpt_os.database import Database, utc_now
from xgpt_os.core.knowledge import (
    MAX_FILES,
    MAX_FILE_BYTES,
    MAX_RESPONSE,
    MAX_SYMBOLS,
    KnowledgeGraph,
)

SECRET = "SUPERSECRET-DO-NOT-EXPOSE-9283"


def _write(root: Path, relative: str, text: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    _write(
        root,
        "Core/xgpt_os/core/service.py",
        '"""Service module."""\n'
        "from xgpt_os.core import helper\n\n"
        "def build_service(name):\n"
        '    """Build a service."""\n'
        "    return helper.helper_fn(name)\n\n"
        "class Service:\n"
        "    def run(self):\n"
        "        return build_service('x')\n",
    )
    _write(root, "Core/xgpt_os/core/helper.py", "def helper_fn(name):\n    return name\n")
    _write(
        root,
        "Core/tests/test_service.py",
        "from xgpt_os.core.service import build_service\n\n"
        "def test_build_service_uses_helper():\n"
        '    """Covers build_service."""\n'
        "    assert build_service('x') == 'x'\n",
    )
    _write(
        root,
        "Core/frontend/src/Panel.tsx",
        "import { thing } from './util';\n"
        "export function Panel() { return thing; }\n"
        "export default function OtherPanel() { return null; }\n",
    )
    _write(root, "Core/frontend/src/util.ts", "export const thing = 1;\n")
    _write(root, "Core/docs/NOTES.md", "# Notes\nProject knowledge graph notes.\n")
    _write(root, "Installer.py", "def install():\n    return True\n")
    _write(root, "request.py", "def request():\n    return True\n")
    return root


@pytest.fixture
def graph(tmp_path: Path, project: Path) -> tuple[Database, KnowledgeGraph]:
    database = Database(tmp_path / "state" / "kg.sqlite3")
    now = utc_now()
    database.create_memory(
        {
            "id": "mem-1",
            "category": "project",
            "title": "Service decision",
            "content": "build_service uses helper; API_KEY=" + SECRET,
            "tags_json": json.dumps(["service", "build_service"]),
            "source": "explicit_user_save",
            "confidence": 0.9,
            "kind": "user",
            "created_at": now,
            "updated_at": now,
        }
    )
    database.add_audit(
        "user",
        "memory.save",
        "ALLOW",
        {
            "memory_id": "mem-1",
            "api_key": SECRET,
            "command": "env",
            "output": "TOKEN=" + SECRET,
            "reason": "user approved build_service note",
        },
    )
    return database, KnowledgeGraph(database, project_root=project)


def test_knowledge_tables_are_created_and_version_chain_stays_intact(tmp_path: Path) -> None:
    path = tmp_path / "private" / "kg.sqlite3"
    database = Database(path)
    now = utc_now()
    database.create_conversation(
        {
            "id": "conv-1",
            "title": "survives",
            "owner_token_hash": None,
            "created_at": now,
            "updated_at": now,
        }
    )
    database.save_capability_check(
        {
            "capability_id": "termux.runtime",
            "state": "AVAILABLE",
            "permission_state": "GRANTED",
            "user_consent": "NOT_REQUESTED",
            "probe_kind": "native",
            "transport": "termux",
            "evidence_json": json.dumps({"ok": True}),
        }
    )
    with database.connect() as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert {"knowledge_nodes", "knowledge_edges", "knowledge_meta"} <= tables
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 9
        # Simulate an older snapshot that lacks the new tables.
        connection.execute("DROP TABLE knowledge_nodes")
        connection.execute("DROP TABLE knowledge_edges")
        connection.execute("DROP TABLE knowledge_meta")
        connection.execute("PRAGMA user_version=6")

    reopened = Database(path)
    with reopened.connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 9
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert {"knowledge_nodes", "knowledge_edges", "knowledge_meta"} <= tables
    assert reopened.get_conversation("conv-1") is not None
    assert json.loads(reopened.get_capability_check("termux.runtime")["evidence_json"]) == {
        "ok": True
    }


def test_build_derives_real_file_symbol_test_decision_memory_nodes(
    graph: tuple[Database, KnowledgeGraph],
) -> None:
    database, knowledge = graph
    summary = knowledge.build()
    nodes = {node["id"]: node for node in knowledge.snapshot(MAX_RESPONSE)["nodes"]}
    rows = {row["id"]: row for row in database.knowledge_nodes()}
    by_kind: dict[str, list[dict[str, Any]]] = {}
    for node in rows.values():
        by_kind.setdefault(node["kind"], []).append(node)

    assert {"file", "symbol", "test", "decision", "memory"} <= set(by_kind)
    assert any(row["path"] == "Core/xgpt_os/core/service.py" for row in by_kind["file"])
    assert any(row["title"] == "build_service" for row in by_kind["symbol"])
    assert any(row["title"] == "test_build_service_uses_helper" for row in by_kind["test"])
    assert any(row["id"] == "decision:audit:1" for row in by_kind["decision"])
    assert any(row["id"] == "memory:mem-1" for row in by_kind["memory"])
    assert all(len(row["summary"]) <= 400 for row in rows.values())

    relations = {edge["relation"] for edge in database.knowledge_edges()}
    assert {"defines", "imports", "tests", "informs", "mentions"} <= relations
    assert summary["node_count"] == len(rows)
    assert summary["relations"]["defines"] >= 1
    assert nodes  # bounded response still contains real nodes


def test_forbidden_binary_and_oversized_files_are_skipped(
    tmp_path: Path, project: Path
) -> None:
    forbidden = {
        ".env": "API_KEY=leak",
        "Core/xgpt_os/secrets.py": "secret = 'leak'",
        "Core/xgpt_os/credentials.json": '{"password": "leak"}',
        "Core/xgpt_os/.git/config": "url = leak",
        "Core/xgpt_os/.venv/lib/evil.py": "leak = True",
        "Core/xgpt_os/node_modules/pkg/x.ts": "export const leak = 1;",
        "Core/xgpt_os/dist/bundle.js": "leak",
        "Core/xgpt_os/data.db": "leak",
        "Core/xgpt_os/binary.py": "def broken():\x00\n    pass\n",
        "Core/xgpt_os/huge.py": "# " + "x" * (MAX_FILE_BYTES + 10),
    }
    for relative, content in forbidden.items():
        _write(project, relative, content)

    database = Database(tmp_path / "skip.sqlite3")
    knowledge = KnowledgeGraph(database, project_root=project)
    knowledge.build()
    paths = {row["path"] for row in database.knowledge_nodes()}
    for relative in forbidden:
        assert relative not in paths
    assert not any("leak" in path for path in paths)
    stored = json.dumps([dict(row) for row in database.knowledge_nodes()], ensure_ascii=False)
    assert "API_KEY=leak" not in stored
    assert "Core/xgpt_os/core/service.py" in paths


def test_search_ranks_real_matches_and_bounds_every_response(
    graph: tuple[Database, KnowledgeGraph],
) -> None:
    _, knowledge = graph
    knowledge.build()
    result = knowledge.search("build_service", 500)
    assert result["total"] >= 1
    assert len(result["results"]) <= MAX_RESPONSE
    assert result["truncated"] in {True, False}
    top = result["results"][0]
    assert "build_service" in top["title"].lower()
    assert top["summary"] and top["score"] > 0
    scores = [item["score"] for item in result["results"]]
    assert scores == sorted(scores, reverse=True)

    node_ids = {node["id"] for node in knowledge.snapshot(MAX_RESPONSE)["nodes"]}
    node_ids |= {row["id"] for row in knowledge.database.knowledge_nodes()}
    for item in result["results"]:
        assert all(related["id"] in node_ids for related in item["related"])
        assert len(item["related"]) <= 8

    snapshot = knowledge.snapshot(500)
    assert len(snapshot["nodes"]) <= MAX_RESPONSE
    assert len(snapshot["edges"]) <= MAX_RESPONSE
    assert {edge["source"] for edge in snapshot["edges"]} <= {
        node["id"] for node in snapshot["nodes"]
    }
    assert knowledge.search("", 50)["results"] == []


def test_scan_and_symbol_caps_are_enforced(tmp_path: Path, project: Path) -> None:
    for index in range(MAX_FILES + 40):
        _write(
            project,
            f"Core/xgpt_os/generated/mod_{index}.py",
            "".join(f"def fn_{index}_{number}():\n    return {number}\n" for number in range(4)),
        )
    database = Database(tmp_path / "caps.sqlite3")
    knowledge = KnowledgeGraph(database, project_root=project)
    knowledge.build()
    rows = list(database.knowledge_nodes())
    assert sum(row["kind"] == "file" for row in rows) <= MAX_FILES
    assert sum(row["kind"] in {"symbol", "test"} for row in rows) <= MAX_SYMBOLS
    assert len(rows) <= MAX_FILES + MAX_SYMBOLS + 20 + 50
    assert len(list(database.knowledge_edges())) <= 5_000


def test_ensure_built_rebuilds_on_source_changes_and_stays_stable_otherwise(
    graph: tuple[Database, KnowledgeGraph], project: Path
) -> None:
    database, knowledge = graph
    knowledge.build()
    first_fingerprint = database.knowledge_meta_value("fingerprint")
    first_built_at = database.knowledge_built_at()
    assert first_fingerprint
    assert first_built_at

    knowledge.ensure_built()
    assert database.knowledge_built_at() == first_built_at

    _write(
        project,
        "Core/xgpt_os/core/fresh_module.py",
        "def fresh_marker():\n    return 1\n",
    )
    knowledge.ensure_built()
    assert database.knowledge_meta_value("fingerprint") != first_fingerprint
    assert any(row["title"] == "fresh_marker" for row in database.knowledge_nodes())
    assert knowledge.search("fresh_marker", 50)["results"]


def test_no_raw_secrets_reach_graph_or_search(
    graph: tuple[Database, KnowledgeGraph],
) -> None:
    database, knowledge = graph
    knowledge.build()
    snapshot = knowledge.snapshot(MAX_RESPONSE)
    search = knowledge.search(SECRET.lower(), MAX_RESPONSE)
    payload = json.dumps({"snapshot": snapshot, "search": search}, ensure_ascii=False)
    assert SECRET not in payload
    stored = json.dumps([dict(row) for row in database.knowledge_nodes()], ensure_ascii=False)
    assert SECRET not in stored
    assert "[REDACTED]" in stored


def test_brain_graph_and_search_api_require_auth_and_stay_bounded(
    client: Any, authenticated: Any
) -> None:
    for path in ("/api/v1/brain/graph", "/api/v1/brain/search?q=create_app"):
        denied = client.get(path)
        assert denied.status_code in {401, 403}

    headers = authenticated()
    brain = client.get("/api/v1/brain", headers=headers)
    assert brain.status_code == 200, brain.text
    assert brain.json()["knowledge_graph"]["node_count"] > 0

    graph = client.get("/api/v1/brain/graph?limit=500", headers=headers)
    assert graph.status_code == 200, graph.text
    body = graph.json()
    assert len(body["nodes"]) <= MAX_RESPONSE
    assert len(body["edges"]) <= MAX_RESPONSE
    assert any(node["kind"] == "file" for node in body["nodes"])

    search = client.get("/api/v1/brain/search?q=create_app&limit=500", headers=headers)
    assert search.status_code == 200, search.text
    results = search.json()["results"]
    assert 1 <= len(results) <= MAX_RESPONSE
    assert any("create_app" in item["title"] for item in results)
    assert all(item["summary"] for item in results)
    assert SECRET not in search.text


def test_docstring_and_source_secrets_are_redacted(tmp_path: Path) -> None:
    """A credential inside indexed source must never reach the brain API.

    Regression for the integration audit: the module-docstring, function-
    docstring and TypeScript extractors called the raw `_snippet` instead of
    `_safe_snippet`, so a `gsk_…` key sitting in a docstring or source line
    was served verbatim by /brain/graph and /brain/search.
    """

    root = tmp_path / "project"
    fake_key = "gsk_Abc123Def456Ghi789Jkl012Mno345"
    _write(
        root,
        "Core/xgpt_os/core/leaky.py",
        f'"""Leaky module mentioning {fake_key} inline."""\n'
        "def leaky():\n"
        f'    """Docstring with {fake_key} again."""\n'
        f"    return {fake_key!r}\n",
    )
    _write(
        root,
        "Core/frontend/src/Leaky.tsx",
        f'export const KEY = "{fake_key}";\n'
        "export function Leaky() { return null; }\n",
    )
    database = Database(tmp_path / "state" / "leak.sqlite3")
    knowledge = KnowledgeGraph(database, project_root=root)
    knowledge.build()
    snapshot = knowledge.snapshot(MAX_RESPONSE)
    search = knowledge.search("leaky", MAX_RESPONSE)
    payload = json.dumps({"snapshot": snapshot, "search": search}, ensure_ascii=False)
    assert fake_key not in payload
    stored = json.dumps(
        [dict(row) for row in database.knowledge_nodes()], ensure_ascii=False
    )
    assert fake_key not in stored
    assert "[REDACTED]" in stored
