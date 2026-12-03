from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from xgpt_os.opencode import OpenCodeStatus


class _Response:
    def __init__(self, status_code: int, payload: Any = None):
        self.status_code = status_code
        self._payload = payload

    def json(self) -> Any:
        return self._payload


class _Client:
    calls: list[str] = []

    def __init__(self, **kwargs: Any):
        self.kwargs = kwargs

    def __enter__(self) -> "_Client":
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def get(self, path: str) -> _Response:
        self.calls.append(path)
        if path == "/healthz":
            return _Response(200)
        if path == "/api/info":
            return _Response(200, {"version": "9.9.9", "pid": 4242})
        if path == "/api/model":
            return _Response(200, {"data": [{"id": "provider/model-a"}, {"id": "provider/model-b"}]})
        return _Response(404)


def test_opencode_status_uses_service_state_and_never_returns_password(
    tmp_path: Path, monkeypatch: Any
) -> None:
    state_path = tmp_path / "service-stable.json"
    state_path.write_text(
        json.dumps(
            {
                "id": "id",
                "url": "http://127.0.0.1:52031",
                "pid": 4242,
                "version": "2.3.2",
                "password": "super-secret",
            }
        ),
        encoding="utf-8",
    )
    _Client.calls = []
    monkeypatch.setattr("xgpt_os.opencode.httpx.Client", _Client)
    monkeypatch.setattr(OpenCodeStatus, "_process_alive", staticmethod(lambda *args: True))

    report = OpenCodeStatus(state_path=state_path, probe_legacy=False).snapshot(fresh=True)

    assert report["state"] == "AVAILABLE"
    assert report["backend"]["url"] == "http://127.0.0.1:52031"
    assert report["backend"]["port"] == 52031
    assert report["backend"]["pid"] == 4242
    assert report["backend"]["authenticated"] is True
    assert report["backend"]["models_count"] == 2
    assert report["backend"]["first_catalog_model"] == "provider/model-a"
    assert report["backend"]["version"] == "9.9.9"
    assert "super-secret" not in json.dumps(report)
    assert _Client.calls == ["/healthz", "/api/info", "/api/model"]


def test_opencode_status_rejects_non_loopback_urls(tmp_path: Path) -> None:
    state_path = tmp_path / "service-stable.json"
    state_path.write_text(
        json.dumps({"url": "http://example.com:52031", "password": "secret"}),
        encoding="utf-8",
    )
    report = OpenCodeStatus(state_path=state_path, probe_legacy=False).snapshot(fresh=True)
    assert report["state"] == "UNSAFE_SERVICE_URL"
    assert "secret" not in json.dumps(report)


def test_opencode_endpoint_is_session_protected(client: Any, authenticated: Any, tmp_path: Path) -> None:
    assert client.get("/api/v1/opencode").status_code == 401

    client.app.state.opencode_status = OpenCodeStatus(
        state_path=tmp_path / "missing.json", probe_legacy=False
    )
    headers = authenticated()
    response = client.get("/api/v1/opencode?fresh=true", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "NO_SERVICE_STATE"
    assert body["installed"] is True or body["installed"] is False
    assert "password" not in json.dumps(body).lower()
