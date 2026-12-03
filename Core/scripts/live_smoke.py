#!/usr/bin/env python3
"""Live contract smoke test for the running XGPT service.

Read-only by default. It authenticates with a real handoff token, then checks
the same endpoints the dashboard uses: health, capabilities, diagnostics,
tools, brain, knowledge graph, terminal, workspace reads, search, and git status.

With ``--with-write`` it also proves the one-use approval contract end to end
by writing a scratch file inside the repository, verifying the returned SHA-256
against the file on disk, confirming the approval cannot be replayed, and
removing the scratch file afterwards.

Exit code 0 means every check passed; 1 means at least one check failed.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

import httpx

from xgpt_os.config import Settings
from xgpt_os.security import issue_handoff_token

SCRATCH_RELATIVE = "Core/.xgpt-live-smoke.txt"
SCRATCH_BODY = "xgpt live smoke\n"


class Smoke:
    def __init__(self) -> None:
        self.rows: list[tuple[str, bool, str]] = []

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.rows.append((name, bool(ok), detail))
        print(("PASS" if ok else "FAIL"), name, "|", detail[:160])
        return bool(ok)

    def summary(self) -> int:
        failed = [name for name, ok, _ in self.rows if not ok]
        print(f"\nSUMMARY {len(self.rows) - len(failed)}/{len(self.rows)} passed")
        if failed:
            print("FAILED:", ", ".join(failed))
            return 1
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:41813")
    parser.add_argument("--data-dir", default=str(Path.home() / ".local/share/xgpt-os"))
    parser.add_argument("--with-write", action="store_true", help="also test the approval write flow")
    args = parser.parse_args()

    smoke = Smoke()
    settings = Settings(data_dir=Path(args.data_dir), port=41813)
    scratch = Path.home() / "XGPT" / SCRATCH_RELATIVE

    with httpx.Client(base_url=args.base, timeout=120, headers={"Origin": args.base}) as client:
        health = client.get("/api/v1/health")
        smoke.check(
            "health",
            health.status_code == 200 and health.json().get("status") == "ok",
            f"status={health.status_code}",
        )

        handoff = client.post(
            "/api/v1/auth/handoff", json={"token": issue_handoff_token(settings.data_dir)}
        )
        if not smoke.check("handoff auth", handoff.status_code == 200, f"status={handoff.status_code}"):
            return smoke.summary()
        headers = {"X-CSRF-Token": client.cookies.get("xgpt_csrf")}

        capabilities = client.get("/api/v1/capabilities", headers=headers).json()["capabilities"]
        available = sum(1 for item in capabilities if item["state"] == "AVAILABLE")
        smoke.check(
            "capabilities",
            bool(capabilities)
            and all(
                item.get("state") in {
                    "AVAILABLE", "DEGRADED", "BLOCKED", "UNAVAILABLE", "UNKNOWN"
                }
                for item in capabilities
            ),
            f"{available}/{len(capabilities)} available; "
            f"{len(capabilities) - available} honestly not available",
        )

        assistant_model = client.get(
            "/api/v1/assistant/capability-model", headers=headers
        ).json()
        smoke.check(
            "assistant capability model",
            bool(assistant_model["capabilities"])
            and set(assistant_model["states"])
            == {
                "AVAILABLE", "DEGRADED", "BLOCKED", "UNAVAILABLE", "UNKNOWN"
            }
            and all(
                {
                    "capability_id", "provider", "environment", "availability",
                    "permission_status", "last_verified_at", "evidence", "error",
                    "supported_actions", "risk_level",
                } <= set(item)
                for item in assistant_model["capabilities"]
            ),
            f"{len(assistant_model['capabilities'])} projected capabilities",
        )
        assistant_plan = client.post(
            "/api/v1/assistant/plan", headers=headers,
            json={"text": "گوشیم رو بررسی کن"},
        ).json()
        smoke.check(
            "assistant plan never executes",
            assistant_plan.get("executed") is False
            and assistant_plan.get("plan", {}).get("intent_id") == "device.inspect",
            f"intent={assistant_plan.get('plan', {}).get('intent_id')}",
        )
        assistant_inspection = client.post(
            "/api/v1/assistant/inspect", headers=headers
        ).json()
        checked_ids = {item["id"] for item in assistant_inspection.get("checked", [])}
        smoke.check(
            "assistant safe inspection",
            bool(assistant_inspection.get("report"))
            and isinstance(assistant_inspection.get("verified"), bool)
            and bool(checked_ids)
            and not (
                {
                    "termux_api.location.read",
                    "termux_api.camera.info",
                    "termux_api.notifications.read",
                    "termux_api.clipboard",
                    "termux_api.telephony.read",
                }
                & checked_ids
            ),
            f"verified={assistant_inspection.get('verified')} "
            f"checked={len(checked_ids)} private=0",
        )

        diagnostics = client.get("/api/v1/diagnostics", headers=headers).json()
        smoke.check(
            "diagnostics",
            diagnostics["state"] in {"HEALTHY", "DEGRADED"} and diagnostics["counts"]["error"] == 0,
            f"{diagnostics['state']} {diagnostics['counts']}",
        )

        tools = client.get("/api/v1/tools", headers=headers).json()
        smoke.check("tool registry", tools["count"] >= 20, f"{tools['count']} tools")

        brain = client.get("/api/v1/brain", headers=headers).json()
        smoke.check(
            "project brain",
            isinstance(brain.get("tools"), list) and "memory" in brain,
            f"tools={len(brain.get('tools', []))}",
        )

        graph_summary = brain.get("knowledge_graph") or {}
        smoke.check(
            "knowledge graph summary",
            graph_summary.get("node_count", 0) > 0
            and graph_summary.get("edge_count", 0) > 0,
            f"nodes={graph_summary.get('node_count', 0)} "
            f"edges={graph_summary.get('edge_count', 0)}",
        )

        graph = client.get("/api/v1/brain/graph?limit=500", headers=headers).json()
        smoke.check(
            "knowledge graph snapshot",
            0 < len(graph.get("nodes", [])) <= 50
            and 0 < len(graph.get("edges", [])) <= 50,
            f"visible_nodes={len(graph.get('nodes', []))} "
            f"visible_edges={len(graph.get('edges', []))}",
        )

        graph_search = client.get(
            "/api/v1/brain/search?q=create_app&limit=500", headers=headers
        ).json()
        graph_results = graph_search.get("results", [])
        smoke.check(
            "knowledge graph search",
            bool(graph_results)
            and len(graph_results) <= 50
            and all(item.get("summary") for item in graph_results),
            f"total={graph_search.get('total', 0)} results={len(graph_results)}",
        )

        selfcheck = client.get("/api/v1/selfcheck", headers=headers).json()
        smoke.check(
            "self-audit",
            selfcheck.get("state") in {"HEALTHY", "DEGRADED", "ERROR"}
            and isinstance(selfcheck.get("diagnoses"), list)
            and selfcheck.get("coverage", {}).get("capabilities", 0) > 0,
            f"{selfcheck.get('state')} score={selfcheck.get('health_score')} "
            f"findings={len(selfcheck.get('diagnoses', []))}",
        )

        terminal = client.get("/api/v1/terminal", headers=headers).json()
        smoke.check(
            "terminal audit",
            bool(terminal.get("audit", {}).get("shell", {}).get("name"))
            and len(terminal.get("profiles", [])) == 4,
            f"{terminal.get('audit', {}).get('shell', {}).get('name')} / "
            f"{len(terminal.get('profiles', []))} profiles",
        )

        def execute(action_id: str, params: dict) -> dict:
            return client.post(
                f"/api/v1/actions/{action_id}/execute",
                headers=headers,
                json={"params": params},
            ).json()

        read = execute("workspace.file.read", {"path": "Core/README.md", "max_bytes": 2048})
        content = str(read.get("result", {}).get("content", ""))
        smoke.check("workspace.file.read", "XGPT" in content, f"{len(content)} bytes")

        search = execute(
            "workspace.code.search",
            {"query": "autopilot", "include": "*.py", "max_results": 5},
        )
        matches = search.get("result", {}).get("results", [])
        smoke.check("workspace.code.search", bool(matches), f"{len(matches)} matches")

        git = execute("workspace.git.status", {})
        branch = str(git.get("result", {}).get("branch_status", ""))
        smoke.check("workspace.git.status", branch.startswith("##"), branch[:80])

        preview = execute("terminal.profile.preview", {"profile": "cyber"})
        snippet = str(preview.get("result", {}).get("snippet", ""))
        smoke.check("terminal.profile.preview", "XGPT" in snippet, f"{len(snippet)} chars")

        if args.with_write:
            params = {"path": SCRATCH_RELATIVE, "content": SCRATCH_BODY}
            first = execute("workspace.file.write", params)
            approval_id = first.get("approval_id")
            smoke.check(
                "write requires approval",
                first.get("status") == "approval_required" and bool(approval_id),
                f"status={first.get('status')}",
            )
            if approval_id:
                approved = client.post(
                    f"/api/v1/approvals/{approval_id}/approve",
                    headers=headers,
                    json={"action_id": "workspace.file.write", "params": params},
                )
                final = client.post(
                    "/api/v1/actions/workspace.file.write/execute",
                    headers=headers,
                    json={"params": params, "approval_id": approval_id},
                ).json()
                on_disk = scratch.read_text() if scratch.exists() else ""
                sha = str(final.get("result", {}).get("sha256", ""))
                smoke.check(
                    "approved write executes",
                    approved.status_code == 200
                    and final.get("status") == "executed"
                    and on_disk == SCRATCH_BODY
                    and sha == hashlib.sha256(SCRATCH_BODY.encode()).hexdigest(),
                    f"status={final.get('status')}",
                )
                replay = client.post(
                    "/api/v1/actions/workspace.file.write/execute",
                    headers=headers,
                    json={"params": params, "approval_id": approval_id},
                )
                smoke.check("approval is one-use", replay.status_code >= 400, f"status={replay.status_code}")

            if scratch.exists():
                scratch.unlink()

        audit = client.get("/api/v1/audit", headers=headers).json().get("items", [])
        smoke.check("audit trail", bool(audit), f"{len(audit)} rows")

    return smoke.summary()


if __name__ == "__main__":
    sys.exit(main())
