from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse

from xgpt_os import __version__
from xgpt_os.core.policy import ApprovalRequired, ExecutionGateway, PolicyDenied
from xgpt_os.core.project import PROJECT_DNA
from xgpt_os.database import Database
from xgpt_os.device.registry import CapabilityRegistry
from xgpt_os.schemas import (
    ActionApprovalConfirm,
    ActionExecuteRequest,
    AuthPairRequest,
    AuthStatus,
    MemoryCreate,
    MissionCreate,
    ProviderPresetRequest,
)
from xgpt_os.security import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    PairingService,
    require_session,
    secret_hash,
)

router = APIRouter(prefix="/api/v1")


@router.get("/health")
def health(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    database: Database = request.app.state.database
    return {
        "service": "xgpt-os",
        "version": __version__,
        "status": "ok" if database.health() else "degraded",
        "bind": settings.host,
        "port": settings.port,
    }


@router.get("/auth/status", response_model=AuthStatus)
def auth_status(request: Request) -> dict[str, Any]:
    database: Database = request.app.state.database
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return {"authenticated": False, "expires_at": None}
    row = database.get_session(secret_hash(token))
    if row is None:
        return {"authenticated": False, "expires_at": None}
    expires_at = datetime.fromisoformat(row["expires_at"])
    if expires_at <= datetime.now(UTC):
        return {"authenticated": False, "expires_at": None}
    return {"authenticated": True, "expires_at": expires_at}


@router.post("/auth/pair", status_code=status.HTTP_200_OK)
def pair(request: Request, body: AuthPairRequest, response: Response) -> dict[str, Any]:
    service: PairingService = request.app.state.pairing
    settings = request.app.state.settings
    issued = service.issue_session(body.pairing_code)
    if issued is None:
        request.app.state.database.add_audit(
            "anonymous", "auth.pair", "DENY", {"reason": "invalid_or_expired_pairing_code"}
        )
        raise HTTPException(
            status_code=401, detail="Pairing code is invalid, expired, or already used"
        )
    session_token, csrf_token, expires_at = issued
    origin = request.headers.get("origin", "")
    secure = request.url.scheme == "https" or urlsplit(origin).scheme == "https"
    response.set_cookie(
        SESSION_COOKIE,
        session_token,
        httponly=True,
        secure=secure,
        samesite="strict",
        max_age=settings.session_ttl_seconds,
        path="/api/v1",
    )
    response.set_cookie(
        CSRF_COOKIE,
        csrf_token,
        httponly=False,
        secure=secure,
        samesite="strict",
        max_age=settings.session_ttl_seconds,
        path="/",
    )
    request.app.state.database.add_audit("user", "auth.pair", "ALLOW", {})
    return {"authenticated": True, "expires_at": expires_at.isoformat()}


@router.post("/auth/logout", dependencies=[Depends(require_session)])
def logout(request: Request, response: Response) -> dict[str, bool]:
    token_hash = getattr(request.state, "session_token_hash", None)
    if token_hash:
        request.app.state.database.revoke_session(token_hash)
    response.delete_cookie(SESSION_COOKIE, path="/api/v1", samesite="strict")
    response.delete_cookie(CSRF_COOKIE, path="/", samesite="strict")
    return {"authenticated": False}


@router.get("/system", dependencies=[Depends(require_session)])
def system_status(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    database: Database = request.app.state.database
    return {
        "service": "XGPT OS",
        "version": __version__,
        "runtime": {"state": "RUNNING", "host": settings.host, "port": settings.port},
        "api": {"state": "RUNNING", "origin_policy": "strict", "remote_binding": False},
        "database": {"state": "AVAILABLE" if database.health() else "ERROR"},
        "model_router": {"state": request.app.state.model_router.aggregate_state()},
        "policy": {
            "state": "RUNNING",
            "authority": "Core policy engine",
            "unknown_operations": "DENY",
        },
        "execution_gateway": {
            "state": "NO_ACTIONS_REGISTERED"
            if not request.app.state.execution_gateway.actions
            else "ACTIVE",
            "registered_actions": sorted(request.app.state.execution_gateway.actions),
        },
        "supervisor": {
            "state": "RUNNING",
            "scope": "in-process mission task lifecycle",
            "owner": "MissionManager in the current Uvicorn process",
            "external_supervisor": "not configured",
        },
        "memory": {"saved_items": database.memory_count()},
        "uptime_seconds": round(time.monotonic() - request.app.state.started_at, 2),
    }


@router.get("/project", dependencies=[Depends(require_session)])
def project_dna(request: Request) -> dict[str, Any]:
    return {
        **PROJECT_DNA,
        "product_stage": "foundation",
        "verified_runtime": system_status(request),
    }


@router.get("/models", dependencies=[Depends(require_session)])
def list_models(request: Request) -> dict[str, Any]:
    router_state = request.app.state.model_router
    return {"state": router_state.aggregate_state(), "models": router_state.list_models()}


@router.post("/models/{provider_id}/verify", dependencies=[Depends(require_session)])
async def verify_model_provider(provider_id: str, request: Request) -> dict[str, Any]:
    result = await request.app.state.model_router.verify(provider_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Provider is not configured")
    request.app.state.database.add_audit(
        "user", "model.verify", result["state"], {"provider_id": provider_id}
    )
    return result


@router.get("/suite/status", dependencies=[Depends(require_session)])
def ai_suite_status() -> dict[str, Any]:
    import shutil

    from xgpt_os.providers.freetoken_pool import (
        UPSTREAM_CATALOG,
        VIRTUAL_MODELS,
        FreeTokenState,
        probe_freetoken_health,
    )

    st = FreeTokenState.load()
    ft_health = probe_freetoken_health(st.host, st.port, timeout=0.8)
    oc_bin = shutil.which("opencode") or shutil.which("opencode2")
    ft_bin = shutil.which("freetoken")
    providers_summary: list[dict[str, Any]] = []
    seen_prov: set[str] = set()
    for slot in UPSTREAM_CATALOG:
        if slot.provider in seen_prov:
            continue
        seen_prov.add(slot.provider)
        providers_summary.append(
            {
                "id": slot.provider,
                "name": slot.name,
                "keyless": slot.keyless,
                "connected": bool(st.resolve_key(slot)),
                "key_url": slot.key_url,
            }
        )
    return {
        "opencode": {
            "installed": bool(oc_bin),
            "binary": oc_bin,
        },
        "freetoken": {
            "installed": bool(ft_bin),
            "running": ft_health is not None,
            "endpoint": st.base_url,
            "virtual_models": list(VIRTUAL_MODELS),
            "active_models": len(st.catalog_ids()),
            "providers": providers_summary,
        },
    }


@router.post("/models/preset", dependencies=[Depends(require_session)])
def activate_provider_preset(body: ProviderPresetRequest, request: Request) -> dict[str, Any]:
    import os
    from pathlib import Path

    from xgpt_os.config import ProviderConfig
    from xgpt_os.providers.freetoken_pool import (
        FreeTokenState,
        start_freetoken_daemon,
        sync_opencode_config,
        sync_xgpt_env_with_freetoken,
    )
    from xgpt_os.providers.router import ModelRouter

    core_dir = Path(__file__).resolve().parents[2]
    st = FreeTokenState.load()

    if body.api_key and body.preset in {"groq", "gemini", "openrouter", "github"}:
        st.keys[body.preset] = body.api_key.strip()
        st.save()

    is_test_env = request.app.state.settings.environment == "test"
    if not is_test_env:
        sync_opencode_config(st)
        sync_xgpt_env_with_freetoken(core_dir, st)
        os.environ["FREETOKEN_API_KEY"] = st.local_token
        ft_running = start_freetoken_daemon(st, wait_seconds=6.0)
    else:
        ft_running = False

    selected_model = (body.model or "auto-smart").strip()
    if body.preset == "ollama":
        cfg = ProviderConfig(
            id="local-ollama",
            name="Local Ollama (Loopback)",
            base_url="http://127.0.0.1:11434/v1",
            model=body.model or "qwen2.5:3b",
            tasks=("chat", "analysis", "code"),
            cost_class="free",
            priority=8,
        )
    else:
        cfg = ProviderConfig(
            id="freetoken-pool",
            name="FreeToken Local Pool ($0 Auto-Failover)",
            base_url=st.base_url,
            model=selected_model,
            api_key_env="FREETOKEN_API_KEY",
            tasks=("chat", "analysis", "code"),
            cost_class="free",
            priority=5,
        )

    existing_cfgs = [c for c in request.app.state.settings.provider_configs if c.id != cfg.id]
    new_cfgs = (cfg, *existing_cfgs)
    from dataclasses import replace

    new_settings = replace(request.app.state.settings, provider_configs=new_cfgs)
    request.app.state.settings = new_settings
    request.app.state.model_router = ModelRouter(new_settings)
    request.app.state.mission_manager.router = request.app.state.model_router

    request.app.state.database.add_audit(
        "user",
        "model.preset",
        "ALLOW",
        {"preset": body.preset, "freetoken_running": ft_running},
    )
    return {
        "activated": True,
        "preset": body.preset,
        "freetoken_running": ft_running,
        "models": request.app.state.model_router.list_models(),
    }


@router.post("/system/upgrade", dependencies=[Depends(require_session)])
def upgrade_xgpt_repository(request: Request) -> dict[str, Any]:
    import subprocess
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[3]
    if not (repo_root / ".git").is_dir():
        raise HTTPException(status_code=400, detail="XGPT checkout does not have a .git directory")
    br_res = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        timeout=8,
        check=False,
    )
    branch = br_res.stdout.strip() if br_res.returncode == 0 else "main"
    if not branch or branch == "HEAD":
        branch = "main"
    pull_res = subprocess.run(
        ["git", "pull", "--ff-only", "origin", branch],
        cwd=repo_root,
        capture_output=True,
        text=True,
        timeout=35,
        check=False,
    )
    ok = pull_res.returncode == 0
    request.app.state.database.add_audit(
        "user", "system.upgrade", "ALLOW" if ok else "ERROR", {"branch": branch}
    )
    if not ok:
        raise HTTPException(
            status_code=409,
            detail="به‌روزرسانی خودکار انجام نشد؛ از ترمینال دستور Xgpt update را اجرا کنید.",
        )
    summary = (pull_res.stdout or "Already up to date.").strip().splitlines()[-1][:160]
    return {"upgraded": True, "branch": branch, "summary": summary}


@router.get("/capabilities", dependencies=[Depends(require_session)])
def list_capabilities(request: Request) -> dict[str, Any]:
    registry: CapabilityRegistry = request.app.state.capability_registry
    return {"capabilities": registry.list()}


@router.post("/capabilities/{capability_id}/check", dependencies=[Depends(require_session)])
def check_capability(capability_id: str, request: Request) -> dict[str, Any]:
    registry: CapabilityRegistry = request.app.state.capability_registry
    record, detail = registry.check(capability_id)
    if record is None:
        request.app.state.database.add_audit(
            "user", "capability.check", "DENY", {"capability_id": capability_id}
        )
        raise HTTPException(status_code=404, detail="Unknown capability")
    request.app.state.database.add_audit(
        "user", "capability.check", record["state"], {"capability_id": capability_id}
    )
    return {"capability": record, "test_detail": detail}


@router.post("/capabilities/check-all", dependencies=[Depends(require_session)])
def check_all_termux_capabilities(request: Request) -> dict[str, Any]:
    registry: CapabilityRegistry = request.app.state.capability_registry
    checked = registry.check_all_termux()
    request.app.state.database.add_audit(
        "user",
        "capability.check_all",
        "ALLOW",
        {"checked_count": len(checked)},
    )
    return {"checked": checked, "capabilities": registry.list()}


@router.get("/actions", dependencies=[Depends(require_session)])
def list_registered_actions(request: Request) -> dict[str, Any]:
    gateway: ExecutionGateway = request.app.state.execution_gateway
    policy = request.app.state.policy_engine
    actions = [
        {
            "id": spec.id,
            "description": spec.description,
            "risk": spec.risk.value,
            "requires_approval": policy.decide(spec, "user").value == "REQUIRE_APPROVAL",
            "model_callable": spec.model_callable,
        }
        for spec in sorted(gateway.actions.values(), key=lambda item: item.id)
    ]
    return {
        "enabled": bool(gateway.actions),
        "actions": actions,
    }


@router.post("/actions/{action_id}/execute", dependencies=[Depends(require_session)])
def execute_registered_action(
    action_id: str, body: ActionExecuteRequest, request: Request
) -> dict[str, Any]:
    gateway: ExecutionGateway = request.app.state.execution_gateway
    try:
        result = gateway.execute(
            action_id,
            dict(body.params),
            actor="user",
            approval_id=body.approval_id,
        )
        return {"status": "executed", "action_id": action_id, "result": result}
    except ApprovalRequired as pending:
        return {
            "status": "approval_required",
            "action_id": action_id,
            "approval_id": pending.approval_id,
        }
    except PolicyDenied as denied:
        raise HTTPException(status_code=403, detail=str(denied)) from denied
    except ValueError as invalid:
        raise HTTPException(status_code=422, detail=str(invalid)) from invalid
    except RuntimeError as failure:
        raise HTTPException(status_code=502, detail=str(failure)[:240]) from failure


@router.post("/approvals/{approval_id}/approve", dependencies=[Depends(require_session)])
def confirm_action_approval(
    approval_id: str, body: ActionApprovalConfirm, request: Request
) -> dict[str, Any]:
    gateway: ExecutionGateway = request.app.state.execution_gateway
    spec = gateway.actions.get(body.action_id)
    if spec is None:
        raise HTTPException(status_code=404, detail="Unknown action")
    try:
        validated = spec.validate(dict(body.params))
    except ValueError as invalid:
        raise HTTPException(status_code=422, detail=str(invalid)) from invalid
    ok = gateway.approvals.approve(approval_id, body.action_id, validated, actor="user")
    if not ok:
        raise HTTPException(
            status_code=409,
            detail="Approval is expired, mismatched, or no longer pending",
        )
    return {"approved": True, "approval_id": approval_id}


@router.get("/missions", dependencies=[Depends(require_session)])
def list_missions(request: Request) -> dict[str, Any]:
    return {"missions": request.app.state.mission_manager.list()}


@router.post("/missions", status_code=202, dependencies=[Depends(require_session)])
async def create_mission(body: MissionCreate, request: Request) -> dict[str, Any]:
    manager = request.app.state.mission_manager
    mission = await manager.create(body)
    return {"mission": mission}


@router.get("/missions/{mission_id}", dependencies=[Depends(require_session)])
def get_mission(mission_id: str, request: Request) -> dict[str, Any]:
    mission = request.app.state.mission_manager.get(mission_id)
    if mission is None:
        raise HTTPException(status_code=404, detail="Mission not found")
    return {"mission": mission}


@router.get("/missions/{mission_id}/messages", dependencies=[Depends(require_session)])
def list_messages(mission_id: str, request: Request) -> dict[str, Any]:
    if request.app.state.mission_manager.get(mission_id) is None:
        raise HTTPException(status_code=404, detail="Mission not found")
    rows = request.app.state.database.list_messages(mission_id)
    return {
        "messages": [
            {
                "id": row["id"],
                "role": row["role"],
                "content": row["content"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]
    }


@router.get("/missions/{mission_id}/events", dependencies=[Depends(require_session)])
async def mission_events(mission_id: str, request: Request) -> StreamingResponse:
    manager = request.app.state.mission_manager
    if manager.get(mission_id) is None:
        raise HTTPException(status_code=404, detail="Mission not found")
    raw_last_id = request.headers.get("last-event-id", request.query_params.get("after", "0"))
    try:
        last_id = max(0, int(raw_last_id))
    except ValueError:
        last_id = 0
    database: Database = request.app.state.database

    async def event_stream():
        nonlocal last_id
        last_heartbeat = asyncio.get_running_loop().time()
        while True:
            if await request.is_disconnected():
                return
            rows = database.list_events(mission_id, last_id)
            for row in rows:
                last_id = int(row["id"])
                payload = {
                    "id": last_id,
                    "mission_id": row["mission_id"],
                    "event_type": row["event_type"],
                    "message": row["message"],
                    "data": json.loads(row["data_json"]),
                    "created_at": row["created_at"],
                }
                event_data = json.dumps(payload, ensure_ascii=False)
                yield (f"id: {last_id}\nevent: {row['event_type']}\ndata: {event_data}\n\n")
            current = manager.get(mission_id)
            if current is None or current["status"] in {
                "completed",
                "blocked_provider",
                "awaiting_review",
                "failed",
                "cancelled",
                "interrupted",
            }:
                if not database.list_events(mission_id, last_id, 1):
                    return
            now = asyncio.get_running_loop().time()
            if now - last_heartbeat >= 15:
                yield ": keep-alive\n\n"
                last_heartbeat = now
            await asyncio.sleep(0.25)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.post("/missions/{mission_id}/cancel", dependencies=[Depends(require_session)])
async def cancel_mission(mission_id: str, request: Request) -> dict[str, Any]:
    cancelled = await request.app.state.mission_manager.cancel(mission_id)
    if not cancelled:
        raise HTTPException(
            status_code=409, detail="Mission cannot be cancelled in its current state"
        )
    request.app.state.database.add_audit("user", "mission.cancel", "ALLOW", {}, mission_id)
    return {"cancelled": True}


@router.delete("/missions/{mission_id}", dependencies=[Depends(require_session)])
async def delete_mission(mission_id: str, request: Request) -> dict[str, bool]:
    deleted = await request.app.state.mission_manager.delete(mission_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Mission not found")
    request.app.state.database.add_audit("user", "mission.delete", "ALLOW", {}, mission_id)
    return {"deleted": True}


@router.get("/memory", dependencies=[Depends(require_session)])
def list_memory(request: Request, q: str = "") -> dict[str, Any]:
    query = q[:100]
    return {"items": request.app.state.memory_manager.search(query)}


@router.post("/memory", status_code=201, dependencies=[Depends(require_session)])
def create_memory(body: MemoryCreate, request: Request) -> dict[str, Any]:
    item = request.app.state.memory_manager.save(body)
    return {"item": item}


@router.delete("/memory/{memory_id}", dependencies=[Depends(require_session)])
def delete_memory(memory_id: str, request: Request) -> dict[str, bool]:
    if not request.app.state.memory_manager.delete(memory_id):
        raise HTTPException(status_code=404, detail="Memory item not found")
    return {"deleted": True}


@router.get("/audit", dependencies=[Depends(require_session)])
def audit_log(request: Request) -> dict[str, Any]:
    rows = request.app.state.database.list_audit()
    return {
        "items": [
            {
                "id": row["id"],
                "actor": row["actor"],
                "action": row["action"],
                "decision": row["decision"],
                "mission_id": row["mission_id"],
                "details": json.loads(row["details_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]
    }
