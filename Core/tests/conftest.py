from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from xgpt_os.app import create_app
from xgpt_os.config import Settings

PAIRING_CODE = "test-pairing-code-92"
TEST_ORIGIN = "http://testserver"


@pytest.fixture
def app_factory(tmp_path: Path) -> Callable[..., Any]:
    counter = 0

    def factory(**overrides: Any) -> Any:
        nonlocal counter
        counter += 1
        setting_values = {
            "environment": "test",
            "data_dir": tmp_path / f"state-{counter}",
            **overrides.pop("settings", {}),
        }
        settings = Settings(**setting_values)
        return create_app(settings, pairing_code=PAIRING_CODE, **overrides)

    return factory


@pytest.fixture
def app(app_factory: Callable[..., Any]) -> Any:
    return app_factory()


@pytest.fixture
def client(app: Any) -> Any:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def authenticated(client: Any) -> Callable[[str], dict[str, str]]:
    def pair(origin: str = TEST_ORIGIN) -> dict[str, str]:
        response = client.post(
            "/api/v1/auth/pair",
            headers={"Origin": origin},
            json={"pairing_code": PAIRING_CODE},
        )
        assert response.status_code == 200, response.text
        csrf = client.cookies.get("xgpt_csrf")
        assert csrf
        return {"Origin": origin, "X-CSRF-Token": csrf}

    return pair
