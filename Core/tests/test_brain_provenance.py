from __future__ import annotations

import json
import subprocess
from typing import Any

from xgpt_os.core import provenance


def _git_head() -> str | None:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=provenance.REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def test_snapshot_is_bounded_relative_and_secret_free() -> None:
    snapshot = provenance.snapshot()

    assert snapshot["source"] == "git+filesystem read-only"
    assert snapshot["product_version"]
    assert snapshot["revision"] == _git_head()
    if snapshot["revision"]:
        assert 7 <= len(snapshot["revision"]) <= 40
        assert snapshot["short_revision"] == snapshot["revision"][:12]
    assert snapshot["schema_version"] is None
    assert snapshot["canonical_core"] == "Core/xgpt_os/app.py"
    assert snapshot["canonical_modules_total"] == len(provenance.CANONICAL_MODULES)
    assert snapshot["canonical_modules_present"] == snapshot["canonical_modules_total"]
    assert all(item["present"] for item in snapshot["canonical_modules"])

    encoded = json.dumps(snapshot, ensure_ascii=False)
    assert str(provenance.REPO_ROOT) not in encoded
    assert "API_KEY" not in encoded
    assert "TOKEN" not in encoded


def test_brain_api_reports_live_schema_and_revision(
    client: Any, authenticated: Any
) -> None:
    headers = authenticated()
    response = client.get("/api/v1/brain", headers=headers)

    assert response.status_code == 200, response.text
    source = response.json()["source"]
    assert source["source"] == "git+filesystem read-only"
    assert source["schema_version"] == 9
    assert source["revision"] == _git_head()
    assert source["canonical_core"] == "Core/xgpt_os/app.py"
    assert source["canonical_modules_present"] == source["canonical_modules_total"]

    encoded = json.dumps(source, ensure_ascii=False)
    assert str(provenance.REPO_ROOT) not in encoded
    assert "API_KEY" not in encoded
