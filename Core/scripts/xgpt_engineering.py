#!/usr/bin/env python3
"""Read-only status interface for the XGPT engineering registry.

This tool never mutates the repository, the database, or the registry. It only
reads ``Core/docs/XGPT-ENGINEERING-REGISTRY.json`` and prints evidence-based
state for the terminal and OpenCode commands.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = ROOT / "Core" / "docs" / "XGPT-ENGINEERING-REGISTRY.json"
VERIFICATION_LOG = ROOT / "Core" / "docs" / "XGPT-VERIFICATION-LOG.md"

VERIFIED = "VERIFIED"
DONE_STATES = {VERIFIED}


def load_registry() -> dict:
    if not REGISTRY.exists():
        raise SystemExit(f"registry not found: {REGISTRY}")
    try:
        return json.loads(REGISTRY.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise SystemExit(f"registry is not valid JSON: {error}") from error


def git(*args: str) -> str:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return "unavailable"
    if result.returncode != 0:
        return "unavailable"
    return result.stdout.strip()


def progress(registry: dict) -> tuple[int, int, int, int]:
    total = 0
    verified = 0
    tasks_total = 0
    tasks_verified = 0
    for workstream in registry.get("workstreams", []):
        for task in workstream.get("tasks", []):
            tasks_total += 1
            if task.get("state") == VERIFIED:
                tasks_verified += 1
            for criterion in task.get("acceptance", []):
                total += 1
                if criterion.get("state") == VERIFIED:
                    verified += 1
    return verified, total, tasks_verified, tasks_total


def percent(verified: int, total: int) -> str:
    if total == 0:
        return "n/a"
    return f"{(verified / total) * 100:.1f}%"


def find_task(registry: dict, task_id: str) -> tuple[dict, dict] | tuple[None, None]:
    for workstream in registry.get("workstreams", []):
        for task in workstream.get("tasks", []):
            if task.get("id") == task_id:
                return workstream, task
    return None, None


def print_identity(registry: dict) -> None:
    print("XGPT OS — engineering registry")
    print(f"canonical root : {registry.get('canonical_root', ROOT)}")
    print(f"last updated   : {registry.get('last_updated', 'unknown')}")
    print(f"revision       : {registry.get('last_verified_revision', 'unknown')}")
    print(f"live HEAD      : {git('rev-parse', 'HEAD')}")
    print(f"branch         : {git('branch', '--show-current')}")
    dirty = git("status", "--porcelain")
    dirty_count = 0 if dirty == "unavailable" else len(dirty.splitlines())
    print(f"worktree       : {dirty_count} changed/untracked path(s)")


def cmd_status(registry: dict) -> int:
    print_identity(registry)
    verified, total, tasks_verified, tasks_total = progress(registry)
    print()
    print("verified progress")
    print(f"  acceptance criteria : {verified}/{total} ({percent(verified, total)})")
    print(f"  tasks               : {tasks_verified}/{tasks_total}")
    print()
    print("workstreams")
    for workstream in registry.get("workstreams", []):
        tasks = workstream.get("tasks", [])
        done = sum(1 for task in tasks if task.get("state") == VERIFIED)
        print(
            f"  {workstream.get('id', '?'):<3} {workstream.get('name', ''):<48}"
            f" {done}/{len(tasks):<3} {workstream.get('state', 'UNKNOWN')}"
        )
    print()
    current = registry.get("current_task")
    next_task = registry.get("next_task")
    if current:
        workstream, task = find_task(registry, current)
        if task:
            print(f"current task  : {current} — {task.get('title', '')}")
            if workstream:
                print(f"current flow  : {workstream.get('id')} {workstream.get('name', '')}")
    if next_task:
        workstream, task = find_task(registry, next_task)
        if task:
            print(f"next task     : {next_task} — {task.get('title', '')}")
            print(f"next action   : {task.get('next_action', 'see registry')}")
    blockers = registry.get("blockers", [])
    if blockers:
        print()
        print("blockers")
        for blocker in blockers:
            print(f"  - [{blocker.get('state', 'BLOCKED')}] {blocker.get('id')}: {blocker.get('text')}")
    return 0


def cmd_next(registry: dict) -> int:
    task_id = registry.get("next_task") or registry.get("current_task")
    if not task_id:
        print("No next task recorded in the registry.")
        return 0
    workstream, task = find_task(registry, task_id)
    if not task or not workstream:
        print(f"Task {task_id} is not present in the registry.")
        return 1
    print(f"Next eligible task: {task_id} — {task.get('title', '')}")
    print(f"Workstream        : {workstream.get('id')} {workstream.get('name', '')}")
    print(f"State             : {task.get('state', 'UNKNOWN')}")
    deps = task.get("dependencies") or []
    print(f"Dependencies      : {', '.join(deps) if deps else 'none'}")
    if task.get("next_action"):
        print(f"Next action       : {task['next_action']}")
    print()
    print("Acceptance criteria")
    for criterion in task.get("acceptance", []):
        print(f"  [{criterion.get('state', '?')}] {criterion.get('id')}: {criterion.get('text')}")
    blockers = task.get("blockers") or []
    if blockers:
        print()
        print("Blockers")
        for blocker in blockers:
            print(f"  - {blocker}")
    print()
    print("Follow AGENTS.md section 6: implement, test, verify, update the registry.")
    return 0


def cmd_roadmap(registry: dict) -> int:
    print("XGPT OS — master roadmap (registry view)")
    for workstream in registry.get("workstreams", []):
        print()
        print(f"[{workstream.get('id')}] {workstream.get('name', '')} — {workstream.get('state', 'UNKNOWN')}")
        for task in workstream.get("tasks", []):
            deps = task.get("dependencies") or []
            dep_text = f" deps={','.join(deps)}" if deps else ""
            print(f"  - {task.get('id')} {task.get('state', 'UNKNOWN'):<12} {task.get('title', '')}{dep_text}")
    return 0


def cmd_resume(registry: dict) -> int:
    print_identity(registry)
    print()
    current = registry.get("current_task")
    next_task = registry.get("next_task")
    print(f"current task : {current or 'none'}")
    print(f"next task    : {next_task or 'none'}")
    resume = registry.get("resume") or {}
    for key in ("summary", "unfinished", "next_action", "notes"):
        value = resume.get(key)
        if value:
            print(f"{key:<13}: {value}")
    print()
    if VERIFICATION_LOG.exists():
        lines = VERIFICATION_LOG.read_text(encoding="utf-8").splitlines()
        print("last verification log entries")
        for line in lines[-20:]:
            print(f"  {line}")
    else:
        print("verification log not found")
    print()
    print("Continue from the recorded next action; do not repeat VERIFIED work.")
    return 0


def cmd_audit(registry: dict) -> int:
    checks: list[tuple[str, bool, str]] = []
    checks.append(("git root is canonical", git("rev-parse", "--show-toplevel") == str(ROOT), str(ROOT)))
    required = [
        "Core/xgpt_os/app.py",
        "Core/xgpt_os/core/policy.py",
        "Core/xgpt_os/core/missions.py",
        "Core/xgpt_os/core/memory.py",
        "Core/xgpt_os/api/routes.py",
        "Core/frontend/src/App.tsx",
        "Core/docs/XGPT-PRODUCT-CONSTITUTION.md",
        "Core/docs/XGPT-SECURITY-INVARIANTS.md",
        "Core/docs/XGPT-ENGINEERING-REGISTRY.json",
    ]
    for relative in required:
        checks.append((f"exists {relative}", (ROOT / relative).exists(), relative))
    database = ROOT / "Core" / "xgpt_os" / "database.py"
    schema_ok = False
    if database.exists():
        text = database.read_text(encoding="utf-8")
        schema_ok = "9" in text and "user_version" in text
    checks.append(("database schema marker present", schema_ok, "database.py"))
    gateway = ROOT / "Core" / "xgpt_os" / "core" / "policy.py"
    gateway_ok = gateway.exists() and "class ExecutionGateway" in gateway.read_text(encoding="utf-8")
    checks.append(("ExecutionGateway present", gateway_ok, "policy.py"))
    memory = ROOT / "Core" / "xgpt_os" / "core" / "memory.py"
    memory_ok = memory.exists() and "model_callable=False" in memory.read_text(encoding="utf-8")
    checks.append(("memory actions are not model-callable", memory_ok, "memory.py"))
    core_dir = ROOT / "Core" / "xgpt_os"
    app_defs = sum(
        1 for path in core_dir.rglob("*.py")
        if "def create_app(" in path.read_text(encoding="utf-8", errors="ignore")
    )
    checks.append(("exactly one create_app definition", app_defs == 1, f"{app_defs} found"))
    frontend = ROOT / "Core" / "frontend"
    dashboards = [
        path for path in frontend.rglob("index.html")
        if "node_modules" not in path.parts and "dist" not in path.parts
    ]
    checks.append(("exactly one dashboard source", len(dashboards) == 1, f"{len(dashboards)} found"))
    config = ROOT / "Core" / "xgpt_os" / "config.py"
    config_text = config.read_text(encoding="utf-8") if config.exists() else ""
    db_refs = config_text.count('"xgpt.sqlite3"')
    checks.append(("exactly one database filename", db_refs == 1, f"{db_refs} found"))
    ports = {line.split("port: int =")[1].split()[0] for line in config_text.splitlines() if "port: int =" in line}
    checks.append(("single canonical API port 41813", ports == {"41813"}, ",".join(sorted(ports)) or "none"))
    print("XGPT OS — read-only structural audit")
    failures = 0
    for label, ok, detail in checks:
        status = "PASS" if ok else "FAIL"
        if not ok:
            failures += 1
        print(f"  [{status}] {label} ({detail})")
    print()
    print(f"{len(checks) - failures}/{len(checks)} checks passed")
    return 0 if failures == 0 else 1


COMMANDS = {
    "status": cmd_status,
    "next": cmd_next,
    "roadmap": cmd_roadmap,
    "resume": cmd_resume,
    "audit": cmd_audit,
}


def main(argv: list[str]) -> int:
    command = argv[1] if len(argv) > 1 else "status"
    if command in {"-h", "--help", "help"}:
        print("usage: xgpt_engineering.py [status|next|roadmap|resume|audit]")
        return 0
    handler = COMMANDS.get(command)
    if handler is None:
        print(f"unknown command: {command}", file=sys.stderr)
        print("usage: xgpt_engineering.py [status|next|roadmap|resume|audit]", file=sys.stderr)
        return 2
    return handler(load_registry())


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
