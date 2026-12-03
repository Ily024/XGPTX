from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse

from xgpt_os import __version__
from xgpt_os.core.knowledge import KnowledgeGraph
from xgpt_os.core.memory import ReservedMemoryError, SensitiveDataError
from xgpt_os.core.policy import (
    ApprovalRequired,
    ExecutionGateway,
    PolicyDecision,
    PolicyDenied,
)
from xgpt_os.core.project import PROJECT_DNA
from xgpt_os.core import provenance
from xgpt_os.core.tools import tool_parameters, tool_registry
from xgpt_os.config import Settings
from xgpt_os.database import Database
from xgpt_os.device.registry import CapabilityRegistry
from xgpt_os.device.permissions import availability_map
from xgpt_os.device.shell import ShellService
from xgpt_os.device.terminal_intel import PROFILES
from xgpt_os.providers import templates, user_providers
from xgpt_os.providers.credentials import CredentialError
from xgpt_os.providers.user_providers import UserProviderError
from xgpt_os.runtime import RuntimeInfo, detect_runtime
from xgpt_os.schemas import (
    ActionApprovalConfirm,
    ActionApprovalDeny,
    ActionExecuteRequest,
    AuthHandoffRequest,
    AuthPairRequest,
    AuthStatus,
    IntentAnalyzeRequest,
    MemoryCreate,
    MissionApprovalRequest,
    MissionCreate,
    ModelVerifyRequest,
    PermissionGrantRequest,
    ProviderCredentialRequest,
    ProviderSetupRequest,
)
from xgpt_os.security import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    PairingService,
    consume_handoff_token,
    require_session,
    secret_hash,
)

router = APIRouter(prefix="/api/v1")


def _set_session_cookies(
    request: Request,
    response: Response,
    issued: tuple[str, str, datetime],
) -> str:
    """Attach the HttpOnly session cookie and readable CSRF cookie to a response."""
    settings = request.app.state.settings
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
    return expires_at.isoformat()


@router.get("/health")
def health(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    database: Database = request.app.state.database
    service = request.app.state.runtime_service
    started_at = getattr(request.app.state, "started_at", time.monotonic())
    started_wall = getattr(request.app.state, "process_started_at", time.time())
    return {
        "service": "xgpt-os",
        "version": __version__,
        "status": "ok" if database.health() else "degraded",
        "bind": settings.host,
        "port": settings.port,
        # Runtime identity lets the CLI and the dashboard detect the exact
        # process instead of guessing from a PID file.
        "pid": getattr(request.app.state, "process_pid", os.getpid()),
        "uptime_seconds": round(time.monotonic() - started_at, 2),
        "started_at": datetime.fromtimestamp(started_wall, UTC).isoformat(),
        "mode": getattr(request.app.state, "runtime_mode", "foreground"),
        "supervisor": {
            "manager": service.manager,
            "name": service.name,
            "state": service.state,
        },
    }


def _runtime_snapshot(request: Request) -> RuntimeInfo:
    """Reconcile this process's self-report with supervisor/PID/port state."""

    settings = request.app.state.settings
    database: Database = request.app.state.database
    service = request.app.state.runtime_service
    health_payload = {
        "service": "xgpt-os",
        "version": __version__,
        "status": "ok" if database.health() else "degraded",
        "pid": getattr(request.app.state, "process_pid", os.getpid()),
        "uptime_seconds": round(
            time.monotonic() - getattr(request.app.state, "started_at", time.monotonic()), 2
        ),
    }
    return detect_runtime(settings, health=health_payload, service=service)


@router.get("/runtime", dependencies=[Depends(require_session)])
def runtime_detail(request: Request) -> dict[str, Any]:
    return _runtime_snapshot(request).as_dict()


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
    issued = service.issue_session(body.pairing_code)
    if issued is None:
        request.app.state.database.add_audit(
            "anonymous", "auth.pair", "DENY", {"reason": "invalid_or_expired_pairing_code"}
        )
        raise HTTPException(
            status_code=401, detail="Pairing code is invalid, expired, or already used"
        )
    expires_at = _set_session_cookies(request, response, issued)
    request.app.state.database.add_audit("user", "auth.pair", "ALLOW", {})
    return {"authenticated": True, "expires_at": expires_at}


@router.post("/auth/handoff", status_code=status.HTTP_200_OK)
def handoff(request: Request, body: AuthHandoffRequest, response: Response) -> dict[str, Any]:
    """Exchange a launcher-issued, single-use handoff token for a session.

    `Xgpt` writes a 0600 token file under the private state directory and opens
    `.../#handoff=<token>`. The fragment never reaches the HTTP server in a
    request line, and this endpoint burns the token after one successful use.
    """
    settings = request.app.state.settings
    if not consume_handoff_token(settings.data_dir, body.token):
        request.app.state.database.add_audit(
            "anonymous", "auth.handoff", "DENY", {"reason": "invalid_or_expired_handoff"}
        )
        raise HTTPException(
            status_code=401, detail="Handoff token is invalid, expired, or already used"
        )
    service: PairingService = request.app.state.pairing
    issued = service.issue_new_session()
    expires_at = _set_session_cookies(request, response, issued)
    request.app.state.database.add_audit("user", "auth.handoff", "ALLOW", {})
    return {"authenticated": True, "expires_at": expires_at}


@router.post("/auth/logout", dependencies=[Depends(require_session)])
def logout(request: Request, response: Response) -> dict[str, bool]:
    token_hash = getattr(request.state, "session_token_hash", None)
    if token_hash:
        request.app.state.database.revoke_session(token_hash)
    response.delete_cookie(SESSION_COOKIE, path="/api/v1", samesite="strict")
    response.delete_cookie(CSRF_COOKIE, path="/", samesite="strict")
    return {"authenticated": False}


@router.get("/opencode", dependencies=[Depends(require_session)])
def opencode_server_status(request: Request, fresh: bool = False) -> dict[str, Any]:
    return request.app.state.opencode_status.snapshot(fresh=fresh)


@router.get("/system", dependencies=[Depends(require_session)])
def system_status(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    database: Database = request.app.state.database
    runtime = _runtime_snapshot(request)
    gateway = request.app.state.execution_gateway
    active_tasks = len(getattr(request.app.state.mission_manager, "_tasks", {}))
    preview_allowed = (
        settings.environment == "development" and settings.allow_preview_origin
    )
    return {
        "service": "XGPT OS",
        "version": __version__,
        "runtime": runtime.as_dict(),
        # This handler is answering the request, so the API is serving; the
        # origin policy is read from the live settings instead of a literal.
        "api": {
            "state": "SERVING",
            "origin_policy": "preview_allowed" if preview_allowed else "strict",
            "remote_binding": settings.host not in {"127.0.0.1", "localhost", "::1"},
        },
        "database": {"state": "AVAILABLE" if database.health() else "ERROR"},
        "model_router": {"state": request.app.state.model_router.aggregate_state()},
        "policy": {
            "state": "ACTIVE" if gateway.actions else "NO_ACTIONS_REGISTERED",
            "authority": "Core policy engine",
            "unknown_operations": "DENY",
            "registered_actions": len(gateway.actions),
        },
        "execution_gateway": {
            "state": "NO_ACTIONS_REGISTERED" if not gateway.actions else "ACTIVE",
            "registered_actions": sorted(gateway.actions),
            "shell_exec": {
                "enabled": settings.enable_shell_exec,
                "workspace": str(request.app.state.shell_service.workspace_path()),
            },
        },
        # Scope is only the in-process mission task registry: this is not an
        # external supervisor, and the state is derived from the live tasks.
        "supervisor": {
            "state": "RUNNING" if active_tasks else "IDLE",
            "scope": "in-process mission task lifecycle",
            "owner": "MissionManager in the current Uvicorn process",
            "external_supervisor": "not configured",
            "active_tasks": active_tasks,
        },
        "memory": {"saved_items": database.memory_count()},
        "opencode": request.app.state.opencode_status.snapshot(),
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
    return {
        "state": router_state.aggregate_state(),
        "models": router_state.list_models(),
        "catalog": router_state.list_catalog(),
        "usage": router_state.usage_snapshot(),
        "autoroute": router_state.autoroute_snapshot(),
    }


@router.get("/model", dependencies=[Depends(require_session)])
async def model_command_report(
    request: Request, deep: bool = False, force: bool = False
) -> dict[str, Any]:
    """Live data behind the ``/model`` chat command.

    Only free models that answered a real ping and produced a usable response
    are returned in ``models``; paid and silent models are counted in
    ``excluded`` and never shown as usable.
    """

    # A short cache stops repeated Models-tab loads from consuming the
    # providers' per-minute free quota. `force` is an explicit fresh probe.
    report = await request.app.state.model_router.live_models(
        deep=deep, cache_seconds=45.0, force=force
    )
    request.app.state.database.add_audit(
        "user",
        "model.command",
        "ALLOW",
        {
            "deep": deep,
            "force": force,
            "cached": bool(report.get("cached")),
            "checked": report.get("checked"),
            "responsive": report.get("responsive_count"),
        },
    )
    return report


@router.get("/gateway", dependencies=[Depends(require_session)])
def gateway_snapshot(request: Request) -> dict[str, Any]:
    return request.app.state.model_router.snapshot()


@router.post("/models/refresh", dependencies=[Depends(require_session)])
async def refresh_model_catalog(request: Request) -> dict[str, Any]:
    summary = await request.app.state.model_router.refresh_catalog()
    request.app.state.database.add_audit(
        "user",
        "model.catalog.refresh",
        "ALLOW",
        {"providers": sorted(summary)},
    )
    return {"refreshed": summary, **request.app.state.model_router.snapshot()}


@router.post("/models/verify", dependencies=[Depends(require_session)])
async def verify_model_route(body: ModelVerifyRequest, request: Request) -> dict[str, Any]:
    result = await request.app.state.model_router.verify_route(
        body.route_key, deep=body.deep, probe_suite=body.probe_suite
    )
    if result is None:
        raise HTTPException(status_code=404, detail="Model route is not configured")
    request.app.state.database.add_audit(
        "user",
        "model.verify",
        result["state"],
        {"route_key": body.route_key, "deep": body.deep, "probe_suite": body.probe_suite},
    )
    return result


@router.post("/models/credentials", dependencies=[Depends(require_session)])
def save_model_credential(
    body: ProviderCredentialRequest, request: Request
) -> dict[str, Any]:
    """Store a user-supplied key without ever echoing it to the client."""

    settings: Settings = request.app.state.settings
    config = next(
        (item for item in settings.provider_configs if item.id == body.provider_id), None
    )
    if config is None:
        raise HTTPException(status_code=404, detail="Provider is not configured")
    if not config.api_key_env:
        raise HTTPException(status_code=400, detail="Provider has no credential variable")
    gateway: ExecutionGateway = request.app.state.execution_gateway
    try:
        gateway.execute_user(
            "provider.credential.save",
            {"provider_id": config.id, "api_key": body.api_key},
        )
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except CredentialError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    request.app.state.model_router.invalidate_live_cache()
    return {
        "provider_id": config.id,
        "credential_configured": bool(config.api_key),
        "providers": request.app.state.model_router.list_models(),
    }


@router.delete("/models/credentials/{provider_id}", dependencies=[Depends(require_session)])
def delete_model_credential(provider_id: str, request: Request) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    config = next(
        (item for item in settings.provider_configs if item.id == provider_id), None
    )
    if config is None:
        raise HTTPException(status_code=404, detail="Provider is not configured")
    if not config.api_key_env:
        raise HTTPException(status_code=400, detail="Provider has no credential variable")
    gateway: ExecutionGateway = request.app.state.execution_gateway
    try:
        gateway.execute_user(
            "provider.credential.delete", {"provider_id": config.id}
        )
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except CredentialError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    request.app.state.model_router.invalidate_live_cache()
    return {
        "provider_id": config.id,
        "credential_configured": bool(config.api_key),
        "providers": request.app.state.model_router.list_models(),
    }


@router.get("/models/templates", dependencies=[Depends(require_session)])
def list_model_templates(request: Request) -> dict[str, Any]:
    """Curated, safe presets; only variable names, never secret values."""

    settings: Settings = request.app.state.settings
    router_state = request.app.state.model_router
    configured_envs = {
        config.api_key_env for config in router_state.configs.values() if config.api_key
    }
    setup_ids = set(user_providers.load_ids(settings.data_dir))
    rows = []
    for template in templates.public_templates():
        row = dict(template)
        row["key_configured"] = template["env_var"] in configured_envs
        row["user_setup"] = template["id"] in setup_ids
        rows.append(row)
    return {"templates": rows}


@router.post("/models/providers", dependencies=[Depends(require_session)])
def setup_model_provider(body: ProviderSetupRequest, request: Request) -> dict[str, Any]:
    """Register a curated provider from the dashboard and store its key safely."""

    router_state: Any = request.app.state.model_router
    source = templates.get_template(body.template_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Unknown provider template")
    config = user_providers.config_for(body.template_id)
    if config is None:
        raise HTTPException(status_code=404, detail="Unknown provider template")
    gateway: ExecutionGateway = request.app.state.execution_gateway
    try:
        gateway.execute_user(
            "provider.setup",
            {"template_id": body.template_id, "api_key": body.api_key},
        )
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (CredentialError, UserProviderError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    same_env = any(
        item.api_key_env == source.env_var and item.id != config.id
        for item in router_state.configs.values()
    )
    if config.id not in router_state.configs and not same_env:
        router_state.add_provider(config)
    request.app.state.database.add_audit(
        "user",
        "model.provider.setup",
        "ALLOW",
        {"template_id": source.id, "provider_id": config.id},
    )
    return {
        "template_id": source.id,
        "provider_id": config.id,
        "providers": router_state.list_models(),
        "templates": list_model_templates(request)["templates"],
    }


@router.delete("/models/providers/{template_id}", dependencies=[Depends(require_session)])
def remove_model_provider(template_id: str, request: Request) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    router_state: Any = request.app.state.model_router
    source = templates.get_template(template_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Unknown provider template")
    config = user_providers.config_for(template_id)
    if config is None:
        raise HTTPException(status_code=404, detail="Unknown provider template")
    gateway: ExecutionGateway = request.app.state.execution_gateway
    try:
        gateway.execute_user("provider.remove", {"template_id": template_id})
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (CredentialError, UserProviderError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    if config.id not in {item.id for item in settings.provider_configs}:
        router_state.remove_provider(config.id)
    request.app.state.database.add_audit(
        "user",
        "model.provider.remove",
        "ALLOW",
        {"template_id": source.id, "provider_id": config.id},
    )
    return {
        "template_id": source.id,
        "providers": router_state.list_models(),
        "templates": list_model_templates(request)["templates"],
    }


@router.post("/models/providers/{template_id}/check", dependencies=[Depends(require_session)])
async def check_model_provider(template_id: str, request: Request) -> dict[str, Any]:
    """Run a real, bounded catalog request to validate a stored key."""

    router_state: Any = request.app.state.model_router
    source = templates.get_template(template_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Unknown provider template")
    config = user_providers.config_for(template_id)
    provider_id = config.id if config else None
    if provider_id and provider_id in router_state.configs:
        check = await router_state.check_provider(provider_id)
    else:
        check = {
            "provider_id": provider_id,
            "configured": False,
            "credential_configured": False,
            "valid": False,
            "http_status": None,
            "latency_ms": None,
            "reason": "کلیدی برای این ارائهدهنده ذخیره نشده است",
            "model_count": 0,
        }
    router_state.invalidate_live_cache()
    request.app.state.database.add_audit(
        "user",
        "model.provider.check",
        "ALLOW",
        {"template_id": source.id, "valid": bool(check and check.get("valid"))},
    )
    return {
        "template_id": source.id,
        "check": check,
        "providers": router_state.list_models(),
        "templates": list_model_templates(request)["templates"],
    }


@router.post("/models/{provider_id}/verify", dependencies=[Depends(require_session)])
async def verify_model_provider(provider_id: str, request: Request) -> dict[str, Any]:
    result = await request.app.state.model_router.verify(provider_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Provider is not configured")
    request.app.state.model_router.invalidate_live_cache()
    request.app.state.database.add_audit(
        "user", "model.verify", result["state"], {"provider_id": provider_id}
    )
    return result


@router.get("/capabilities", dependencies=[Depends(require_session)])
def list_capabilities(request: Request) -> dict[str, Any]:
    registry: CapabilityRegistry = request.app.state.capability_registry
    return {"capabilities": registry.list()}


@router.get("/device/providers", dependencies=[Depends(require_session)])
def device_providers_status(request: Request) -> dict[str, Any]:
    """Health snapshot of independent device access providers."""

    providers = request.app.state.device_providers
    return {"providers": providers.snapshot()}


@router.post("/device/providers/refresh", dependencies=[Depends(require_session)])
def device_providers_refresh(request: Request) -> dict[str, Any]:
    """Re-probe every provider with backoff (force=True bypasses backoff)."""

    providers = request.app.state.device_providers
    providers.refresh_all(force=True)
    return {"providers": providers.snapshot()}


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
        "user",
        "capability.check",
        "DENY" if record.get("probe_refused") else record["state"],
        {
            "capability_id": capability_id,
            "probe_kind": record.get("probe_kind"),
            "transport": record.get("transport"),
            **(
                {"probe_refused": True}
                if record.get("probe_refused")
                else {}
            ),
        },
    )
    return {"capability": record, "test_detail": record.get("test_detail", detail)}


@router.post("/capabilities/{capability_id}/remediate", dependencies=[Depends(require_session)])
def remediate_capability(capability_id: str, request: Request) -> dict[str, Any]:
    """Re-probe a blocked capability; never mutate the device.

    The Doze allowlist is changed only by the typed ``shizuku.doze.whitelist``
    action through ExecutionGateway with a one-time approval.
    """
    registry: CapabilityRegistry = request.app.state.capability_registry
    record, detail = registry.remediate(capability_id)
    if record is None:
        request.app.state.database.add_audit(
            "user", "capability.remediate", "DENY", {"capability_id": capability_id}
        )
        raise HTTPException(status_code=404, detail="Unknown capability")
    request.app.state.database.add_audit(
        "user",
        "capability.remediate",
        "DENY" if record.get("probe_refused") else record["state"],
        {
            "capability_id": capability_id,
            "probe_kind": record.get("probe_kind"),
            "transport": record.get("transport"),
            **(
                {"probe_refused": True}
                if record.get("probe_refused")
                else {}
            ),
        },
    )
    return {"capability": record, "test_detail": record.get("test_detail", detail)}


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


@router.get("/assistant/capability-model", dependencies=[Depends(require_session)])
def assistant_capability_model(request: Request) -> dict[str, Any]:
    """Unified capability model: five states, explicit environment and evidence."""

    orchestrator = request.app.state.orchestrator
    capabilities = orchestrator.describe_capabilities()
    return {
        "capabilities": capabilities,
        "states": sorted(CapabilityRegistry.AVAILABILITY_STATES),
    }


@router.post("/assistant/plan", dependencies=[Depends(require_session)])
def assistant_plan(
    request: Request, body: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    """Explain what Core would do; this endpoint never executes an action."""

    text = str(body.get("text", "")).strip()
    if not text:
        raise HTTPException(status_code=400, detail="Text is required")
    orchestrator = request.app.state.orchestrator
    plan = orchestrator.plan(text)
    return {"plan": plan.to_dict(), "executed": False}


@router.post("/assistant/inspect", dependencies=[Depends(require_session)])
def assistant_inspect(request: Request) -> dict[str, Any]:
    """Run the read-only device inspection used by natural-language requests."""

    registry: CapabilityRegistry = request.app.state.capability_registry
    orchestrator = request.app.state.orchestrator
    results = registry.check_inspection()
    report = orchestrator.inspection_report(results)
    verified = orchestrator.verify_device_check(results)
    request.app.state.database.add_audit(
        "user",
        "assistant.inspect",
        "VERIFIED" if verified else "UNVERIFIED",
        {"checked_count": len(results)},
    )
    return {
        "report": report,
        "verified": verified,
        "checked": [
            {
                "id": item["capability"]["id"],
                "availability": CapabilityRegistry.availability_for(
                    str(item["capability"]["state"])
                ),
                "error": item["capability"].get("failure_reason"),
            }
            for item in results
        ],
    }


@router.get("/actions", dependencies=[Depends(require_session)])
def list_registered_actions(request: Request) -> dict[str, Any]:
    gateway: ExecutionGateway = request.app.state.execution_gateway
    policy = request.app.state.policy_engine
    actions = []
    for spec in sorted(gateway.actions.values(), key=lambda item: item.id):
        decision = policy.decide(spec, "user")
        actions.append(
            {
                "id": spec.id,
                "description": spec.description,
                "risk": spec.risk.value,
                "requires_approval": decision is PolicyDecision.REQUIRE_APPROVAL,
                "model_callable": spec.model_callable,
                "parameters": tool_parameters(spec.id),
            }
        )
    return {
        "enabled": bool(gateway.actions),
        "actions": actions,
    }


# ---------------------------------------------------------------- Permission Center


def _permission_status(request: Request) -> dict[str, Any]:
    center: "Any" = request.app.state.permission_center
    registry: CapabilityRegistry = request.app.state.capability_registry
    return center.status(availability_map(registry.describe_all()))


@router.get("/permissions", dependencies=[Depends(require_session)])
def permission_center_status(request: Request) -> dict[str, Any]:
    """One-time onboarding + live grant/OS status for every capability group."""

    return _permission_status(request)


@router.post("/permissions/onboarding/complete", dependencies=[Depends(require_session)])
def permission_onboarding_complete(request: Request) -> dict[str, Any]:
    gateway: ExecutionGateway = request.app.state.execution_gateway
    try:
        gateway.execute_user("permission.onboarding.complete", {})
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return _permission_status(request)


@router.post("/permissions/{grant_id}/grant", dependencies=[Depends(require_session)])
def permission_grant(
    grant_id: str, body: PermissionGrantRequest, request: Request
) -> dict[str, Any]:
    gateway: ExecutionGateway = request.app.state.execution_gateway
    try:
        result = gateway.execute_user(
            "permission.grant",
            {
                "grant_id": grant_id,
                "acknowledged": bool(body.purpose_acknowledged),
            },
        )
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except KeyError as missing:
        raise HTTPException(status_code=404, detail=str(missing)) from missing
    except ValueError as invalid:
        raise HTTPException(status_code=422, detail=str(invalid)) from invalid
    return {"grant": result["grant"], "permissions": _permission_status(request)}


@router.post("/permissions/{grant_id}/deny", dependencies=[Depends(require_session)])
def permission_deny(grant_id: str, request: Request) -> dict[str, Any]:
    """Explicit 'not now' — recorded once, never re-asked automatically."""

    gateway: ExecutionGateway = request.app.state.execution_gateway
    try:
        result = gateway.execute_user("permission.deny", {"grant_id": grant_id})
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except KeyError as missing:
        raise HTTPException(status_code=404, detail=str(missing)) from missing
    return {"grant": result["grant"], "permissions": _permission_status(request)}


@router.post("/permissions/{grant_id}/revoke", dependencies=[Depends(require_session)])
def permission_revoke(grant_id: str, request: Request) -> dict[str, Any]:
    gateway: ExecutionGateway = request.app.state.execution_gateway
    try:
        result = gateway.execute_user("permission.revoke", {"grant_id": grant_id})
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except KeyError as missing:
        raise HTTPException(status_code=404, detail=str(missing)) from missing
    except ValueError as invalid:
        raise HTTPException(status_code=409, detail=str(invalid)) from invalid
    return {"grant": result["grant"], "permissions": _permission_status(request)}


@router.get("/shell/workspace", dependencies=[Depends(require_session)])
def shell_workspace(request: Request) -> dict[str, Any]:
    shell: ShellService = request.app.state.shell_service
    return {"workspace": str(shell.workspace_path())}


@router.get("/shell/history", dependencies=[Depends(require_session)])
def shell_history(request: Request) -> dict[str, Any]:
    shell: ShellService = request.app.state.shell_service
    return {"items": shell.list_history(limit=100)}


@router.post(
    "/missions/{mission_id}/approve-tool",
    dependencies=[Depends(require_session)],
)
async def approve_pending_tool(
    mission_id: str,
    request: Request,
    body: MissionApprovalRequest | None = Body(default=None),
) -> dict[str, Any]:
    """Approve the live Core-owned tool call and continue the mission."""

    manager = request.app.state.mission_manager
    _owned_mission(request, mission_id)
    result = manager.approve_pending_tool(
        mission_id, expected_approval_id=body.approval_id if body else None
    )
    if not result.ok:
        raise HTTPException(
            status_code=409,
            detail={"code": result.status, "message": result.message},
        )
    resumed = (
        manager.resume_mission(mission_id) if result.status == "approved" else False
    )
    return {
        "approved": True,
        "already_applied": result.status == "already_applied",
        "resumed": resumed,
        "mission": result.mission or manager.get(mission_id),
    }


@router.post(
    "/missions/{mission_id}/deny-tool",
    dependencies=[Depends(require_session)],
)
async def deny_pending_tool(
    mission_id: str,
    request: Request,
    body: MissionApprovalRequest | None = Body(default=None),
) -> dict[str, Any]:
    """Deny the live approval once and stop the mission without executing it."""

    manager = request.app.state.mission_manager
    _owned_mission(request, mission_id)
    result = manager.deny_pending_tool(
        mission_id, expected_approval_id=body.approval_id if body else None
    )
    if not result.ok:
        raise HTTPException(
            status_code=409,
            detail={"code": result.status, "message": result.message},
        )
    return {
        "denied": True,
        "already_denied": result.status == "already_denied",
        "mission": result.mission or manager.get(mission_id),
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


@router.post("/approvals/{approval_id}/deny", dependencies=[Depends(require_session)])
def deny_action_approval(
    approval_id: str, body: ActionApprovalDeny, request: Request
) -> dict[str, Any]:
    gateway: ExecutionGateway = request.app.state.execution_gateway
    if not gateway.approvals.deny(approval_id, body.action_id, actor="user"):
        raise HTTPException(
            status_code=409,
            detail="Approval is expired, mismatched, or no longer pending",
        )
    return {"denied": True, "approval_id": approval_id}


def _conversation_payload(row: Any) -> dict[str, Any]:
    archived = row["archived"] if "archived" in row.keys() else 0
    return {
        "id": row["id"],
        "title": row["title"],
        "archived": bool(archived),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _conversation_messages(rows: list[Any]) -> list[dict[str, Any]]:
    return [
        {
            "id": row["id"],
            "mission_id": row["mission_id"],
            "role": row["role"],
            "content": row["content"],
            "created_at": row["created_at"],
        }
        for row in rows
    ]


def _owned_conversation(request: Request, conversation_id: str) -> Any:
    database: Database = request.app.state.database
    row = database.get_conversation(conversation_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    token_hash = request.state.session_token_hash
    owner = row["owner_token_hash"] if "owner_token_hash" in row.keys() else None
    if owner not in (None, token_hash):
        raise HTTPException(status_code=403, detail="Conversation belongs to another session")
    database.claim_conversation(token_hash, conversation_id)
    return database.get_conversation(conversation_id)


def _owned_mission(request: Request, mission_id: str) -> Any:
    """Return a mission only when the current session owns its conversation.

    Mission mutation endpoints (read history, approve/deny tool calls, cancel,
    delete) previously accepted any authenticated session. Ownership lives on
    the parent conversation, so derive it the same way conversations do and
    refuse cross-session access with 403.
    """

    database: Database = request.app.state.database
    row = database.get_mission(mission_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Mission not found")
    keys = row.keys() if hasattr(row, "keys") else ()
    conversation_id = row["conversation_id"] if "conversation_id" in keys else None
    if not conversation_id:
        # No ownership evidence exists for a mission without a conversation.
        # Do not expose it to an arbitrary session.
        raise HTTPException(status_code=403, detail="Mission belongs to another session")
    token_hash = request.state.session_token_hash
    conversation = database.get_conversation(str(conversation_id))
    if conversation is None:
        raise HTTPException(status_code=404, detail="Mission not found")
    owner = conversation["owner_token_hash"] if "owner_token_hash" in conversation.keys() else None
    if owner not in (None, token_hash):
        raise HTTPException(status_code=403, detail="Mission belongs to another session")
    database.claim_conversation(token_hash, str(conversation_id))
    return row


def _resolve_current_conversation(request: Request) -> str:
    """Resolve the session's stable conversation, creating one on first use."""
    database: Database = request.app.state.database
    token_hash = request.state.session_token_hash
    current = database.get_session_conversation(token_hash)
    if current and database.get_conversation(current) is not None:
        return current
    gateway: ExecutionGateway = request.app.state.execution_gateway
    recent = database.list_conversations(token_hash, limit=1)
    if recent:
        conversation_id = str(recent[0]["id"])
        gateway.execute_user(
            "conversation.claim",
            {"conversation_id": conversation_id, "owner_token_hash": token_hash},
        )
        return conversation_id
    created = gateway.execute_user(
        "conversation.create", {"owner_token_hash": token_hash}
    )
    return str(created["conversation_id"])


@router.get("/conversations/current", dependencies=[Depends(require_session)])
def current_conversation(request: Request) -> dict[str, Any]:
    database: Database = request.app.state.database
    conversation_id = _resolve_current_conversation(request)
    row = database.get_conversation(conversation_id)
    return {
        "conversation": _conversation_payload(row),
        "messages": _conversation_messages(
            database.list_conversation_messages(conversation_id, limit=200)
        ),
    }


@router.get("/conversations", dependencies=[Depends(require_session)])
def list_conversations(request: Request) -> dict[str, Any]:
    query = request.query_params.get("query", "").strip()
    include_archived = request.query_params.get("archived", "0") == "1"
    rows = request.app.state.database.list_conversations(
        request.state.session_token_hash,
        limit=100,
        query=query,
        include_archived=include_archived,
    )
    return {"conversations": [_conversation_payload(row) for row in rows]}


@router.post("/conversations", status_code=201, dependencies=[Depends(require_session)])
def create_conversation(request: Request) -> dict[str, Any]:
    gateway: ExecutionGateway = request.app.state.execution_gateway
    database: Database = request.app.state.database
    try:
        result = gateway.execute_user(
            "conversation.create",
            {"owner_token_hash": request.state.session_token_hash},
        )
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {
        "conversation": _conversation_payload(
            database.get_conversation(result["conversation_id"])
        )
    }


@router.post(
    "/conversations/{conversation_id}/activate",
    dependencies=[Depends(require_session)],
)
def activate_conversation(conversation_id: str, request: Request) -> dict[str, Any]:
    row = _owned_conversation(request, conversation_id)
    gateway: ExecutionGateway = request.app.state.execution_gateway
    try:
        gateway.execute_user(
            "conversation.activate",
            {
                "conversation_id": conversation_id,
                "owner_token_hash": request.state.session_token_hash,
            },
        )
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {"conversation": _conversation_payload(row)}


@router.patch(
    "/conversations/{conversation_id}", dependencies=[Depends(require_session)]
)
def rename_conversation(
    conversation_id: str,
    request: Request,
    body: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    _owned_conversation(request, conversation_id)
    title = str(body.get("title", "")).strip()
    if not title or len(title) > 120:
        raise HTTPException(status_code=400, detail="Title must be 1-120 characters")
    gateway: ExecutionGateway = request.app.state.execution_gateway
    try:
        gateway.execute_user(
            "conversation.rename",
            {
                "conversation_id": conversation_id,
                "owner_token_hash": request.state.session_token_hash,
                "title": title,
            },
        )
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {
        "conversation": _conversation_payload(
            request.app.state.database.get_conversation(conversation_id)
        )
    }


@router.post(
    "/conversations/{conversation_id}/archive",
    dependencies=[Depends(require_session)],
)
def archive_conversation(conversation_id: str, request: Request) -> dict[str, Any]:
    _owned_conversation(request, conversation_id)
    gateway: ExecutionGateway = request.app.state.execution_gateway
    try:
        gateway.execute_user(
            "conversation.archive",
            {
                "conversation_id": conversation_id,
                "owner_token_hash": request.state.session_token_hash,
            },
        )
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {
        "conversation": _conversation_payload(
            request.app.state.database.get_conversation(conversation_id)
        )
    }


@router.post(
    "/conversations/{conversation_id}/restore",
    dependencies=[Depends(require_session)],
)
def restore_conversation(conversation_id: str, request: Request) -> dict[str, Any]:
    _owned_conversation(request, conversation_id)
    gateway: ExecutionGateway = request.app.state.execution_gateway
    try:
        gateway.execute_user(
            "conversation.restore",
            {
                "conversation_id": conversation_id,
                "owner_token_hash": request.state.session_token_hash,
            },
        )
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {
        "conversation": _conversation_payload(
            request.app.state.database.get_conversation(conversation_id)
        )
    }


@router.delete(
    "/conversations/{conversation_id}", dependencies=[Depends(require_session)]
)
def delete_conversation(conversation_id: str, request: Request) -> dict[str, Any]:
    if request.query_params.get("confirm") != "1":
        raise HTTPException(status_code=400, detail="Explicit confirmation is required")
    _owned_conversation(request, conversation_id)
    gateway: ExecutionGateway = request.app.state.execution_gateway
    try:
        gateway.execute_user(
            "conversation.delete",
            {
                "conversation_id": conversation_id,
                "owner_token_hash": request.state.session_token_hash,
            },
        )
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found") from exc
    return {"deleted": True, "conversation_id": conversation_id}


@router.get(
    "/conversations/{conversation_id}/messages",
    dependencies=[Depends(require_session)],
)
def conversation_messages(conversation_id: str, request: Request) -> dict[str, Any]:
    _owned_conversation(request, conversation_id)
    rows = request.app.state.database.list_conversation_messages(
        conversation_id, limit=500
    )
    return {"messages": _conversation_messages(rows)}


@router.get("/missions", dependencies=[Depends(require_session)])
def list_missions(request: Request) -> dict[str, Any]:
    return {
        "missions": request.app.state.mission_manager.list(
            token_hash=request.state.session_token_hash
        )
    }


@router.post("/missions", status_code=202, dependencies=[Depends(require_session)])
async def create_mission(body: MissionCreate, request: Request) -> dict[str, Any]:
    manager = request.app.state.mission_manager
    if body.conversation_id:
        conversation = _owned_conversation(request, body.conversation_id)
        conversation_id = str(conversation["id"])
        request.app.state.execution_gateway.execute_user(
            "conversation.activate",
            {
                "conversation_id": conversation_id,
                "owner_token_hash": request.state.session_token_hash,
            },
        )
    else:
        conversation_id = _resolve_current_conversation(request)
    mission = await manager.create(body, conversation_id=conversation_id)
    return {"mission": mission}


@router.get("/missions/{mission_id}", dependencies=[Depends(require_session)])
def get_mission(mission_id: str, request: Request) -> dict[str, Any]:
    row = _owned_mission(request, mission_id)
    return {"mission": request.app.state.mission_manager.serialize(row)}


@router.get("/missions/{mission_id}/messages", dependencies=[Depends(require_session)])
def list_messages(mission_id: str, request: Request) -> dict[str, Any]:
    _owned_mission(request, mission_id)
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


@router.get(
    "/missions/{mission_id}/event-history", dependencies=[Depends(require_session)]
)
def mission_event_history(mission_id: str, request: Request) -> dict[str, Any]:
    """Return bounded durable event history so terminal missions can be restored."""

    database: Database = request.app.state.database
    _owned_mission(request, mission_id)
    rows = database.list_events(mission_id, 0, 200)
    return {
        "events": [
            {
                "id": int(row["id"]),
                "mission_id": row["mission_id"],
                "event_type": row["event_type"],
                "message": row["message"],
                "data": json.loads(row["data_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]
    }


@router.get("/missions/{mission_id}/events", dependencies=[Depends(require_session)])
async def mission_events(mission_id: str, request: Request) -> StreamingResponse:
    manager = request.app.state.mission_manager
    _owned_mission(request, mission_id)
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
    _owned_mission(request, mission_id)
    gateway: ExecutionGateway = request.app.state.execution_gateway
    try:
        await gateway.execute_user_async("mission.cancel", {"mission_id": mission_id})
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=409, detail="Mission cannot be cancelled in its current state"
        ) from exc
    return {"cancelled": True}


@router.delete("/missions/{mission_id}", dependencies=[Depends(require_session)])
async def delete_mission(mission_id: str, request: Request) -> dict[str, bool]:
    _owned_mission(request, mission_id)
    gateway: ExecutionGateway = request.app.state.execution_gateway
    try:
        await gateway.execute_user_async("mission.delete", {"mission_id": mission_id})
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Mission not found") from exc
    return {"deleted": True}


@router.get("/memory", dependencies=[Depends(require_session)])
def list_memory(request: Request, q: str = "") -> dict[str, Any]:
    query = q[:100]
    return {"items": request.app.state.memory_manager.search(query)}


@router.post("/memory", status_code=201, dependencies=[Depends(require_session)])
def create_memory(body: MemoryCreate, request: Request) -> dict[str, Any]:
    gateway: ExecutionGateway = request.app.state.execution_gateway
    try:
        result = gateway.execute_user(
            "memory.save",
            {
                "category": body.category,
                "title": body.title,
                "content": body.content,
                "tags": list(body.tags),
                "confidence": body.confidence,
                "kind": body.kind,
            },
        )
    except (ReservedMemoryError, SensitiveDataError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {"item": result["item"]}


@router.delete("/memory/{memory_id}", dependencies=[Depends(require_session)])
def delete_memory(memory_id: str, request: Request) -> dict[str, bool]:
    gateway: ExecutionGateway = request.app.state.execution_gateway
    try:
        # Soft delete: a direct user delete stays reversible through
        # /memory/{id}/restore, matching the in-chat approval wording and the
        # project rule that user data is never destroyed silently.
        gateway.execute_user("memory.delete", {"memory_id": memory_id, "hard": False})
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Memory item not found") from exc
    return {"deleted": True}


@router.put("/memory/{memory_id}", dependencies=[Depends(require_session)])
def update_memory(memory_id: str, body: dict[str, Any], request: Request) -> dict[str, Any]:
    gateway: ExecutionGateway = request.app.state.execution_gateway
    try:
        result = gateway.execute_user(
            "memory.update", {"memory_id": memory_id, "patch": body}
        )
    except (ReservedMemoryError, SensitiveDataError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        message = str(exc)
        status_code = 404 if "not found" in message else 422
        raise HTTPException(status_code=status_code, detail=message) from exc
    return {"item": result["item"]}


@router.post("/memory/{memory_id}/restore", dependencies=[Depends(require_session)])
def restore_memory(memory_id: str, request: Request) -> dict[str, bool]:
    gateway: ExecutionGateway = request.app.state.execution_gateway
    try:
        gateway.execute_user("memory.restore", {"memory_id": memory_id})
    except PolicyDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=404, detail="Memory item not found or not deleted"
        ) from exc
    return {"restored": True}


@router.get("/memory/{memory_id}/versions", dependencies=[Depends(require_session)])
def memory_versions(memory_id: str, request: Request) -> dict[str, Any]:
    return {"versions": request.app.state.memory_manager.versions(memory_id)}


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


# ---------------------------------------------------------------- intelligence
@router.post("/intent/analyze", dependencies=[Depends(require_session)])
def analyze_intent(body: IntentAnalyzeRequest, request: Request) -> dict[str, Any]:
    """Explain how XGPT understood a request, without executing anything."""

    engine = request.app.state.intent_engine
    intent = engine.analyze(body.text, body.context)
    return {"intent": intent.to_dict(), "executed": False}


@router.get("/brain", dependencies=[Depends(require_session)])
def project_brain(request: Request) -> dict[str, Any]:
    """Aggregate project DNA, tiered memory, decisions and tool evidence."""

    database: Database = request.app.state.database
    gateway: ExecutionGateway = request.app.state.execution_gateway
    memory = request.app.state.memory_manager.search("", 50)
    kinds: dict[str, int] = {}
    categories: dict[str, int] = {}
    for item in memory:
        kinds[item["kind"]] = kinds.get(item["kind"], 0) + 1
        categories[item["category"]] = categories.get(item["category"], 0) + 1
    decisions = []
    for row in database.list_audit(120):
        if row["action"].startswith(("mission.autopilot", "diagnostics.repair", "memory.")):
            decisions.append(
                {
                    "id": row["id"],
                    "actor": row["actor"],
                    "action": row["action"],
                    "decision": row["decision"],
                    "mission_id": row["mission_id"],
                    "details": json.loads(row["details_json"]),
                    "created_at": row["created_at"],
                }
            )
        if len(decisions) >= 12:
            break
    registry: CapabilityRegistry = request.app.state.capability_registry
    capabilities = registry.list()
    opencode = request.app.state.opencode_status.snapshot()
    return {
        "project": PROJECT_DNA,
        "product_stage": "autonomous-assistant",
        "source": provenance.snapshot(database),
        "knowledge_graph": request.app.state.knowledge_graph.summary(),
        "memory": {
            "count": len(memory),
            "kinds": kinds,
            "categories": categories,
            "recent": memory[:12],
        },
        "decisions": decisions,
        "capabilities": {
            "available": [item["id"] for item in capabilities if item["state"] == "AVAILABLE"],
            "total": len(capabilities),
        },
        "tools": tool_registry(gateway),
        "opencode": {
            "installed": opencode["installed"],
            "path": opencode["binary_path"],
            "integration": opencode["integration"],
            "server": opencode,
        },
    }


@router.get("/brain/graph", dependencies=[Depends(require_session)])
def brain_graph(request: Request, limit: int = 50) -> dict[str, Any]:
    """Return a bounded, evidence-backed slice of the local knowledge graph."""

    graph: KnowledgeGraph = request.app.state.knowledge_graph
    return graph.snapshot(limit)


@router.get("/brain/search", dependencies=[Depends(require_session)])
def brain_search(request: Request, q: str = "", limit: int = 50) -> dict[str, Any]:
    """Rank real graph nodes lexically with a bounded graph-neighbour signal."""

    graph: KnowledgeGraph = request.app.state.knowledge_graph
    return graph.search(q[:200], limit)


# ---------------------------------------------------- self engineering
@router.get("/engineering", dependencies=[Depends(require_session)])
def engineering_snapshot(request: Request, refresh: bool = False) -> dict[str, Any]:
    """Read-only self-knowledge, criticism, innovation and improvement plans."""

    engine = request.app.state.self_engineering
    return engine.snapshot(refresh=refresh)


@router.get("/engineering/answer", dependencies=[Depends(require_session)])
def engineering_answer(request: Request, q: str = "") -> dict[str, Any]:
    """Answer an engineering question from live evidence; executes nothing."""

    engine = request.app.state.self_engineering
    return engine.answer(q[:500])


# --------------------------------------------------------------- terminal
@router.get("/terminal", dependencies=[Depends(require_session)])
def terminal_audit(request: Request) -> dict[str, Any]:
    terminal = request.app.state.terminal
    return {"audit": terminal.audit(), "profiles": terminal.list_profiles()}


@router.get("/terminal/profiles/{profile_id}", dependencies=[Depends(require_session)])
def terminal_profile(profile_id: str, request: Request) -> dict[str, Any]:
    if profile_id not in PROFILES:
        raise HTTPException(status_code=404, detail="Unknown terminal profile")
    return {"profile": request.app.state.terminal.preview(profile_id)}


# -------------------------------------------------------------------- tools
@router.get("/tools", dependencies=[Depends(require_session)])
def list_tools(request: Request) -> dict[str, Any]:
    gateway: ExecutionGateway = request.app.state.execution_gateway
    tools = tool_registry(gateway)
    return {"tools": tools, "count": len(tools)}


# -------------------------------------------------------------- diagnostics
@router.get("/diagnostics", dependencies=[Depends(require_session)])
def diagnostics(request: Request) -> dict[str, Any]:
    return request.app.state.diagnostics.run()


@router.get("/selfcheck", dependencies=[Depends(require_session)])
def selfcheck(request: Request, fresh: bool = False) -> dict[str, Any]:
    """Evidence-based audit with root causes and safe remediation paths."""

    return request.app.state.self_audit.report(fresh=fresh)


@router.post("/selfcheck/heal", dependencies=[Depends(require_session)])
async def selfcheck_heal(request: Request) -> dict[str, Any]:
    """Apply only allowlisted, low-risk repairs for auto-fixable findings."""

    return await request.app.state.self_audit.heal()


@router.get("/dashboard/health", dependencies=[Depends(require_session)])
def dashboard_health(request: Request) -> dict[str, Any]:
    """Live per-section dashboard health built from read-only probes."""

    return request.app.state.dashboard_health.check()


@router.post("/dashboard/health/heal", dependencies=[Depends(require_session)])
async def dashboard_health_heal(request: Request) -> dict[str, Any]:
    """Repair failing dashboard sections through the existing allowlist only."""

    return await request.app.state.dashboard_health.heal()


@router.post(
    "/diagnostics/{repair_id}/repair", dependencies=[Depends(require_session)]
)
async def run_repair(repair_id: str, request: Request) -> dict[str, Any]:
    try:
        result = await request.app.state.diagnostics.repair(repair_id)
    except ValueError as invalid:
        raise HTTPException(status_code=404, detail=str(invalid)) from invalid
    return {"status": "executed", **result}
