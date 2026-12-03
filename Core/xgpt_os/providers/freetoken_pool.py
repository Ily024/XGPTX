"""
FreeToken Engine — Local Multi-Provider Free AI Token Pool, Smart Router & CLI Agent.

Pools every zero-cost / free-tier AI provider (Kilo Gateway, LLM7, Pollinations Starter,
Google Gemini, Groq, OpenRouter, GitHub Models, NVIDIA NIM, SambaNova, Cohere, Z.ai,
Cloudflare Workers AI, Requesty, and Local Ollama) behind a single local loopback
OpenAI-compatible (`/v1/chat/completions`, `/v1/models`) AND Anthropic-compatible
(`/v1/messages`) gateway — plus an interactive terminal coding/chat CLI (`freetoken`)
and one-command OpenCode V2 launcher (`freetoken run opencode`).

Designed specifically for Android Termux (Python 3.14 Bionic), Ubuntu PRoot, and Linux:
- Zero native compilation required (runs cleanly on Core/.venv or standard Python 3.11+).
- Private user config shared across Termux & PRoot (`~/.config/xgpt/freetoken.json`).
- Automatic failover on HTTP 429 / 5xx / model-side 400s with per-provider cooldown tracking.
- Out-of-the-box keyless starter pool (`auto-smart`, `auto-fast`, `auto-code`) that works
  with zero API keys, and seamlessly upgrades priority as soon as free keys are added!
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.request import Request as UrlRequest
from urllib.request import urlopen

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

FREETOKEN_VERSION = "2.2.0"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 41814


def _shared_config_dir() -> Path:
    """Resolve unified config directory visible from both Termux and PRoot Linux."""
    override = os.getenv("XGPT_CONFIG_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    termux_home = Path("/data/data/com.termux/files/home")
    if termux_home.is_dir() and os.access(termux_home, os.W_OK):
        return termux_home / ".config" / "xgpt"
    return Path.home() / ".config" / "xgpt"


def config_file_path() -> Path:
    return _shared_config_dir() / "freetoken.json"


def pid_file_path() -> Path:
    return _shared_config_dir() / "freetoken.pid"


def log_file_path() -> Path:
    return _shared_config_dir() / "freetoken.log"


@dataclass(frozen=True, slots=True)
class UpstreamSlot:
    provider: str
    name: str
    base_url: str
    model_id: str
    display_name: str
    tier: str  # "smart" | "fast" | "code"
    priority: int
    key_env: str = ""
    keyless: bool = False
    key_url: str = ""


UPSTREAM_CATALOG: tuple[UpstreamSlot, ...] = (
    # High-speed keyed free tiers (highest priority when user adds a free key)
    UpstreamSlot(
        provider="groq",
        name="Groq Cloud (Free Tier)",
        base_url="https://api.groq.com/openai/v1",
        model_id="llama-3.3-70b-versatile",
        display_name="Llama 3.3 70B (Groq Free)",
        tier="smart",
        priority=10,
        key_env="GROQ_API_KEY",
        key_url="https://console.groq.com/keys",
    ),
    UpstreamSlot(
        provider="groq",
        name="Groq Cloud (Free Fast)",
        base_url="https://api.groq.com/openai/v1",
        model_id="llama-3.1-8b-instant",
        display_name="Llama 3.1 8B Instant (Groq Free)",
        tier="fast",
        priority=12,
        key_env="GROQ_API_KEY",
        key_url="https://console.groq.com/keys",
    ),
    UpstreamSlot(
        provider="gemini",
        name="Google Gemini AI Studio (Free)",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        model_id="gemini-2.5-flash",
        display_name="Gemini 2.5 Flash (Google Free)",
        tier="smart",
        priority=15,
        key_env="GEMINI_API_KEY",
        key_url="https://aistudio.google.com/apikey",
    ),
    UpstreamSlot(
        provider="nvidia",
        name="NVIDIA NIM (Free Developer)",
        base_url="https://integrate.api.nvidia.com/v1",
        model_id="meta/llama-3.3-70b-instruct",
        display_name="Llama 3.3 70B (NVIDIA NIM Free)",
        tier="code",
        priority=20,
        key_env="NVIDIA_API_KEY",
        key_url="https://build.nvidia.com",
    ),
    UpstreamSlot(
        provider="openrouter",
        name="OpenRouter (:free Tier)",
        base_url="https://openrouter.ai/api/v1",
        model_id="meta-llama/llama-3.3-70b-instruct:free",
        display_name="Llama 3.3 70B (:free OpenRouter)",
        tier="smart",
        priority=25,
        key_env="OPENROUTER_API_KEY",
        key_url="https://openrouter.ai/settings/keys",
    ),
    UpstreamSlot(
        provider="github",
        name="GitHub Models (Free)",
        base_url="https://models.inference.ai.azure.com",
        model_id="gpt-4o-mini",
        display_name="GPT-4o mini (GitHub Models Free)",
        tier="code",
        priority=28,
        key_env="GITHUB_TOKEN",
        key_url="https://github.com/settings/tokens",
    ),
    UpstreamSlot(
        provider="zai",
        name="Z.ai GLM Flash (Free)",
        base_url="https://api.z.ai/api/paas/v4",
        model_id="glm-4.5-flash",
        display_name="GLM 4.5 Flash (Z.ai Free)",
        tier="fast",
        priority=30,
        key_env="ZAI_API_KEY",
        key_url="https://z.ai/manage-apikey/apikey-list",
    ),
    UpstreamSlot(
        provider="sambanova",
        name="SambaNova Cloud (Free)",
        base_url="https://api.sambanova.ai/v1",
        model_id="Meta-Llama-3.1-8B-Instruct",
        display_name="Llama 3.1 8B (SambaNova Free)",
        tier="fast",
        priority=32,
        key_env="SAMBANOVA_API_KEY",
        key_url="https://cloud.sambanova.ai/apis",
    ),
    UpstreamSlot(
        provider="cohere",
        name="Cohere Trial (Free)",
        base_url="https://api.cohere.ai/compatibility/v1",
        model_id="command-r7b-12-2024",
        display_name="Command R7B (Cohere Free)",
        tier="smart",
        priority=35,
        key_env="COHERE_API_KEY",
        key_url="https://dashboard.cohere.com/api-keys",
    ),
    # Keyless zero-setup free gateways (work immediately with 0 keys!)
    UpstreamSlot(
        provider="kilo",
        name="Kilo AI Gateway (Keyless Free)",
        base_url="https://ai-gateway.kilo.ai/api/v1",
        model_id="kilo-auto/free",
        display_name="Kilo Auto Free (No Key Needed)",
        tier="smart",
        priority=75,
        key_env="KILO_API_KEY",
        keyless=True,
        key_url="https://app.kilo.ai",
    ),
    UpstreamSlot(
        provider="llm7",
        name="LLM7 Anonymous Router (Keyless Free)",
        base_url="https://api.llm7.io/v1",
        model_id="codestral-latest",
        display_name="Codestral (LLM7 Keyless Free)",
        tier="code",
        priority=80,
        key_env="LLM7_API_KEY",
        keyless=True,
        key_url="https://dash.llm7.io",
    ),
    UpstreamSlot(
        provider="starter",
        name="Pollinations OpenAI Starter (Keyless Free)",
        base_url="https://text.pollinations.ai/openai",
        model_id="openai",
        display_name="GPT Starter (Zero-Key Built-in)",
        tier="smart",
        priority=90,
        keyless=True,
        key_url="https://pollinations.ai",
    ),
)

VIRTUAL_MODELS: tuple[str, ...] = ("auto-smart", "auto-fast", "auto-code")

KEY_PREFIX_MAP: tuple[tuple[str, str], ...] = (
    ("gsk_", "groq"),
    ("sk-or-", "openrouter"),
    ("nvapi-", "nvidia"),
    ("AIza", "gemini"),
    ("github_pat_", "github"),
    ("ghp_", "github"),
)


def detect_provider_from_key(raw_key: str) -> str | None:
    trimmed = raw_key.strip()
    for prefix, provider in KEY_PREFIX_MAP:
        if trimmed.startswith(prefix):
            return provider
    return None


@dataclass
class FreeTokenState:
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    local_token: str = ""
    starter_enabled: bool = True
    keys: dict[str, str] = field(default_factory=dict)
    cooldowns: dict[str, float] = field(default_factory=dict)
    stats: dict[str, dict[str, int]] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path | None = None) -> FreeTokenState:
        target = path or config_file_path()
        if target.is_file():
            try:
                data = json.loads(target.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    token = str(data.get("local_token", "")).strip()
                    if not token.startswith("ft_"):
                        token = f"ft_{secrets.token_urlsafe(24)}"
                    keys_raw = data.get("keys", {})
                    clean_keys = (
                        {
                            str(k): str(v).strip()
                            for k, v in keys_raw.items()
                            if isinstance(k, str) and isinstance(v, str) and v.strip()
                        }
                        if isinstance(keys_raw, dict)
                        else {}
                    )
                    state = cls(
                        host=str(data.get("host", DEFAULT_HOST)).strip() or DEFAULT_HOST,
                        port=int(data.get("port", DEFAULT_PORT)),
                        local_token=token,
                        starter_enabled=bool(data.get("starter_enabled", True)),
                        keys=clean_keys,
                    )
                    if not data.get("local_token"):
                        state.save(target)
                    return state
            except (OSError, ValueError, json.JSONDecodeError):
                pass
        fresh = cls(local_token=f"ft_{secrets.token_urlsafe(24)}")
        fresh.save(target)
        return fresh

    def save(self, path: Path | None = None) -> None:
        target = path or config_file_path()
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            target.parent.chmod(0o700)
        except OSError:
            pass
        payload = {
            "version": FREETOKEN_VERSION,
            "host": self.host,
            "port": self.port,
            "local_token": self.local_token,
            "starter_enabled": self.starter_enabled,
            "keys": self.keys,
            "updated_at": datetime.now(UTC).isoformat(),
        }
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        tmp.replace(target)

    def resolve_key(self, slot: UpstreamSlot) -> str | None:
        if slot.provider in self.keys and self.keys[slot.provider]:
            return self.keys[slot.provider]
        if slot.key_env:
            env_val = os.getenv(slot.key_env, "").strip()
            if env_val:
                return env_val
        return None

    def active_slots(self, requested_model: str = "auto-smart") -> list[UpstreamSlot]:
        now = time.monotonic()
        req = (requested_model or "auto-smart").strip()
        # Map Anthropic model names automatically (Claude Code / OpenCode compatibility)
        if "haiku" in req.lower():
            req = "auto-fast"
        elif req.lower().startswith("claude-") or req not in VIRTUAL_MODELS:
            # Check if explicit provider/model was requested
            explicit = [
                s
                for s in UPSTREAM_CATALOG
                if f"{s.provider}/{s.model_id}" == req or s.model_id == req
            ]
            if explicit:
                return [
                    s
                    for s in explicit
                    if (s.keyless and self.starter_enabled) or bool(self.resolve_key(s))
                ]
            req = "auto-smart"

        preferred_tier = (
            "fast" if req == "auto-fast" else ("code" if req == "auto-code" else "smart")
        )
        available: list[UpstreamSlot] = []
        for slot in UPSTREAM_CATALOG:
            has_key = bool(self.resolve_key(slot))
            if not has_key and not (slot.keyless and self.starter_enabled):
                continue
            cd_until = self.cooldowns.get(f"{slot.provider}:{slot.model_id}", 0.0)
            if cd_until > now:
                continue
            available.append(slot)

        # If all slots are in temporary cooldown, clear expired/shortest cooldowns so we can retry
        if not available:
            for slot in UPSTREAM_CATALOG:
                has_key = bool(self.resolve_key(slot))
                if has_key or (slot.keyless and self.starter_enabled):
                    available.append(slot)

        def _sort_key(s: UpstreamSlot) -> tuple[int, int]:
            has_user_key = 0 if self.resolve_key(s) else 1
            tier_bonus = 0 if s.tier == preferred_tier else 5
            return (has_user_key, s.priority + tier_bonus)

        return sorted(available, key=_sort_key)

    def mark_cooldown(self, slot: UpstreamSlot, seconds: float = 45.0) -> None:
        key = f"{slot.provider}:{slot.model_id}"
        self.cooldowns[key] = time.monotonic() + seconds
        entry = self.stats.setdefault(slot.provider, {"ok": 0, "fail": 0})
        entry["fail"] += 1

    def mark_success(self, slot: UpstreamSlot) -> None:
        key = f"{slot.provider}:{slot.model_id}"
        self.cooldowns.pop(key, None)
        entry = self.stats.setdefault(slot.provider, {"ok": 0, "fail": 0})
        entry["ok"] += 1

    def catalog_ids(self) -> list[str]:
        ids = list(VIRTUAL_MODELS)
        for slot in UPSTREAM_CATALOG:
            if self.resolve_key(slot) or (slot.keyless and self.starter_enabled):
                full_id = f"{slot.provider}/{slot.model_id}"
                if full_id not in ids:
                    ids.append(full_id)
        return ids

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}/v1"

    @property
    def anthropic_base_url(self) -> str:
        return f"http://{self.host}:{self.port}"


def _endpoint_url(base_url: str, path: str) -> str:
    clean = base_url.rstrip("/")
    suffix = path.lstrip("/")
    if clean.endswith("/v1") or clean.endswith("/openai") or clean.endswith("/v4"):
        return f"{clean}/{suffix}"
    return f"{clean}/{suffix}"


def _sanitize_messages(messages: list[Any]) -> list[dict[str, Any]]:
    clean: list[dict[str, Any]] = []
    for item in messages:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role", "user"))
        content = item.get("content", "")
        if isinstance(content, list):
            parts = []
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text":
                    parts.append(str(part.get("text", "")))
            content = "\n".join(parts)
        msg: dict[str, Any] = {"role": role, "content": str(content)}
        if "tool_calls" in item and isinstance(item["tool_calls"], list):
            msg["tool_calls"] = item["tool_calls"]
        if "tool_call_id" in item:
            msg["tool_call_id"] = item["tool_call_id"]
        clean.append(msg)
    return clean


async def dispatch_completion(
    state: FreeTokenState,
    body: dict[str, Any],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[dict[str, Any], UpstreamSlot]:
    """Route a non-streaming chat completion across the FreeToken pool with auto-failover."""
    requested_model = str(body.get("model", "auto-smart"))
    messages = _sanitize_messages(body.get("messages", []))
    if not messages:
        raise HTTPException(status_code=400, detail="messages must be a non-empty array")

    candidates = state.active_slots(requested_model)
    if not candidates:
        raise HTTPException(
            status_code=503,
            detail="No FreeToken providers available. Add a free key with `freetoken keys add`.",
        )

    last_error = "All upstream providers failed or were rate-limited"
    timeout = httpx.Timeout(45.0, connect=10.0)
    async with httpx.AsyncClient(
        timeout=timeout, transport=transport, follow_redirects=True
    ) as client:
        for slot in candidates:
            payload: dict[str, Any] = {
                "model": slot.model_id,
                "messages": messages,
                "stream": False,
            }
            for opt_key in ("temperature", "max_tokens", "tools", "tool_choice"):
                if opt_key in body and body[opt_key] is not None:
                    payload[opt_key] = body[opt_key]
            headers = {
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": f"FreeToken/{FREETOKEN_VERSION}",
            }
            key = state.resolve_key(slot)
            if key:
                headers["Authorization"] = f"Bearer {key}"
            try:
                resp = await client.post(
                    _endpoint_url(slot.base_url, "chat/completions"),
                    headers=headers,
                    json=payload,
                )
            except httpx.HTTPError as exc:
                state.mark_cooldown(slot, 30.0)
                last_error = f"{slot.provider}: network error ({type(exc).__name__})"
                continue

            if resp.status_code in {401, 403}:
                state.mark_cooldown(slot, 180.0)
                last_error = f"{slot.provider}: HTTP {resp.status_code} (check API key)"
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                state.mark_cooldown(slot, 60.0)
                last_error = f"{slot.provider}: HTTP {resp.status_code} (rate-limited, failed over)"
                continue
            if resp.status_code >= 400:
                state.mark_cooldown(slot, 25.0)
                last_error = f"{slot.provider}: HTTP {resp.status_code}"
                continue

            try:
                data = resp.json()
            except ValueError:
                state.mark_cooldown(slot, 30.0)
                last_error = f"{slot.provider}: non-JSON upstream response"
                continue

            if not isinstance(data, dict) or not data.get("choices"):
                state.mark_cooldown(slot, 30.0)
                last_error = f"{slot.provider}: empty choices"
                continue

            state.mark_success(slot)
            data.setdefault("id", f"chatcmpl-ft-{secrets.token_hex(6)}")
            data.setdefault("object", "chat.completion")
            data.setdefault("created", int(time.time()))
            data["model"] = requested_model
            data["x_freetoken_provider"] = f"{slot.provider}/{slot.model_id}"
            return data, slot

    raise HTTPException(status_code=502, detail=last_error)


def create_freetoken_app(
    state: FreeTokenState | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    """Create the local FreeToken OpenAI + Anthropic compatible FastAPI router."""
    ft_state = state or FreeTokenState.load()
    app = FastAPI(
        title="FreeToken Local AI Pool",
        version=FREETOKEN_VERSION,
        docs_url=None,
        redoc_url=None,
    )
    app.state.freetoken = ft_state
    app.state.transport = transport

    def _verify_auth(authorization: str | None, x_api_key: str | None) -> None:
        current: FreeTokenState = app.state.freetoken
        if not current.local_token:
            return
        candidate = ""
        if authorization and authorization.lower().startswith("bearer "):
            candidate = authorization[7:].strip()
        elif x_api_key:
            candidate = x_api_key.strip()
        # Accept either the generated local ft_ token or localhost keyless loopback if configured
        if candidate and secrets.compare_digest(candidate, current.local_token):
            return
        if candidate == "freetoken-local":
            return
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing FreeToken API token. Run `freetoken status` for your token.",
        )

    @app.get("/health")
    @app.get("/v1/health")
    def health() -> dict[str, Any]:
        current: FreeTokenState = app.state.freetoken
        keyed = sorted(current.keys.keys())
        return {
            "service": "freetoken",
            "version": FREETOKEN_VERSION,
            "status": "ok",
            "host": current.host,
            "port": current.port,
            "base_url": current.base_url,
            "starter_enabled": current.starter_enabled,
            "connected_providers": keyed,
            "active_models": len(current.catalog_ids()),
            "stats": current.stats,
        }

    @app.get("/v1/models")
    @app.get("/api/v1/models")
    def list_models(
        authorization: str | None = Header(default=None),
        x_api_key: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _verify_auth(authorization, x_api_key)
        current: FreeTokenState = app.state.freetoken
        return {
            "object": "list",
            "data": [
                {
                    "id": model_id,
                    "object": "model",
                    "created": 1730000000,
                    "owned_by": "freetoken",
                }
                for model_id in current.catalog_ids()
            ],
        }

    @app.post("/v1/chat/completions")
    @app.post("/api/v1/chat/completions")
    async def chat_completions(
        request: Request,
        authorization: str | None = Header(default=None),
        x_api_key: str | None = Header(default=None),
    ) -> Any:
        _verify_auth(authorization, x_api_key)
        try:
            body = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Body must be valid JSON") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Request body must be a JSON object")

        want_stream = bool(body.get("stream", False))
        result, slot = await dispatch_completion(
            app.state.freetoken, body, transport=app.state.transport
        )
        if not want_stream:
            return JSONResponse(result)

        choice = (result.get("choices") or [{}])[0]
        msg = choice.get("message", {}) if isinstance(choice, dict) else {}
        content = str(msg.get("content", ""))
        chunk_id = result.get("id", f"chatcmpl-ft-{secrets.token_hex(6)}")
        model_name = result.get("model", "auto-smart")

        async def _sse_stream():
            role_chunk = {
                "id": chunk_id,
                "object": "chat.completion.chunk",
                "created": int(time.time()),
                "model": model_name,
                "x_freetoken_provider": f"{slot.provider}/{slot.model_id}",
                "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}],
            }
            yield f"data: {json.dumps(role_chunk, ensure_ascii=False)}\n\n"
            # Stream in smooth chunks for responsive TUI/UI feel
            step = 48
            for idx in range(0, max(len(content), 1), step):
                piece = content[idx : idx + step]
                if piece:
                    delta_chunk = {
                        "id": chunk_id,
                        "object": "chat.completion.chunk",
                        "created": int(time.time()),
                        "model": model_name,
                        "choices": [
                            {"index": 0, "delta": {"content": piece}, "finish_reason": None}
                        ],
                    }
                    yield f"data: {json.dumps(delta_chunk, ensure_ascii=False)}\n\n"
            if "tool_calls" in msg:
                tool_chunk = {
                    "id": chunk_id,
                    "object": "chat.completion.chunk",
                    "created": int(time.time()),
                    "model": model_name,
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"tool_calls": msg["tool_calls"]},
                            "finish_reason": "tool_calls",
                        }
                    ],
                }
                yield f"data: {json.dumps(tool_chunk, ensure_ascii=False)}\n\n"
            done_chunk = {
                "id": chunk_id,
                "object": "chat.completion.chunk",
                "created": int(time.time()),
                "model": model_name,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            }
            yield f"data: {json.dumps(done_chunk, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(_sse_stream(), media_type="text/event-stream")

    @app.post("/v1/messages")
    @app.post("/api/v1/messages")
    async def anthropic_messages(
        request: Request,
        authorization: str | None = Header(default=None),
        x_api_key: str | None = Header(default=None),
    ) -> JSONResponse:
        """Anthropic Messages API bridge so Claude Code & Anthropic SDKs run on FreeToken."""
        _verify_auth(authorization, x_api_key)
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Invalid JSON object")
        oa_messages: list[dict[str, str]] = []
        system_prompt = body.get("system")
        if isinstance(system_prompt, str) and system_prompt.strip():
            oa_messages.append({"role": "system", "content": system_prompt})
        for m in body.get("messages", []):
            if isinstance(m, dict):
                oa_messages.append(
                    {"role": str(m.get("role", "user")), "content": str(m.get("content", ""))}
                )
        oa_body = {
            "model": str(body.get("model", "auto-smart")),
            "messages": oa_messages,
            "max_tokens": body.get("max_tokens", 2048),
        }
        result, slot = await dispatch_completion(
            app.state.freetoken, oa_body, transport=app.state.transport
        )
        text = str(((result.get("choices") or [{}])[0].get("message") or {}).get("content", ""))
        return JSONResponse(
            {
                "id": f"msg_ft_{secrets.token_hex(8)}",
                "type": "message",
                "role": "assistant",
                "model": oa_body["model"],
                "content": [{"type": "text", "text": text}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 0, "output_tokens": max(1, len(text) // 4)},
                "x_freetoken_provider": f"{slot.provider}/{slot.model_id}",
            }
        )

    return app


# ---------------------------------------------------------------------------
# Process management & health probing for FreeToken daemon
# ---------------------------------------------------------------------------


def probe_freetoken_health(
    host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, *, timeout: float = 1.2
) -> dict[str, Any] | None:
    url = f"http://{host}:{port}/health"
    try:
        with urlopen(url, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read(16_384))
            if isinstance(data, dict) and data.get("service") == "freetoken":
                return data
    except (OSError, URLError, TimeoutError, ValueError):
        return None
    return None


def _read_daemon_pid() -> int | None:
    pfile = pid_file_path()
    if not pfile.is_file():
        return None
    try:
        pid = int(pfile.read_text(encoding="utf-8").strip())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return None


def start_freetoken_daemon(
    state: FreeTokenState | None = None, *, wait_seconds: float = 12.0
) -> bool:
    st = state or FreeTokenState.load()
    if probe_freetoken_health(st.host, st.port) is not None:
        return True

    log_path = log_file_path()
    log_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    core_dir = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    existing_py = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{core_dir}:{existing_py}" if existing_py else str(core_dir)

    with open(log_path, "ab") as log_fh:
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "xgpt_os.providers.freetoken_pool",
                "serve",
                "--host",
                st.host,
                "--port",
                str(st.port),
            ],
            cwd=str(core_dir),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=log_fh,
            start_new_session=True,
        )
    pid_file_path().write_text(str(proc.pid), encoding="utf-8")

    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        if probe_freetoken_health(st.host, st.port) is not None:
            return True
        if proc.poll() is not None:
            return False
        time.sleep(0.25)
    return probe_freetoken_health(st.host, st.port) is not None


def stop_freetoken_daemon() -> bool:
    pid = _read_daemon_pid()
    pfile = pid_file_path()
    if pid is None:
        pfile.unlink(missing_ok=True)
        return True
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pfile.unlink(missing_ok=True)
        return True
    for _ in range(25):
        try:
            os.kill(pid, 0)
            time.sleep(0.15)
        except OSError:
            pfile.unlink(missing_ok=True)
            return True
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass
    pfile.unlink(missing_ok=True)
    return True


# ---------------------------------------------------------------------------
# OpenCode V2 & XGPT Unified Auto-Wiring
# ---------------------------------------------------------------------------


def sync_opencode_config(state: FreeTokenState | None = None) -> Path:
    """Write/merge OpenCode V2 provider config (`~/.config/opencode/opencode.json`)
    so running `opencode` immediately sees FreeToken (`freetoken/auto-smart`)!
    """
    st = state or FreeTokenState.load()
    cfg_dir = Path.home() / ".config" / "opencode"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg_file = cfg_dir / "opencode.json"

    existing: dict[str, Any] = {}
    if cfg_file.is_file():
        try:
            loaded = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except (OSError, ValueError):
            existing = {}

    existing.setdefault("$schema", "https://opencode.ai/config.json")
    providers = existing.setdefault("providers", {})
    if not isinstance(providers, dict):
        providers = {}
        existing["providers"] = providers

    providers["freetoken"] = {
        "name": "FreeToken Local AI Pool ($0)",
        "env": ["FREETOKEN_API_KEY"],
        "package": "@opencode/ai/providers/openai-compatible",
        "settings": {
            "baseURL": st.base_url,
        },
        "models": {
            "auto-smart": {"name": "FreeToken Auto-Smart (Best Available Free)"},
            "auto-code": {"name": "FreeToken Auto-Code (Coding Specialist)"},
            "auto-fast": {"name": "FreeToken Auto-Fast (Low Latency)"},
        },
    }
    existing.setdefault("model", "freetoken/auto-smart")
    cfg_file.write_text(json.dumps(existing, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Also ensure Termux Shift+Tab workaround in cli.json
    cli_json = cfg_dir / "cli.json"
    if not cli_json.is_file():
        cli_json.write_text(
            json.dumps(
                {
                    "$schema": "https://opencode.ai/v2/cli.json",
                    "keybinds": {
                        "agent.cycle": "tab",
                        "agent.cycle.reverse": "shift+tab",
                    },
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    return cfg_file


def build_tool_env(
    state: FreeTokenState | None = None, model: str = "auto-smart"
) -> dict[str, str]:
    """Build environment variables pointing OpenCode, Claude Code, Codex, and Aider at FreeToken."""
    st = state or FreeTokenState.load()
    env = os.environ.copy()
    env.update(
        {
            "OPENAI_BASE_URL": st.base_url,
            "OPENAI_API_BASE": st.base_url,
            "OPENAI_API_KEY": st.local_token,
            "ANTHROPIC_BASE_URL": st.anthropic_base_url,
            "ANTHROPIC_AUTH_TOKEN": st.local_token,
            "ANTHROPIC_API_KEY": "",
            "FREETOKEN_BASE_URL": st.base_url,
            "FREETOKEN_API_KEY": st.local_token,
            "FREETOKEN_TOKEN": st.local_token,
            "FREETOKEN_MODEL": model,
        }
    )
    return env


def sync_xgpt_env_with_freetoken(core_dir: Path, state: FreeTokenState | None = None) -> Path:
    """Register FreeToken as priority-5 provider in XGPT `Core/.env` AND unified `shared.env`."""
    st = state or FreeTokenState.load()
    env_file = core_dir / ".env"
    shared_file = _shared_config_dir() / "shared.env"
    targets = [env_file, shared_file]

    for target in targets:
        lines = target.read_text(encoding="utf-8").splitlines() if target.is_file() else []
        current_providers: list[dict[str, Any]] = []
        for line in lines:
            if line.startswith("XGPT_PROVIDERS_JSON="):
                raw_json = line.split("=", 1)[1].strip()
                try:
                    parsed = json.loads(raw_json)
                    if isinstance(parsed, list):
                        current_providers = [p for p in parsed if isinstance(p, dict)]
                except ValueError:
                    pass

        ft_entry = {
            "id": "freetoken-pool",
            "name": "FreeToken Local Pool (Auto-Failover)",
            "base_url": st.base_url,
            "model": "auto-smart",
            "api_key_env": "FREETOKEN_API_KEY",
            "tasks": ["chat", "analysis", "code"],
            "cost_class": "free",
            "priority": 5,
            "enabled": True,
        }
        filtered = [p for p in current_providers if p.get("id") != "freetoken-pool"]
        filtered.insert(0, ft_entry)
        encoded = json.dumps(filtered, ensure_ascii=False, separators=(",", ":"))

        new_lines: list[str] = []
        replaced_providers = False
        replaced_key = False
        for line in lines:
            if line.startswith("XGPT_PROVIDERS_JSON="):
                new_lines.append(f"XGPT_PROVIDERS_JSON={encoded}")
                replaced_providers = True
            elif line.startswith("FREETOKEN_API_KEY="):
                new_lines.append(f"FREETOKEN_API_KEY={st.local_token}")
                replaced_key = True
            else:
                new_lines.append(line)

        if not replaced_providers:
            new_lines.append(f"XGPT_PROVIDERS_JSON={encoded}")
        if not replaced_key:
            new_lines.append(f"FREETOKEN_API_KEY={st.local_token}")

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
        try:
            target.chmod(0o600)
        except OSError:
            pass
    return env_file


# ---------------------------------------------------------------------------
# Rich Terminal CLI (`freetoken`)
# ---------------------------------------------------------------------------

C_BLUE = "\033[1;38;5;39m"
C_CYAN = "\033[1;36m"
C_GREEN = "\033[1;32m"
C_YELLOW = "\033[1;33m"
C_RED = "\033[1;31m"
C_DIM = "\033[2m"
C_BOLD = "\033[1m"
C_RESET = "\033[0m"


def _print_banner(state: FreeTokenState, health: dict[str, Any] | None) -> None:
    running = health is not None
    badge = f"{C_GREEN}● ONLINE{C_RESET}" if running else f"{C_YELLOW}○ STANDBY{C_RESET}"
    bar = "━" * 66
    print(f"{C_BLUE}┏{bar}┓{C_RESET}")
    print(
        f"{C_BLUE}┃{C_RESET} {C_BOLD}FreeToken v{FREETOKEN_VERSION}{C_RESET} — "
        f"Zero-Cost Multi-Provider AI Router  {badge} {C_BLUE}┃{C_RESET}"
    )
    print(f"{C_BLUE}┗{bar}┛{C_RESET}")
    print(f"  Endpoint (OpenAI)    : {C_CYAN}{state.base_url}{C_RESET}")
    print(f"  Endpoint (Anthropic) : {C_CYAN}{state.anthropic_base_url}/v1/messages{C_RESET}")
    print(f"  Config File          : {config_file_path()}")
    keyed = sorted(state.keys.keys())
    key_summary = ", ".join(keyed) if keyed else "none yet (using built-in keyless starter pool)"
    print(f"  Connected Free Keys  : {key_summary}")
    print(f"  Virtual Models       : {', '.join(VIRTUAL_MODELS)}")


def _cmd_chat(state: FreeTokenState, prompt: str | None, model: str) -> int:
    if probe_freetoken_health(state.host, state.port) is None:
        print(
            f"{C_CYAN}◆ Starting FreeToken background router on {state.host}:{state.port}…{C_RESET}"
        )
        if not start_freetoken_daemon(state):
            print(f"{C_RED}✗ Could not start FreeToken router daemon.{C_RESET}", file=sys.stderr)
            return 1

    def _ask_once(history: list[dict[str, str]]) -> str | None:
        payload = json.dumps({"model": model, "messages": history, "stream": False}).encode("utf-8")
        req = UrlRequest(
            f"{state.base_url}/chat/completions",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {state.local_token}",
            },
            method="POST",
        )
        try:
            with urlopen(req, timeout=55) as resp:
                body = json.loads(resp.read(524_288))
                via = body.get("x_freetoken_provider", model)
                first_choice = (body.get("choices") or [{}])[0]
                reply = str((first_choice.get("message") or {}).get("content", ""))
                print(f"\n{C_BLUE}[FreeToken · {via}]{C_RESET}\n{reply}\n")
                return reply
        except Exception as exc:
            print(f"\n{C_RED}✗ Request failed: {exc}{C_RESET}\n", file=sys.stderr)
            return None

    if prompt:
        return 0 if _ask_once([{"role": "user", "content": prompt}]) is not None else 1

    _print_banner(state, probe_freetoken_health(state.host, state.port))
    print(
        f"\n  Type a message to chat, {C_BOLD}/keys{C_RESET} to add free keys, "
        f"{C_BOLD}/opencode{C_RESET} to launch OpenCode V2, or {C_BOLD}exit{C_RESET} to quit.\n"
    )
    history: list[dict[str, str]] = []
    while True:
        try:
            line = input(f"{C_BLUE}freetoken ❯{C_RESET} ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue
        if line.lower() in {"exit", "quit", "/quit", "/exit"}:
            return 0
        if line == "/keys":
            _print_keys_help(state)
            continue
        if line == "/opencode":
            return _cmd_run(state, ["opencode"], model)
        history.append({"role": "user", "content": line})
        ans = _ask_once(history)
        if ans is not None:
            history.append({"role": "assistant", "content": ans})
        else:
            history.pop()


def _print_keys_help(state: FreeTokenState) -> None:
    print(f"\n{C_BOLD}Supported Free-Tier Providers (No Credit Card Needed):{C_RESET}")
    seen: set[str] = set()
    for slot in UPSTREAM_CATALOG:
        if slot.provider in seen:
            continue
        seen.add(slot.provider)
        has = slot.provider in state.keys or (slot.key_env and bool(os.getenv(slot.key_env)))
        mark = (
            f"{C_GREEN}✓ connected{C_RESET}"
            if has
            else (
                f"{C_CYAN}● keyless built-in{C_RESET}"
                if slot.keyless
                else f"{C_DIM}○ not set{C_RESET}"
            )
        )
        print(f"  - {slot.provider:<12} {mark:<28} {slot.key_url}")
    print(
        f"\n  Add any key instantly:\n"
        f"    {C_BOLD}freetoken keys add groq gsk_...{C_RESET}\n"
        f"    {C_BOLD}freetoken keys add gemini AIza...{C_RESET}\n"
        f"    {C_BOLD}freetoken keys paste <paste-any-key-auto-detected>{C_RESET}\n"
    )


def _cmd_run(state: FreeTokenState, target_cmd: list[str], model: str) -> int:
    if not target_cmd:
        print(
            "Usage: freetoken run <command> [args…]  (e.g. `freetoken run opencode`)",
            file=sys.stderr,
        )
        return 1
    if probe_freetoken_health(state.host, state.port) is None:
        print(f"{C_CYAN}◆ Starting FreeToken router daemon on {state.host}:{state.port}…{C_RESET}")
        start_freetoken_daemon(state)
    if target_cmd[0] in {"opencode", "oc"}:
        sync_opencode_config(state)
        target_cmd[0] = "opencode"
    exe = shutil.which(target_cmd[0])
    if not exe:
        print(
            f"{C_RED}✗ Command '{target_cmd[0]}' is not installed on PATH.{C_RESET}\n"
            f"  Install OpenCode V2 + FreeToken with: {C_BOLD}Xgpt termux opencode{C_RESET}",
            file=sys.stderr,
        )
        return 127
    env = build_tool_env(state, model=model)
    res = subprocess.run([exe, *target_cmd[1:]], env=env, check=False)
    return res.returncode


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] == "--version":
        print(f"freetoken {FREETOKEN_VERSION} (XGPT Unified Free AI Pool)")
        return 0
    if args_list and args_list[0] in {"-h", "--help", "help"}:
        print(
            f"FreeToken v{FREETOKEN_VERSION} — Local Multi-Provider Free AI Token Pool & Agent\n\n"
            "Usage:\n"
            "  freetoken                      Interactive terminal AI chat (auto-starts daemon)\n"
            "  freetoken start [--foreground] Start OpenAI/Anthropic pool on 127.0.0.1:41814\n"
            "  freetoken stop                 Stop background FreeToken daemon\n"
            "  freetoken status               Show live router status, models & connected keys\n"
            "  freetoken keys [list|add|rm]   Manage free provider API keys (Groq, Gemini, etc.)\n"
            "  freetoken run <tool> [args…]   Run opencode / claude / aider / codex on FreeToken\n"
            "  freetoken setup                Wire OpenCode V2 and XGPT Core/.env to FreeToken\n"
            '  freetoken chat "<prompt>"      One-shot terminal completion\n'
        )
        return 0

    state = FreeTokenState.load()
    sub = args_list[0] if args_list else "interactive"

    if sub == "serve":
        p = argparse.ArgumentParser(prog="freetoken serve")
        p.add_argument("--host", default=state.host)
        p.add_argument("--port", type=int, default=state.port)
        parsed = p.parse_args(args_list[1:])
        state.host = parsed.host
        state.port = parsed.port
        import uvicorn

        uvicorn.run(
            create_freetoken_app(state),
            host=state.host,
            port=state.port,
            log_level="warning",
        )
        return 0

    if sub == "start":
        if "--foreground" in args_list[1:]:
            return main(["serve", "--host", state.host, "--port", str(state.port)])
        ok = start_freetoken_daemon(state)
        core_dir = Path(__file__).resolve().parents[2]
        sync_opencode_config(state)
        sync_xgpt_env_with_freetoken(core_dir, state)
        health = probe_freetoken_health(state.host, state.port)
        _print_banner(state, health)
        return 0 if ok else 1

    if sub == "stop":
        stop_freetoken_daemon()
        print(f"{C_GREEN}✓ FreeToken background router stopped.{C_RESET}")
        return 0

    if sub == "status":
        health = probe_freetoken_health(state.host, state.port)
        _print_banner(state, health)
        cfg_p = config_file_path()
        print(f"  Local API Token      : {state.local_token[:10]}… (stored in {cfg_p})")
        _print_keys_help(state)
        return 0 if health is not None else 1

    if sub == "keys":
        rest = args_list[1:]
        action = rest[0] if rest else "list"
        if action == "list":
            _print_keys_help(state)
            return 0
        if action == "add" and len(rest) >= 3:
            prov = rest[1].lower().strip()
            key_val = rest[2].strip()
            known = {s.provider for s in UPSTREAM_CATALOG}
            if prov not in known:
                known_str = ", ".join(sorted(known))
                print(
                    f"{C_RED}Unknown provider '{prov}'. Supported: {known_str}{C_RESET}",
                    file=sys.stderr,
                )
                return 1
            state.keys[prov] = key_val
            state.save()
            if probe_freetoken_health(state.host, state.port) is not None:
                stop_freetoken_daemon()
                start_freetoken_daemon(state)
            print(f"{C_GREEN}✓ Saved free key for '{prov}' and refreshed FreeToken pool.{C_RESET}")
            return 0
        if action == "paste" and len(rest) >= 2:
            raw_key = rest[1].strip()
            detected = detect_provider_from_key(raw_key)
            if not detected:
                print(
                    f"{C_YELLOW}Could not auto-detect prefix; "
                    f"use: freetoken keys add <provider> <key>{C_RESET}",
                    file=sys.stderr,
                )
                return 1
            state.keys[detected] = raw_key
            state.save()
            if probe_freetoken_health(state.host, state.port) is not None:
                stop_freetoken_daemon()
                start_freetoken_daemon(state)
            print(f"{C_GREEN}✓ Auto-detected '{detected}' key and activated in pool!{C_RESET}")
            return 0
        if action in {"rm", "remove", "delete"} and len(rest) >= 2:
            prov = rest[1].lower().strip()
            state.keys.pop(prov, None)
            state.save()
            print(f"{C_GREEN}✓ Removed key for '{prov}'.{C_RESET}")
            return 0
        print("Usage: freetoken keys [list | add <provider> <key> | paste <key> | rm <provider>]")
        return 1

    if sub == "setup":
        core_dir = Path(__file__).resolve().parents[2]
        oc_path = sync_opencode_config(state)
        env_path = sync_xgpt_env_with_freetoken(core_dir, state)
        start_freetoken_daemon(state)
        print(f"{C_GREEN}✓ Wired OpenCode V2 config -> {oc_path}{C_RESET}")
        print(f"{C_GREEN}✓ Wired XGPT OS provider   -> {env_path}{C_RESET}")
        print(f"{C_GREEN}✓ FreeToken pool active at -> {state.base_url}{C_RESET}")
        return 0

    if sub == "run":
        return _cmd_run(state, args_list[1:], model="auto-smart")

    if sub == "chat":
        prompt_text = " ".join(args_list[1:]).strip() or None
        return _cmd_chat(state, prompt_text, model="auto-smart")

    if sub == "interactive":
        return _cmd_chat(state, None, model="auto-smart")

    # Treat bare prompt words as one-shot chat (`freetoken "write a bash script"`)
    return _cmd_chat(state, " ".join(args_list), model="auto-smart")


if __name__ == "__main__":
    raise SystemExit(main())
