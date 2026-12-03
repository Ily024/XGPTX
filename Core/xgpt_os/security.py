from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import threading
import time
from collections import OrderedDict, deque
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from xgpt_os.config import Settings, default_origins
from xgpt_os.database import Database

SESSION_COOKIE = "xgpt_session"
CSRF_COOKIE = "xgpt_csrf"
CSRF_HEADER = "x-csrf-token"
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def secret_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def constant_time_equal(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


class PairingService:
    def __init__(
        self,
        database: Database,
        settings: Settings,
        pairing_code: str | None = None,
        pairing_code_path: Path | None = None,
    ):
        self.database = database
        self.settings = settings
        self.pairing_code = pairing_code or secrets.token_urlsafe(18)
        self._pairing_hash = secret_hash(self.pairing_code)
        self._expires_at = datetime.now(UTC) + timedelta(seconds=settings.pairing_ttl_seconds)
        self._used = False
        self._lock = threading.Lock()
        self._pairing_code_path = pairing_code_path
        if pairing_code_path is not None:
            self._write_pairing_file()

    def _write_pairing_file(self) -> None:
        assert self._pairing_code_path is not None
        path = self._pairing_code_path
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            path.parent.chmod(0o700)
        except OSError:
            pass
        payload = json.dumps(
            {"code": self.pairing_code, "expires_at": self._expires_at.isoformat()},
            separators=(",", ":"),
        )
        descriptor, temporary_path = tempfile.mkstemp(prefix=".pairing-", dir=path.parent)
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as pairing_file:
                pairing_file.write(payload)
                pairing_file.flush()
                os.fsync(pairing_file.fileno())
            os.replace(temporary_path, path)
            try:
                path.chmod(0o600)
            except OSError:
                pass
        finally:
            try:
                os.unlink(temporary_path)
            except FileNotFoundError:
                pass

    def issue_session(self, candidate: str) -> tuple[str, str, datetime] | None:
        with self._lock:
            if self._used or datetime.now(UTC) >= self._expires_at:
                return None
            if not constant_time_equal(secret_hash(candidate), self._pairing_hash):
                return None
            session_token = secrets.token_urlsafe(32)
            csrf_token = secrets.token_urlsafe(32)
            expires_at = datetime.now(UTC) + timedelta(seconds=self.settings.session_ttl_seconds)
            self.database.create_session(
                secret_hash(session_token), secret_hash(csrf_token), expires_at.isoformat()
            )
            self._used = True
            if self._pairing_code_path is not None:
                try:
                    self._pairing_code_path.unlink()
                except FileNotFoundError:
                    pass
            return session_token, csrf_token, expires_at


def read_pairing_code(path: Path) -> str | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        code = payload.get("code") if isinstance(payload, dict) else None
        expires_at = payload.get("expires_at") if isinstance(payload, dict) else None
        expiry = datetime.fromisoformat(expires_at) if isinstance(expires_at, str) else None
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    if (
        not isinstance(code, str)
        or expiry is None
        or expiry.tzinfo is None
        or expiry <= datetime.now(UTC)
    ):
        return None
    return code


async def require_session(request: Request) -> dict[str, str]:
    database: Database = request.app.state.database
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required")
    token_digest = secret_hash(token)
    row = database.get_session(token_digest)
    if row is None:
        raise HTTPException(status_code=401, detail="Session is invalid or revoked")
    expires_at = datetime.fromisoformat(row["expires_at"])
    if expires_at <= datetime.now(UTC):
        database.revoke_session(token_digest)
        raise HTTPException(status_code=401, detail="Session expired")
    if request.method.upper() not in _SAFE_METHODS:
        csrf_cookie = request.cookies.get(CSRF_COOKIE, "")
        csrf_header = request.headers.get(CSRF_HEADER, "")
        if (
            not csrf_cookie
            or not csrf_header
            or not constant_time_equal(csrf_cookie, csrf_header)
            or not constant_time_equal(secret_hash(csrf_cookie), row["csrf_hash"])
        ):
            raise HTTPException(status_code=403, detail="CSRF validation failed")
    request.state.session_token_hash = token_digest
    return {"token_hash": token_digest, "expires_at": expires_at.isoformat()}


def _is_allowed_preview_origin(origin: str) -> bool:
    parsed = urlsplit(origin)
    return (
        parsed.scheme == "https"
        and parsed.hostname is not None
        and parsed.hostname.endswith(".e2b.app")
        and bool(re.fullmatch(r"[a-zA-Z0-9.-]+\.e2b\.app", parsed.hostname))
        and parsed.path in {"", "/"}
        and not parsed.query
        and not parsed.fragment
    )


def _host_name(host_header: str) -> str | None:
    if not host_header or any(character in host_header for character in "\r\n/@?#,\t "):
        return None
    try:
        parsed = urlsplit(f"//{host_header}")
        if parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
            return None
        _ = parsed.port  # Reject malformed or out-of-range ports.
        hostname = parsed.hostname
        return hostname.lower().rstrip(".") if hostname else None
    except ValueError:
        return None


class BrowserSecurityMiddleware:
    """Reject non-local Host values and unexpected browser Origins; no CORS is enabled."""

    def __init__(self, app: ASGIApp, settings: Settings):
        self.app = app
        self.settings = settings
        self.allowed_origins = default_origins(settings)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope.get("path", "").startswith("/api/"):
            await self.app(scope, receive, send)
            return
        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        host = headers.get(b"host", b"").decode("latin1")
        host_name = _host_name(host)
        host_allowed = host_name in {"localhost", "127.0.0.1", "::1"}
        if self.settings.environment == "test" and host_name == "testserver":
            host_allowed = True
        if (
            self.settings.environment == "development"
            and self.settings.allow_preview_origin
            and host_name is not None
            and host_name.endswith(".e2b.app")
            and bool(re.fullmatch(r"[a-zA-Z0-9.-]+\.e2b\.app", host_name))
        ):
            host_allowed = True
        if not host_allowed:
            await JSONResponse({"detail": "Host is not allowed"}, status_code=421)(
                scope, receive, send
            )
            return

        origin = headers.get(b"origin", b"").decode("latin1").rstrip("/")
        if origin:
            origin_allowed = origin in self.allowed_origins
            if (
                self.settings.environment == "development"
                and self.settings.allow_preview_origin
                and _is_allowed_preview_origin(origin)
            ):
                origin_allowed = True
            if not origin_allowed:
                await JSONResponse({"detail": "Origin is not allowed"}, status_code=403)(
                    scope, receive, send
                )
                return
        elif scope.get("method", "GET").upper() not in _SAFE_METHODS:
            await JSONResponse({"detail": "Origin header is required"}, status_code=403)(
                scope, receive, send
            )
            return
        await self.app(scope, receive, send)


class SecurityHeadersMiddleware:
    """Apply conservative browser headers to API and static-shell responses."""

    _HEADERS = {
        b"content-security-policy": (
            b"default-src 'self'; base-uri 'self'; object-src 'none'; "
            b"frame-ancestors 'none'; form-action 'self'; img-src 'self' data:; "
            b"style-src 'self'; script-src 'self'; connect-src 'self'; "
            b"font-src 'self'; worker-src 'self'; manifest-src 'self'"
        ),
        b"referrer-policy": b"no-referrer",
        b"x-content-type-options": b"nosniff",
        b"x-frame-options": b"DENY",
        b"x-robots-tag": b"noindex, nofollow",
        b"permissions-policy": b"camera=(), microphone=(self), geolocation=(), payment=()",
        b"cross-origin-resource-policy": b"same-origin",
    }

    def __init__(self, app: ASGIApp, settings: Settings | None = None):
        self.app = app
        self.preview_frame_allowed = bool(
            settings and settings.environment == "development" and settings.allow_preview_origin
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def secure_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                existing = {key.lower() for key, _ in message.get("headers", [])}
                headers = list(message.get("headers", []))
                for key, value in self._HEADERS.items():
                    if self.preview_frame_allowed and key == b"x-frame-options":
                        continue
                    if self.preview_frame_allowed and key == b"content-security-policy":
                        value = value.replace(
                            b"frame-ancestors 'none'; ",
                            b"",
                        )
                    if key not in existing:
                        headers.append((key, value))
                path = str(scope.get("path", ""))
                is_api_response = path.startswith("/api/") or path == "/healthz"
                if is_api_response and b"cache-control" not in existing:
                    headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, secure_send)


class RequestTooLarge(Exception):
    pass


class RequestSizeLimitMiddleware:
    def __init__(self, app: ASGIApp, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        declared = headers.get(b"content-length")
        if declared:
            try:
                if int(declared) > self.max_bytes:
                    await JSONResponse({"detail": "Request body is too large"}, status_code=413)(
                        scope, receive, send
                    )
                    return
            except ValueError:
                await JSONResponse({"detail": "Invalid Content-Length"}, status_code=400)(
                    scope, receive, send
                )
                return
        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise RequestTooLarge
            return message

        try:
            await self.app(scope, limited_receive, send)
        except RequestTooLarge:
            await JSONResponse({"detail": "Request body is too large"}, status_code=413)(
                scope, receive, send
            )


class InMemoryRateLimitMiddleware:
    """Bounded per-process write limiter for the single-user loopback runtime."""

    def __init__(self, app: ASGIApp, requests_per_minute: int):
        self.app = app
        self.limit = requests_per_minute
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method", "GET").upper() in _SAFE_METHODS:
            await self.app(scope, receive, send)
            return
        if not str(scope.get("path", "")).startswith("/api/"):
            await self.app(scope, receive, send)
            return
        client = scope.get("client")
        address = str(client[0]) if client else "unknown"
        now = time.monotonic()
        expired = [
            key for key, entries in self._hits.items() if not entries or now - entries[-1] >= 60
        ]
        for key in expired:
            self._hits.pop(key, None)
        hits = self._hits.setdefault(address, deque())
        while hits and now - hits[0] >= 60:
            hits.popleft()
        self._hits.move_to_end(address)
        if len(self._hits) > 4096:
            self._hits.popitem(last=False)
        if len(hits) >= self.limit:
            await JSONResponse(
                {"detail": "Rate limit exceeded; retry shortly"},
                status_code=429,
                headers={"Retry-After": "60"},
            )(scope, receive, send)
            return
        hits.append(now)
        await self.app(scope, receive, send)
