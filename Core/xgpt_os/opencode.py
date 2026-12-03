"""Read-only status adapter for an OpenCode server.

XGPT does not shell into OpenCode and does not expose OpenCode credentials. This
adapter reads the local service state file, verifies the recorded PID, and uses
loopback HTTP only for health/auth/catalog evidence.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx


class OpenCodeStatus:
    """Probe the real OpenCode backend without printing or storing secrets."""

    def __init__(
        self,
        state_path: Path | None = None,
        cache_seconds: float = 8.0,
        probe_legacy: bool = True,
    ):
        self.state_path = state_path or (
            Path.home() / ".local/state/opencode/service-stable.json"
        )
        self.cache_seconds = max(0.0, cache_seconds)
        self.probe_legacy = probe_legacy
        self._cache: tuple[float, dict[str, Any]] | None = None

    def snapshot(self, fresh: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        if (
            not fresh
            and self._cache is not None
            and now - self._cache[0] < self.cache_seconds
        ):
            return self._cache[1]
        report = self._probe()
        self._cache = (now, report)
        return report

    def _probe(self) -> dict[str, Any]:
        binary = shutil.which("opencode")
        report: dict[str, Any] = {
            "state": "NO_SERVICE_STATE",
            "installed": binary is not None,
            "binary_path": binary,
            "state_path": str(self.state_path),
            "integration": "typed tools only; XGPT never shells into OpenCode",
            "backend": {
                "url": None,
                "port": None,
                "pid": None,
                "process_alive": False,
                "version": None,
                "health_state": "UNKNOWN",
                "health_http_status": None,
                "auth_required": False,
                "authenticated": False,
                "models_count": None,
                "first_catalog_model": None,
            },
            "legacy_port_41814": {"reachable": False, "checked": False},
            "supervisor": {
                "runit_service": False,
                "scope": "OpenCode self-daemonizes; XGPT does not supervise it",
            },
        }
        if not self.state_path.is_file():
            return report
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            report["state"] = "INVALID_SERVICE_STATE"
            return report
        if not isinstance(state, dict):
            report["state"] = "INVALID_SERVICE_STATE"
            return report

        url = str(state.get("url") or "")
        parsed = urlsplit(url)
        allowed_hosts = {"127.0.0.1", "localhost", "::1"}
        backend = report["backend"]
        backend["url"] = url
        backend["port"] = parsed.port
        backend["pid"] = state.get("pid")
        backend["version"] = state.get("version")
        backend["process_alive"] = self._process_alive(state.get("pid"), binary)
        password = str(state.get("password") or "")
        backend["auth_required"] = bool(password)
        if parsed.hostname not in allowed_hosts or not parsed.scheme == "http":
            report["state"] = "UNSAFE_SERVICE_URL"
            return report

        try:
            with httpx.Client(
                base_url=url,
                auth=("opencode", password) if password else None,
                timeout=2.5,
                headers={"Origin": url},
            ) as client:
                health = client.get("/healthz")
                backend["health_http_status"] = health.status_code
                backend["health_state"] = "OK" if health.status_code == 200 else "HTTP_ERROR"
                if health.status_code == 200:
                    info = client.get("/api/info")
                    backend["authenticated"] = info.status_code == 200
                    if info.status_code == 200:
                        payload = info.json()
                        if isinstance(payload, dict) and payload.get("version"):
                            backend["version"] = str(payload["version"])
                    models = client.get("/api/model")
                    if models.status_code == 200:
                        payload = models.json()
                        data = payload.get("data") if isinstance(payload, dict) else None
                        if isinstance(data, list):
                            backend["models_count"] = len(data)
                            if data and isinstance(data[0], dict) and data[0].get("id"):
                                backend["first_catalog_model"] = str(data[0]["id"])
        except Exception as error:  # network failure must stay a status, not a crash
            backend["health_state"] = "UNREACHABLE"
            backend["probe_error"] = type(error).__name__

        if self.probe_legacy:
            report["legacy_port_41814"] = self._probe_legacy_port()
        svdir = Path(os.environ.get("SVDIR", "/data/data/com.termux/files/usr/var/service"))
        report["supervisor"]["runit_service"] = (svdir / "opencode").exists()
        if backend["health_state"] == "OK" and backend["authenticated"]:
            report["state"] = "AVAILABLE"
        elif backend["process_alive"]:
            report["state"] = "DEGRADED"
        else:
            report["state"] = "UNREACHABLE"
        return report

    @staticmethod
    def _process_alive(pid: Any, binary: str | None) -> bool:
        try:
            cmdline = Path("/proc", str(int(pid)), "cmdline").read_bytes()
        except (OSError, TypeError, ValueError):
            return False
        command = cmdline.replace(b"\0", b" ").decode("utf-8", errors="replace").lower()
        return "opencode" in command and "serve" in command and bool(binary)

    @staticmethod
    def _probe_legacy_port() -> dict[str, Any]:
        result: dict[str, Any] = {"reachable": False, "checked": True}
        try:
            response = httpx.get(
                "http://127.0.0.1:41814/healthz", timeout=1.0, headers={"Origin": "http://127.0.0.1:41814"}
            )
            result["reachable"] = response.status_code == 200
            result["http_status"] = response.status_code
        except Exception:
            result["http_status"] = None
        return result
