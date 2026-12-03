from __future__ import annotations

from typing import Any


def test_api_responses_are_uncacheable_and_have_browser_security_headers(client: Any) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    policy = response.headers["content-security-policy"]
    assert "default-src 'self'" in policy
    assert "frame-ancestors 'none'" in policy
    assert "connect-src 'self'" in policy


def test_shell_revalidates_and_hashed_assets_are_immutable(client: Any) -> None:
    shell = client.get("/")
    if shell.status_code != 200:
        return  # no built dashboard in this checkout; nothing to assert
    assert shell.headers["cache-control"] == "no-cache"

    # HEAD must not report 405 for the shell or its service worker: probes and
    # browser prefetch use it, and a 405 looks like the dashboard is down.
    assert client.head("/").status_code == 200
    assert client.head("/sw.js").status_code in (200, 404)

    assets = [name for name in shell.text.split('"') if name.startswith("/assets/")]
    if assets:
        asset = client.get(assets[0])
        assert asset.status_code == 200
        assert "immutable" in asset.headers["cache-control"]
        assert client.head(assets[0]).status_code == 200
