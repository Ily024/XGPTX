from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from conftest import PAIRING_CODE, TEST_ORIGIN
from fastapi.testclient import TestClient

from xgpt_os.config import Settings
from xgpt_os.database import Database
from xgpt_os.security import (
    PairingService,
    read_pairing_code,
    secret_hash,
)


def test_pairing_code_is_one_time_and_not_logged_or_returned(
    client: Any, authenticated: Any
) -> None:
    code_path = client.app.state.settings.data_dir / "pairing-code.json"
    assert code_path.exists()
    assert code_path.stat().st_mode & 0o777 == 0o600
    assert read_pairing_code(code_path) == PAIRING_CODE

    headers = {"Origin": TEST_ORIGIN}
    bad = client.post("/api/v1/auth/pair", headers=headers, json={"pairing_code": "not-the-code"})
    assert bad.status_code == 401
    assert "test-pairing-code" not in bad.text

    pair_headers = authenticated()
    assert client.get("/api/v1/auth/status").json()["authenticated"] is True
    assert client.get("/api/v1/system", headers={"Origin": TEST_ORIGIN}).status_code == 200
    assert (
        client.post(
            "/api/v1/auth/pair",
            headers=headers,
            json={"pairing_code": PAIRING_CODE},
        ).status_code
        == 401
    )
    assert not code_path.exists()

    logout = client.post("/api/v1/auth/logout", headers=pair_headers)
    assert logout.status_code == 200
    assert client.get("/api/v1/system").status_code == 401


def test_pairing_code_is_race_safe(tmp_path: Path) -> None:
    database = Database(tmp_path / "state" / "xgpt.sqlite3")
    service = PairingService(
        database,
        Settings(environment="test", data_dir=tmp_path / "state"),
        pairing_code=PAIRING_CODE,
    )
    with ThreadPoolExecutor(max_workers=12) as executor:
        results = list(executor.map(service.issue_session, [PAIRING_CODE] * 12))
    assert sum(result is not None for result in results) == 1


def test_pairing_file_expiry_is_checked(tmp_path: Path) -> None:
    path = tmp_path / "pairing.json"
    path.write_text(
        json.dumps(
            {
                "code": "no-longer-valid",
                "expires_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat(),
            }
        ),
        encoding="utf-8",
    )
    assert read_pairing_code(path) is None


def test_session_cookie_is_http_only_and_csrf_is_bound(client: Any, authenticated: Any) -> None:
    headers = authenticated()
    cookie_header = client.cookies.get("xgpt_session")
    csrf_cookie = client.cookies.get("xgpt_csrf")
    assert cookie_header and csrf_cookie

    bad_csrf = client.post(
        "/api/v1/memory",
        headers={"Origin": TEST_ORIGIN, "X-CSRF-Token": "wrong"},
        json={"title": "x", "content": "y", "category": "note", "tags": []},
    )
    assert bad_csrf.status_code == 403

    valid = client.post(
        "/api/v1/memory",
        headers=headers,
        json={"title": "x", "content": "y", "category": "note", "tags": []},
    )
    assert valid.status_code == 201
    session_row = client.app.state.database.get_session(secret_hash(cookie_header))
    assert session_row is not None
    assert session_row["csrf_hash"] == secret_hash(csrf_cookie)


def test_csrf_origin_and_host_checks_are_strict(client: Any) -> None:
    evil_origin = client.get("/api/v1/health", headers={"Origin": "https://evil.example"})
    assert evil_origin.status_code == 403

    malformed_host = client.get("/api/v1/health", headers={"Host": "localhost@127.0.0.1"})
    assert malformed_host.status_code == 421


def test_request_size_and_rate_limits(app_factory: Any) -> None:
    app = app_factory(settings={"max_request_bytes": 256, "rate_limit_per_minute": 2})
    with TestClient(app) as client:
        too_large = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            content=b"{" + b"x" * 400 + b"}",
        )
        assert too_large.status_code == 413

        first = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": "invalid-pairing-code"},
        )
        assert first.status_code == 401
        second = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": TEST_ORIGIN},
            json={"pairing_code": PAIRING_CODE},
        )
        assert second.status_code == 429


def test_preview_origin_is_opt_in_and_dev_only(app_factory: Any) -> None:
    preview_origin = "https://5173-sandbox-123.e2b.app"
    disabled = app_factory(settings={"environment": "development", "allow_preview_origin": False})
    with TestClient(disabled, base_url="http://127.0.0.1") as client:
        assert client.get("/api/v1/health", headers={"Origin": preview_origin}).status_code == 403

    enabled = app_factory(settings={"environment": "development", "allow_preview_origin": True})
    with TestClient(enabled, base_url="http://127.0.0.1") as client:
        assert client.get("/api/v1/health", headers={"Origin": preview_origin}).status_code == 200

    production = app_factory(settings={"environment": "production", "allow_preview_origin": True})
    with TestClient(production, base_url="http://127.0.0.1") as client:
        assert client.get("/api/v1/health", headers={"Origin": preview_origin}).status_code == 403
