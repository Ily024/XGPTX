from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from xgpt_os import __version__
from xgpt_os.api.routes import router
from xgpt_os.config import Settings
from xgpt_os.core.autopilot import Autopilot
from xgpt_os.core.dashboard_health import DashboardHealthAgent
from xgpt_os.core.diagnostics import SystemDiagnostics
from xgpt_os.core.intent import IntentEngine
from xgpt_os.core.orchestrator import UnifiedOrchestrator
from xgpt_os.core.knowledge import KnowledgeGraph
from xgpt_os.core.memory import MemoryManager
from xgpt_os.core.missions import MissionManager
from xgpt_os.core.policy import ApprovalManager, ExecutionGateway, PolicyEngine
from xgpt_os.core.self_audit import SelfAudit
from xgpt_os.core.self_engineering import SelfEngineeringEngine
from xgpt_os.core.tools import WorkspaceTools
from xgpt_os.database import Database
from xgpt_os.device.registry import CapabilityRegistry
from xgpt_os.device.shell import ShellService
from xgpt_os.device.terminal_intel import TerminalIntelligence
from xgpt_os.device.termux import TermuxAPIAdapter
from xgpt_os.opencode import OpenCodeStatus
from xgpt_os.providers.credentials import load_into_environ
from xgpt_os.providers.router import ModelRouter
from xgpt_os.runtime import ServiceInfo, detect_service, runtime_mode_for_self
from xgpt_os.security import (
    BrowserSecurityMiddleware,
    InMemoryRateLimitMiddleware,
    PairingService,
    RequestSizeLimitMiddleware,
    SecurityHeadersMiddleware,
)

logger = logging.getLogger("xgpt")
PROJECT_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = PROJECT_ROOT.parent
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"


def create_app(
    settings: Settings | None = None,
    *,
    pairing_code: str | None = None,
    database: Database | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    load_into_environ(settings.data_dir, settings.provider_configs)
    database = database or Database(settings.database_path)
    service = (
        ServiceInfo(manager="none", state="unknown")
        if settings.environment == "test"
        else detect_service()
    )
    process_started_at = time.time()
    memory = MemoryManager(database)
    knowledge_graph = KnowledgeGraph(database, project_root=REPO_ROOT)
    model_router = ModelRouter(settings, database=database)
    policy_engine = PolicyEngine()
    approval_manager = ApprovalManager(database)
    from xgpt_os.device.permissions import PermissionCenter

    permission_center = PermissionCenter(settings.data_dir)
    execution_gateway = ExecutionGateway(
        database,
        policy_engine,
        approval_manager,
        permission_gate=permission_center.gate,
    )
    capability_registry = CapabilityRegistry(
        database, permission_center=permission_center
    )
    from xgpt_os.device.providers import DeviceProviderRegistry

    device_providers = DeviceProviderRegistry()

    def _probe_native_termux() -> bool:
        return TermuxAPIAdapter.termux_environment_detected() or TermuxAPIAdapter.proot_environment_detected()

    def _probe_termux_api() -> bool:
        record, _ = capability_registry.check("termux_api.battery.read", fresh=False)
        return bool(record and record.get("state") == "AVAILABLE")

    def _probe_shizuku() -> bool:
        record, _ = capability_registry.check("termux.shizuku", fresh=False)
        return bool(record and record.get("state") == "AVAILABLE")

    device_providers.register("native_termux", "Native Termux / PRoot", _probe_native_termux)
    device_providers.register("termux_api", "Termux:API", _probe_termux_api)
    device_providers.register("shizuku_rish", "Shizuku (rish)", _probe_shizuku)
    device_providers.refresh_all()
    terminal = TerminalIntelligence(settings.data_dir)
    workspace_tools = WorkspaceTools(PROJECT_ROOT.parent, settings.data_dir)
    workspace_tools.register(execution_gateway)
    from xgpt_os.device.actions import register_terminal_actions

    register_terminal_actions(execution_gateway, terminal)
    from xgpt_os.core.memory import register_memory_actions

    register_memory_actions(execution_gateway, memory, knowledge_graph)
    if settings.enable_termux_actions:
        from xgpt_os.device.actions import register_shizuku_actions, register_termux_actions

        register_termux_actions(execution_gateway)
        register_shizuku_actions(
            execution_gateway,
            dashboard_url=f"http://127.0.0.1:{settings.port}/",
            data_dir=settings.data_dir,
        )
        from xgpt_os.device.actions import register_device_read_actions
        from xgpt_os.device.shizuku import ShizukuRishAdapter

        register_device_read_actions(
            execution_gateway, shizuku=ShizukuRishAdapter()
        )
    shell_service = ShellService(database, settings)
    if settings.enable_shell_exec:
        from xgpt_os.device.actions import register_shell_actions

        register_shell_actions(execution_gateway, shell_service)
    diagnostics = SystemDiagnostics(
        settings,
        database,
        capability_registry,
        model_router,
        terminal,
        shell_service,
        execution_gateway,
    )
    self_audit = SelfAudit(
        settings,
        database,
        capability_registry,
        diagnostics,
        execution_gateway,
        project_root=PROJECT_ROOT,
        frontend_dist=FRONTEND_DIST,
    )
    intent_engine = IntentEngine()
    orchestrator = UnifiedOrchestrator(
        capability_registry, intent_engine=intent_engine, gateway=execution_gateway
    )
    opencode_status = OpenCodeStatus(
        probe_legacy=settings.environment != "test"
    )
    self_engineering = SelfEngineeringEngine(
        project_root=REPO_ROOT,
        database=database,
        gateway=execution_gateway,
        capability_registry=capability_registry,
        model_router=model_router,
        device_providers=device_providers,
        knowledge_graph=knowledge_graph,
        opencode_status=opencode_status,
        shell_enabled=settings.enable_shell_exec,
        termux_actions_enabled=settings.enable_termux_actions,
        settings=settings,
        self_audit=self_audit,
        permission_center=permission_center,
    )
    autopilot = Autopilot(
        database,
        capability_registry,
        memory,
        settings,
        terminal,
        gateway=execution_gateway,
        diagnostics=diagnostics,
        self_audit=self_audit,
        orchestrator=orchestrator,
        self_engineering=self_engineering,
    )
    pairing = PairingService(
        database,
        settings,
        pairing_code,
        pairing_code_path=settings.data_dir / "pairing-code.json",
    )
    mission_manager = MissionManager(
        database,
        model_router,
        memory,
        settings,
        execution_gateway=execution_gateway,
        autopilot=autopilot,
        shell_service=shell_service,
    )
    from xgpt_os.core.user_actions import register_user_actions

    register_user_actions(
        execution_gateway,
        database=database,
        settings=settings,
        permission_center=permission_center,
        mission_manager=mission_manager,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        interrupted = database.interrupt_running_missions()
        if interrupted:
            logger.warning("Marked %s interrupted mission(s) after runtime restart", interrupted)
        try:
            # Read-only source scan + audit/memory evidence; never a startup gate.
            await asyncio.to_thread(knowledge_graph.ensure_built)
        except Exception:
            logger.warning("Knowledge graph build failed; existing snapshot remains available")
        app.state.started_at = time.monotonic()
        app.state.runtime_mode = runtime_mode_for_self(service=service)
        if settings.environment != "test":
            logger.info(
                "A one-time pairing code is stored in the private state directory; "
                "run `xgpt pairing-code` in a local terminal to view it."
            )
        if settings.catalog_refresh_on_start and settings.environment != "test":
            try:
                await asyncio.wait_for(model_router.refresh_catalog(), timeout=20.0)
            except Exception:
                # Catalog discovery is an enhancement, never a startup gate.
                logger.warning("Model catalog refresh failed; configured routes remain available")

        # Evidence-based capability auto-check: the dashboard should never show
        # a stale "unknown/disabled" when the device can actually be probed.
        capability_watcher: asyncio.Task[None] | None = None
        self_audit_task: asyncio.Task[None] | None = None
        if (
            settings.startup_capability_probe
            and settings.environment != "test"
            and TermuxAPIAdapter.termux_environment_detected()
        ):
            registry = app.state.capability_registry

            async def _auto_check_capabilities() -> None:
                try:
                    await asyncio.wait_for(
                        asyncio.to_thread(registry.check_all_termux), timeout=90.0
                    )
                except Exception:
                    logger.warning(
                        "Startup capability auto-check incomplete; on-demand checks remain available"
                    )

            asyncio.create_task(_auto_check_capabilities())

            async def _capability_watch() -> None:
                """Self-heal blocked capabilities without user action.

                Runs only while a Termux/Shizuku capability is not available, so
                the cost is zero in the healthy case. The next pass re-probes and
                records fresh evidence; it never changes device settings. Any
                Doze mutation requires a separate one-time approval.
                """

                while True:
                    await asyncio.sleep(300)
                    try:
                        blocked = any(
                            item["id"].startswith(("termux", "shizuku"))
                            and item["state"]
                            in {
                                "BLOCKED_BY_SYSTEM",
                                "DISCONNECTED",
                                "DEGRADED",
                                "NOT_INSTALLED",
                                "PERMISSION_REQUIRED",
                            }
                            for item in registry.list()
                        )
                        if not blocked:
                            continue
                        await asyncio.wait_for(
                            asyncio.to_thread(registry.check_all_termux), timeout=120.0
                        )
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.warning(
                            "Background capability re-check failed; next pass continues"
                        )

            capability_watcher = asyncio.create_task(_capability_watch())

        if settings.environment != "test":

            async def _self_audit_loop() -> None:
                """Refresh the self-audit and apply only safe allowlisted repairs."""

                await asyncio.sleep(10)
                while True:
                    try:
                        await self_audit.heal()
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        # Keep the traceback: a silent repeated failure used to
                        # hide the real repair defect from runtime diagnostics.
                        logger.exception("Self-audit pass failed; the next pass continues")
                    await asyncio.sleep(settings.self_audit_interval_seconds)

            self_audit_task = asyncio.create_task(_self_audit_loop())
        try:
            yield
        finally:
            if capability_watcher is not None:
                capability_watcher.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await capability_watcher
            if self_audit_task is not None:
                self_audit_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await self_audit_task
            await mission_manager.shutdown()

    app = FastAPI(
        title="XGPT OS Local API",
        version=__version__,
        docs_url="/api/docs" if settings.is_development else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.is_development else None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.database = database
    app.state.knowledge_graph = knowledge_graph
    app.state.pairing = pairing
    app.state.memory_manager = memory
    app.state.model_router = model_router
    app.state.policy_engine = policy_engine
    app.state.execution_gateway = execution_gateway
    app.state.permission_center = permission_center
    app.state.shell_service = shell_service
    app.state.mission_manager = mission_manager
    app.state.capability_registry = capability_registry
    app.state.device_providers = device_providers
    app.state.terminal = terminal
    app.state.diagnostics = diagnostics
    app.state.self_audit = self_audit
    app.state.dashboard_health = DashboardHealthAgent(state=app.state)
    app.state.self_engineering = self_engineering
    app.state.autopilot = autopilot
    app.state.intent_engine = intent_engine
    app.state.orchestrator = orchestrator
    app.state.opencode_status = opencode_status
    app.state.started_at = time.monotonic()
    app.state.runtime_service = service
    app.state.process_pid = os.getpid()
    app.state.process_started_at = process_started_at
    app.state.runtime_mode = runtime_mode_for_self(service=service)

    app.add_middleware(RequestSizeLimitMiddleware, max_bytes=settings.max_request_bytes)
    app.add_middleware(
        InMemoryRateLimitMiddleware, requests_per_minute=settings.rate_limit_per_minute
    )
    app.add_middleware(BrowserSecurityMiddleware, settings=settings)
    app.add_middleware(SecurityHeadersMiddleware)
    app.include_router(router)

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> JSONResponse:
        healthy = database.health()
        return JSONResponse(
            {"status": "ok" if healthy else "degraded", "service": "xgpt-os"},
            status_code=200 if healthy else 503,
        )

    if FRONTEND_DIST.exists():
        assets_dir = FRONTEND_DIST / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
        def frontend_fallback(path: str) -> Response:
            # Unknown API paths are NOT screens: they must never answer
            # 200 + HTML (health probes and client fetches would read the
            # SPA shell as success). Registered API routes win over this
            # catch-all; only unrouted api/* falls through here.
            if path.startswith("api/"):
                return JSONResponse({"detail": "Not Found"}, status_code=404)
            requested = FRONTEND_DIST / path
            if path and requested.is_file() and FRONTEND_DIST in requested.resolve().parents:
                return FileResponse(requested)
            index = FRONTEND_DIST / "index.html"
            if index.exists():
                return FileResponse(index)
            return FileResponse(FRONTEND_DIST / "index.html", status_code=503)

    return app


app = create_app()
