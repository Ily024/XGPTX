"""SPA fallback must never mask unrouted API paths.

Regression: unknown ``/api/v1/*`` used to answer 200 + index.html, so
health probes and client fetches read the SPA shell as success.
"""

from __future__ import annotations

from typing import Any


def test_unknown_api_path_is_json_404(client: Any) -> None:
    response = client.get("/api/v1/definitely-not-a-route")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"detail": "Not Found"}


def test_unknown_api_path_does_not_serve_spa(client: Any) -> None:
    response = client.get("/api/v1/models/unknown-subtree")
    assert response.status_code == 404
    assert "<html" not in response.text.lower()


def test_spa_routes_still_serve_html(client: Any) -> None:
    response = client.get("/some/spa/path")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")


def test_healthz_still_json(client: Any) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] in {"ok", "degraded"}


def test_known_api_route_wins_over_fallback(client: Any, authenticated: Any) -> None:
    headers = authenticated()
    response = client.get("/api/v1/actions", headers=headers)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
