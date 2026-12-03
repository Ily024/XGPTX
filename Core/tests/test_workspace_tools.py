from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from xgpt_os.core.policy import ApprovalManager, ApprovalRequired, ExecutionGateway, PolicyEngine
from xgpt_os.core.tools import WorkspaceTools, tool_registry
from xgpt_os.database import Database


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    (root / "Core" / "xgpt_os").mkdir(parents=True)
    (root / "Core" / "README.md").write_text("# XGPT\nreal content\n", encoding="utf-8")
    (root / "Core" / "xgpt_os" / "module.py").write_text(
        "def autonomous():\n    return 'autopilot'\n", encoding="utf-8"
    )
    (root / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (root / "Core" / ".env").write_text("SECRET=2\n", encoding="utf-8")
    return root


@pytest.fixture
def gateway(tmp_path: Path) -> ExecutionGateway:
    database = Database(tmp_path / "state" / "xgpt.db")
    database.initialize()
    return ExecutionGateway(database, PolicyEngine(), ApprovalManager(database))


@pytest.fixture
def tools(project: Path, tmp_path: Path) -> WorkspaceTools:
    return WorkspaceTools(project, tmp_path / "state")


def test_read_returns_real_content_and_hash(tools: WorkspaceTools) -> None:
    result = tools.read({"path": "Core/README.md", "max_bytes": 1_024})
    assert result["content"].startswith("# XGPT")
    assert result["sha256"] == hashlib.sha256(b"# XGPT\nreal content\n").hexdigest()
    assert result["truncated"] is False


def test_path_traversal_and_secrets_are_rejected(tools: WorkspaceTools) -> None:
    for path in ("../outside", "/etc/passwd", "Core/.env", ".env"):
        with pytest.raises(ValueError):
            tools.read({"path": path, "max_bytes": 1_024})


def test_list_filters_secret_files(tools: WorkspaceTools) -> None:
    result = tools.list({"path": "Core", "limit": 50})
    names = {entry["name"] for entry in result["entries"]}
    assert "README.md" in names
    assert ".env" not in names


def test_search_finds_literal_code(tools: WorkspaceTools) -> None:
    result = tools.search({"query": "autopilot", "include": "*.py", "max_results": 10})
    assert result["results"]
    assert result["results"][0]["path"].endswith("module.py")


def test_write_requires_matching_hash_and_keeps_backup(tools: WorkspaceTools) -> None:
    original = b"# XGPT\nreal content\n"
    digest = hashlib.sha256(original).hexdigest()
    result = tools.write(
        {"path": "Core/README.md", "content": "# changed\n", "expected_sha256": digest}
    )
    assert result["backup"] is not None
    assert Path(result["backup"]).read_bytes() == original
    assert Path(tools.root / "Core/README.md").read_text(encoding="utf-8") == "# changed\n"

    with pytest.raises(RuntimeError):
        tools.write(
            {"path": "Core/README.md", "content": "x", "expected_sha256": digest}
        )


def test_test_runner_uses_bounded_argv(tmp_path: Path) -> None:
    root = tmp_path / "project"
    python = root / "Core" / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("#!/bin/sh\necho '3 passed in 0.01s'\nexit 0\n", encoding="utf-8")
    python.chmod(0o755)
    tools = WorkspaceTools(root, tmp_path / "state")
    result = tools.run_tests({"target": "tests/test_intent.py", "timeout_ms": 5_000})
    assert result["ok"] is True
    assert "3 passed" in result["summary"]


def test_gateway_registration_and_approval_flow(
    tools: WorkspaceTools, gateway: ExecutionGateway
) -> None:
    tools.register(gateway)
    ids = set(gateway.actions)
    assert {
        "workspace.file.read",
        "workspace.file.list",
        "workspace.code.search",
        "workspace.git.status",
        "workspace.test.run",
        "workspace.file.write",
        "workspace.frontend.build",
    } <= ids

    with pytest.raises(ApprovalRequired):
        gateway.execute("workspace.test.run", {"timeout_ms": 5_000}, actor="user")

    # Rebuilding the dashboard is a real state change, so it must always ask.
    with pytest.raises(ApprovalRequired):
        gateway.execute("workspace.frontend.build", {}, actor="user")

    registry = {item["id"]: item for item in tool_registry(gateway)}
    assert registry["workspace.file.read"]["risk"] == "LOW"
    assert registry["workspace.file.write"]["requires_approval"] is True
    assert registry["workspace.file.write"]["backend"] == "execution_gateway"


def test_frontend_build_runs_the_project_script_and_reports_assets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "project"
    frontend = root / "Core" / "frontend"
    (frontend / "dist" / "assets").mkdir(parents=True)
    (frontend / "package.json").write_text('{"scripts": {"build": "vite build"}}', encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    npm = bin_dir / "npm"
    npm.write_text(
        "#!/bin/sh\n"
        "set -e\n"
        "[ \"$1\" = run ] && [ \"$2\" = build ] || { echo 'unexpected argv' >&2; exit 9; }\n"
        "printf 'vite v6 building\\n'\n"
        "printf 'dist/assets/index-abc.js  492 kB\\n'\n"
        "printf 'built in 473ms\\n'\n",
        encoding="utf-8",
    )
    npm.chmod(0o755)
    (frontend / "dist" / "assets" / "index-abc.js").write_text("x", encoding="utf-8")
    (frontend / "dist" / "index.html").write_text("<html></html>", encoding="utf-8")
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")

    tools = WorkspaceTools(root, tmp_path / "state")
    result = tools.build_frontend({})

    assert result["ok"] is True
    assert result["exit_code"] == 0
    assert "built in" in result["summary"]
    assert result["assets"] == ["index-abc.js"]
    assert result["dist_index"] is True

    with pytest.raises(ValueError):
        tools.build_frontend({"command": "rm -rf /"})


def test_frontend_build_without_npm_is_an_honest_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "project"
    (root / "Core" / "frontend").mkdir(parents=True)
    (root / "Core" / "frontend" / "package.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))

    result = WorkspaceTools(root, tmp_path / "state").build_frontend({})

    assert result["ok"] is False
    assert result["exit_code"] == 127
    assert "npm not found" in result["summary"]
