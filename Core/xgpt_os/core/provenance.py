"""Read-only source provenance for the Brain / Project DNA surface.

The snapshot is derived from the live git worktree, the product version, the
runtime database's ``user_version``, and the presence of canonical modules. It
never runs project code, reads credentials, or exposes absolute paths.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from xgpt_os import __version__

REPO_ROOT = Path(__file__).resolve().parents[3]
GIT_TIMEOUT_SECONDS = 2.0
MAX_BRANCH = 120
SAFE_REVISION = re.compile(r"^[0-9a-f]{7,40}$")

CANONICAL_MODULES = (
    "Core/xgpt_os/app.py",
    "Core/xgpt_os/core/policy.py",
    "Core/xgpt_os/core/missions.py",
    "Core/xgpt_os/core/memory.py",
    "Core/xgpt_os/api/routes.py",
    "Core/frontend/src/App.tsx",
)


def _git(*args: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def _schema_version(database: Any) -> int | None:
    if database is None:
        return None
    try:
        with database.connect() as connection:
            row = connection.execute("PRAGMA user_version").fetchone()
    except Exception:
        return None
    if row is None:
        return None
    try:
        return int(row[0])
    except (TypeError, ValueError):
        return None


def _canonical_modules() -> list[dict[str, Any]]:
    return [
        {"path": relative, "present": (REPO_ROOT / relative).is_file()}
        for relative in CANONICAL_MODULES
    ]


def snapshot(database: Any = None) -> dict[str, Any]:
    """Return a bounded, secret-free provenance record."""

    revision = _git("rev-parse", "HEAD")
    if revision is not None and not SAFE_REVISION.fullmatch(revision):
        revision = None
    branch = _git("branch", "--show-current")
    if branch is not None:
        branch = branch[:MAX_BRANCH]
    dirty = _git("status", "--porcelain")
    modules = _canonical_modules()
    return {
        "source": "git+filesystem read-only",
        "product_version": __version__,
        "revision": revision,
        "short_revision": revision[:12] if revision else None,
        "branch": branch or None,
        "dirty": None if dirty is None else bool(dirty),
        "dirty_paths": None if dirty is None else len(dirty.splitlines()),
        "schema_version": _schema_version(database),
        "canonical_core": "Core/xgpt_os/app.py",
        "canonical_modules": modules,
        "canonical_modules_present": sum(1 for item in modules if item["present"]),
        "canonical_modules_total": len(modules),
    }
