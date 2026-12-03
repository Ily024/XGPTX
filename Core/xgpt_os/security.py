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
HANDOFF_FILENAME = "auto-pair-handoff.json"
HANDOFF_TTL_SECONDS = 5 * 60
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def secret_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def constant_time_equal(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"(?i)(authorization\s*:\s*bearer\s+)[^\s,;]+"),
        r"\1[REDACTED]",
    ),
    (
        re.compile(
            r"(?i)\b((?:api[_-]?key|access[_-]?token|refresh[_-]?token|token|secret|password)"
            r"\s*[=:]\s*)[^\s,;]+"
        ),
        r"\1[REDACTED]",
    ),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"), "[REDACTED]"),
    # Groq-style keys (`gsk_…`) have no `sk-` prefix and used to survive.
    (re.compile(r"\bgsk_[A-Za-z0-9_]{8,}\b"), "[REDACTED]"),
    (
        # Quoted JSON form emitted by stored provider configuration:
        # {"api_key":"…"} — the bare `api_key:` pattern stops at the quote.
        re.compile(
            r"(?i)([\"']?(?:api[_-]?key|access[_-]?token|refresh[_-]?token"
            r"|token|secret|password)[\"']?\s*[:=]\s*[\"'])[\s\S]{0,4096}?(?=[\"']?\s*[,}])"
        ),
        r"\1[REDACTED]",
    ),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "[REDACTED]"),
    # Fine-grained GitHub PATs use an underscore prefix.
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED]"),
    (re.compile(r"\b(?:xox[baprs]|xapp)-[A-Za-z0-9-]{10,}\b"), "[REDACTED]"),
    (re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}\b"), "[REDACTED]"),
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{12,}\b"), "[REDACTED]"),
    (
        re.compile(
            r"(?i)\baws_secret_access_key\s*[:=]\s*[A-Za-z0-9/+=]{16,}"
        ),
        "[REDACTED]",
    ),
    (
        # JWT: header.payload.signature; each segment is base64url and long
        # enough that ordinary dotted text does not match.
        re.compile(
            r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"
        ),
        "[REDACTED]",
    ),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"), "[REDACTED]"),
    (
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
            re.DOTALL,
        ),
        "[REDACTED PRIVATE KEY]",
    ),
)
_SECRET_ENV_HINTS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")


def contains_secret(text: str) -> bool:
    """True when text looks like it contains a credential.

    Memory write rejection and log redaction must agree on the same patterns;
    keeping one canonical list avoids a key that is redacted in logs but stored
    verbatim in memory.
    """

    if not text:
        return False
    return any(pattern.search(text) for pattern, _replacement in _SECRET_PATTERNS)


def redact_secrets(text: str, extra_values: tuple[str, ...] = ()) -> str:
    """Remove credentials from logs, errors and any text sent to a model."""

    if not text:
        return text
    redacted = text
    values = list(extra_values)
    for name, value in os.environ.items():
        if len(value) >= 8 and any(hint in name.upper() for hint in _SECRET_ENV_HINTS):
            values.append(value)
    for value in values:
        if len(value) >= 8:
            redacted = redacted.replace(value, "[REDACTED]")
    for pattern, replacement in _SECRET_PATTERNS:
        redacted = pattern.sub(replacement, redacted)
    return redacted


def sanitize_for_model(text: str) -> str:
    """Defense-in-depth for memory/context: never send secrets to free models."""

    return redact_secrets(text)


def _write_private_json(path: Path, payload: dict[str, object]) -> None:
    """Atomically write a 0600 JSON file inside the private XGPT state directory."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        path.parent.chmod(0o700)
    except OSError:
        pass
    descriptor, temporary_path = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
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


def handoff_path(data_dir: Path) -> Path:
    return data_dir / HANDOFF_FILENAME


def issue_handoff_token(
    data_dir: Path,
    *,
    ttl_seconds: int = HANDOFF_TTL_SECONDS,
) -> str:
    """Create a single-use, short-lived token for automatic browser sign-in.

    The launcher puts this token in the URL *fragment* (never sent to the server
    in request lines or logs). The dashboard exchanges it once for an HttpOnly
    session cookie, so the user never has to copy a pairing code.
    """
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + timedelta(seconds=max(30, min(ttl_seconds, 3600)))
    _write_private_json(
        handoff_path(data_dir),
        {"digest": secret_hash(token), "expires_at": expires_at.isoformat()},
    )
    return token


def consume_handoff_token(
    data_dir: Path,
    candidate: str,
    *,
    path: Path | None = None,
) -> bool:
    """Validate and burn a handoff token. Invalid guesses never delete the file."""
    if not isinstance(candidate, str) or not candidate or len(candidate) > 256:
        return False
    target = path or handoff_path(data_dir)
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return False
    digest = payload.get("digest") if isinstance(payload, dict) else None
    expires_at = payload.get("expires_at") if isinstance(payload, dict) else None
    try:
        expiry = datetime.fromisoformat(expires_at) if isinstance(expires_at, str) else None
    except ValueError:
        expiry = None
    if not isinstance(digest, str) or expiry is None or expiry.tzinfo is None:
        return False
    if expiry <= datetime.now(UTC):
        try:
            target.unlink()
        except OSError:
            pass
        return False
    if not constant_time_equal(secret_hash(candidate), digest):
        return False
    try:
        target.unlink()
    except OSError:
        pass
    return True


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
        self._lock = threading.Lock()
        self._used = False
        self._pairing_code_path = pairing_code_path
        default_ttl = timedelta(seconds=settings.pairing_ttl_seconds)
        restored: tuple[str, datetime] | None = None
        if pairing_code is None and pairing_code_path is not None:
            # A restart must not silently invalidate a code the owner already
            # copied. The file is deleted on a successful pairing and carries
            # its own expiry, so reusing a live code cannot revive a used one.
            restored = read_live_pairing_code(pairing_code_path)
        if pairing_code is not None:
            self.pairing_code = pairing_code
            self._expires_at = datetime.now(UTC) + default_ttl
        elif restored is not None:
            self.pairing_code, self._expires_at = restored
        else:
            self.pairing_code = secrets.token_urlsafe(18)
            self._expires_at = datetime.now(UTC) + default_ttl
        self._pairing_hash = secret_hash(self.pairing_code)
        if pairing_code_path is not None:
            self._write_pairing_file()

    def _write_pairing_file(self) -> None:
        assert self._pairing_code_path is not None
        _write_private_json(
            self._pairing_code_path,
            {"code": self.pairing_code, "expires_at": self._expires_at.isoformat()},
        )

    def _create_session(self) -> tuple[str, str, datetime]:
        session_token = secrets.token_urlsafe(32)
        csrf_token = secrets.token_urlsafe(32)
        expires_at = datetime.now(UTC) + timedelta(seconds=self.settings.session_ttl_seconds)
        self.database.create_session(
            secret_hash(session_token), secret_hash(csrf_token), expires_at.isoformat()
        )
        return session_token, csrf_token, expires_at

    def issue_new_session(self) -> tuple[str, str, datetime]:
        """Issue a session without a pairing code (used by the local handoff flow)."""
        with self._lock:
            return self._create_session()

    def issue_session(self, candidate: str) -> tuple[str, str, datetime] | None:
        with self._lock:
            if self._used or datetime.now(UTC) >= self._expires_at:
                return None
            if not constant_time_equal(secret_hash(candidate), self._pairing_hash):
                return None
            issued = self._create_session()
            self._used = True
            if self._pairing_code_path is not None:
                try:
                    self._pairing_code_path.unlink()
                except FileNotFoundError:
                    pass
            return issued


def read_live_pairing_code(path: Path) -> tuple[str, datetime] | None:
    """Return the persisted code and its expiry if it is still usable.

    The pairing file is removed when a code is successfully redeemed, so the
    presence of a valid, unexpired file proves the code was never used. That is
    what makes it safe to survive a runtime restart.
    """

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        code = payload.get("code") if isinstance(payload, dict) else None
        expires_at = payload.get("expires_at") if isinstance(payload, dict) else None
        expiry = datetime.fromisoformat(expires_at) if isinstance(expires_at, str) else None
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    if (
        not isinstance(code, str)
        or not code
        or expiry is None
        or expiry.tzinfo is None
        or expiry <= datetime.now(UTC)
    ):
        return None
    return code, expiry


def read_pairing_code(path: Path) -> str | None:
    live = read_live_pairing_code(path)
    return live[0] if live is not None else None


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

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def secure_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                existing = {key.lower() for key, _ in message.get("headers", [])}
                headers = list(message.get("headers", []))
                for key, value in self._HEADERS.items():
                    if key not in existing:
                        headers.append((key, value))
                path = str(scope.get("path", ""))
                is_api_response = path.startswith("/api/") or path == "/healthz"
                if is_api_response and b"cache-control" not in existing:
                    headers.append((b"cache-control", b"no-store"))
                # The dashboard is rebuilt in place: hashed assets may be cached
                # forever, but the shell must revalidate so a fresh bundle is
                # picked up instead of a stale index.html pointing at dead
                # filenames. The service worker script is never cached either.
                elif message.get("status") == 200 and b"cache-control" not in existing:
                    if path.startswith("/assets/"):
                        headers.append(
                            (b"cache-control", b"public, max-age=31536000, immutable")
                        )
                    elif (
                        path in {"/", "/index.html", "/sw.js", "/manifest.webmanifest"}
                        or path.endswith(".html")
                    ):
                        headers.append((b"cache-control", b"no-cache"))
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
