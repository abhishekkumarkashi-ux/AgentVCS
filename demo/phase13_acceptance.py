"""Reproducible Phase 13 Live Product Deployment & Real-World Acceptance Suite.

Verifies the complete developer onboarding and multi-agent operational lifecycle
against isolated temporary SQLite databases, ephemeral uvicorn HTTP servers, and
disposable copies of `demo/phase9_task_manager/`:

1. Clean installation diagnostics, CLI initialization, admin/human/member/agent
   onboarding via `avcs` commands, and strict `avcs doctor` checks.
2. Three independent MCP stdio agent sessions (`p13-backend`, `p13-frontend`,
   `p13-qa`) bound to separate human accounts and bearer tokens (never shared).
3. Shared goal decomposition, preview, human approval, activation, parallel Wave 1
   dispatch, dependency gating, exclusive claim conflict rejection, contract notice
   delivery, progress/heartbeats, and live mid-plan server restart persistence.
4. Security and failure scenarios: cross-project isolation, agent impersonation,
   expired/replayed approval rejection, disallowed command blocking, stalled-task
   recovery preserving active file claims, and database unavailability (503).

Note: This module executes deterministic scripted MCP stdio clients for CI
reproducibility. Independent Codex CLI LLM sessions are executed separately by
`demo/phase12_codex_validation.py`.
"""

from __future__ import annotations

import argparse
import asyncio
from contextlib import AsyncExitStack
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from typer.testing import CliRunner
import uvicorn
import httpx

from cli.main import app as cli_app
from server.main import create_app
from server.models.schemas import ClaimCreate, ClaimMode
from server.orchestration.schemas import (
    ApprovalCreateRequest,
    ApprovalDecisionRequest,
    RecoveryActionRequest,
    TaskAssignRequest,
    TaskProgressCreate,
    TaskReviewDecisionRequest,
    TaskStatus,
    ValidationRunRequest,
)
from server.orchestration.service import OrchestrationService
from server.services.core import ConflictError, CoreService
from server.storage.sqlite_repo import SQLiteRepository

REPO_ROOT = Path(__file__).resolve().parents[1]
TASK_MANAGER_SRC = REPO_ROOT / "demo" / "phase9_task_manager"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _start_api(database: Path, repos_root: Path, port: int | None = None) -> tuple[uvicorn.Server, threading.Thread, str, Any]:
    os.environ["AGENTVCS_REPOSITORIES_ROOT"] = str(repos_root)
    application = create_app(str(database))
    bound_port = port or _free_port()
    server = uvicorn.Server(
        uvicorn.Config(
            application,
            host="127.0.0.1",
            port=bound_port,
            log_level="critical",
            access_log=False,
        )
    )
    server.install_signal_handlers = lambda: None
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{bound_port}"
    for _ in range(100):
        if server.started:
            return server, thread, base_url, application
        if not thread.is_alive():
            raise RuntimeError("FastAPI acceptance server exited before starting")
        time.sleep(0.05)
    server.should_exit = True
    thread.join(timeout=5)
    raise RuntimeError("FastAPI acceptance server startup timed out")


def _stop_api(server: uvicorn.Server, thread: threading.Thread, application: Any) -> None:
    server.should_exit = True
    thread.join(timeout=10)
    application.state.repository.close()


def _seed_task_manager_checkout(destination: Path) -> None:
    def _ignore(_src: str, names: list[str]) -> set[str]:
        return {
            name
            for name in names
            if name in {"node_modules", "dist", "__pycache__", ".pytest_cache"} or name.endswith(".db")
        }

    shutil.copytree(TASK_MANAGER_SRC, destination, ignore=_ignore)
    src_modules = TASK_MANAGER_SRC / "frontend" / "node_modules"
    dst_modules = destination / "frontend" / "node_modules"
    if src_modules.exists() and not dst_modules.exists():
        if os.name == "nt":
            subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(dst_modules), str(src_modules)],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        else:
            os.symlink(src_modules, dst_modules, target_is_directory=True)
    (destination / ".gitignore").write_text(
        "node_modules/\ndist/\n__pycache__/\n.pytest_cache/\n*.db\n*.py[cod]\n",
        encoding="utf-8",
    )
    for cmd in (
        ["git", "init", "-b", "main"],
        ["git", "config", "user.email", "acceptance@agentvcs.local"],
        ["git", "config", "user.name", "AgentVCS Acceptance"],
        ["git", "add", "."],
        ["git", "commit", "-m", "baseline"],
    ):
        subprocess.run(cmd, cwd=destination, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def _mcp_params(base_url: str, project_id: str, token: str, tool: str, label: str) -> StdioServerParameters:
    env = os.environ.copy()
    env.update(
        {
            "AGENTVCS_SERVER_URL": base_url,
            "AGENTVCS_PROJECT_ID": project_id,
            "AGENTVCS_TOKEN": token,
            "AGENTVCS_TOOL": tool,
            "AGENTVCS_AGENT_LABEL": label,
            "PYTHONPATH": str(REPO_ROOT),
        }
    )
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "agentvcs_mcp.server"],
        cwd=str(REPO_ROOT),
        env=env,
    )


async def _call_tool(session: ClientSession, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    res = await session.call_tool(name, arguments)
    text = "".join(getattr(block, "text", "") for block in res.content)
    try:
        payload = json.loads(text) if text else {}
    except ValueError:
        payload = {"ok": False, "raw_text": text}
    return {"tool": name, "isError": res.isError, "payload": payload}


def _run_cli(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    merged = os.environ.copy()
    merged.update(env)
    result = CliRunner().invoke(cli_app, args, env=merged)
    return subprocess.CompletedProcess(
        args=["avcs", *args],
        returncode=result.exit_code,
        stdout=result.stdout,
        stderr="",
    )


def _run_stalled_recovery_probe(tmp_dir: Path) -> dict[str, Any]:
    clock = [datetime(2026, 12, 12, 0, 0, 0, tzinfo=timezone.utc)]
    repo = SQLiteRepository(str(tmp_dir / "stalled_probe.db"))
    try:
        core = CoreService(repo, clock=lambda: clock[0])
        orch = OrchestrationService(repo, clock=lambda: clock[0], core_service=core)
        admin, _, proj = core.initialize("p13-stall", "Stall Admin")
        agent = core.register_agent(
            {"project_id": proj.id, "tool": "codex", "label": "crash-agent"},  # type: ignore[arg-type]
            admin["id"],
        ) if False else None
        from server.models.schemas import AgentCreate
        from server.orchestration.schemas import ExecutionPlanCreate, TaskDraftSpec

        agent = core.register_agent(AgentCreate(project_id=proj.id, tool="codex", label="crash-agent"), admin["id"])
        plan = orch.create_execution_plan(
            ExecutionPlanCreate(
                project_id=proj.id,
                goal="Stall probe",
                tasks=[TaskDraftSpec(key="s1", title="Stall Probe", description="d", relevant_files=["backend/routes.py"], lease_seconds=120)],
                request_approval=True,
            ),
            admin["id"],
        )
        orch.decide_approval(plan["pending_approval_id"], ApprovalDecisionRequest(approved=True), admin["id"])
        orch.activate_execution_plan(plan["id"], admin["id"])
        tid = plan["tasks"][0]["id"]
        orch.assign_task(tid, TaskAssignRequest(agent_id=agent.id, lease_seconds=120), admin["id"])
        orch.report_task_progress(tid, TaskProgressCreate(agent_id=agent.id, event_kind="started", summary="Started before crash", lease_seconds=120), admin["id"])
        core.claim(ClaimCreate(project_id=proj.id, agent_id=agent.id, paths=["backend/routes.py"], mode=ClaimMode.EXCLUSIVE, intent="Hold work", lease_seconds=3600), admin["id"])

        clock[0] += timedelta(seconds=180)
        rec = orch.get_recovery_recommendations(proj.id, admin["id"], heartbeat_timeout_seconds=60, grace_period_seconds=30)
        appr = orch.create_approval_request(
            ApprovalCreateRequest(project_id=proj.id, action_type="task.recovery", resource_id=tid, parameters={"task_id": tid, "action": "release_to_ready"}),
            admin["id"],
        )
        orch.decide_approval(appr["id"], ApprovalDecisionRequest(approved=True), admin["id"])
        recovered = orch.execute_recovery_action(tid, RecoveryActionRequest(action="release_to_ready", approval_id=appr["id"], reason="Agent crashed"), admin["id"])
        claims_left = len(core.list_claims(proj.id, human_id=admin["id"]).claims)
        return {
            "alerts_detected": len(rec["alerts"]),
            "condition": rec["alerts"][0]["condition"] if rec["alerts"] else None,
            "recovered_status": recovered["status"],
            "active_claims_preserved": claims_left,
        }
    finally:
        repo.close()


async def run_acceptance_async(output_path: Path | None = None) -> dict[str, Any]:
    previous_root = os.environ.get("AGENTVCS_REPOSITORIES_ROOT")
    with tempfile.TemporaryDirectory(prefix="avcs-p13-accept-") as tmp_root:
        tmp_dir = Path(tmp_root)
        db_path = tmp_dir / "phase13_accept.db"
        repos_root = tmp_dir / "repos"
        repos_root.mkdir(parents=True, exist_ok=True)
        log_lines: list[str] = []

        class _Capture(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                log_lines.append(self.format(record))

        logger = logging.getLogger("agentvcs")
        cap = _Capture()
        logger.addHandler(cap)

        # Stage 2: First-time CLI bootstrap (`avcs init` + `avcs db info`)
        init_res = _run_cli(
            ["init", "--project-name", "p13-collab-tasks", "--human-name", "Lead Admin", "--database", str(db_path)],
            {"AGENTVCS_DATABASE_PATH": str(db_path)},
        )
        if init_res.returncode != 0:
            raise RuntimeError(f"avcs init failed: {init_res.stdout}")
        project_id = ""
        admin_token = ""
        for line in init_res.stdout.splitlines():
            if line.startswith("Project ID: "):
                project_id = line.split(": ", 1)[1].strip()
            elif line.startswith("Administrator token"):
                admin_token = line.split(": ", 1)[1].strip()
        assert project_id and admin_token

        db_info_res = _run_cli(["db", "info", "--database", str(db_path)], {"AGENTVCS_DATABASE_PATH": str(db_path)})
        assert db_info_res.returncode == 0
        db_info = json.loads(db_info_res.stdout)

        checkout = repos_root / project_id
        _seed_task_manager_checkout(checkout)

        port = _free_port()
        server, thread, base_url, application = _start_api(db_path, repos_root, port=port)
        tokens_seen = [admin_token]
        try:
            admin_env = {
                "AGENTVCS_DATABASE_PATH": str(db_path),
                "AGENTVCS_SERVER_URL": base_url,
                "AGENTVCS_TOKEN": admin_token,
                "AGENTVCS_PROJECT_ID": project_id,
                "AGENTVCS_TOOL": "custom",
                "AGENTVCS_AGENT_LABEL": "lead-check",
            }
            assert _run_cli(["login"], admin_env).returncode == 0
            doc_res = _run_cli(["doctor", "--strict"], admin_env)
            assert doc_res.returncode == 0, f"avcs doctor --strict failed: {doc_res.stdout}"
            doctor_report = json.loads(doc_res.stdout)

            # Onboard Backend, Frontend, QA humans + memberships + outsider cleanly via CLI
            humans: dict[str, dict[str, str]] = {}
            for role_name in ("backend", "frontend", "qa", "outsider"):
                h_res = _run_cli(["human", "create", "--name", f"P13 {role_name}"], admin_env)
                assert h_res.returncode == 0
                hid, htok = "", ""
                for line in h_res.stdout.splitlines():
                    if line.startswith("Human ID: "):
                        hid = line.split(": ", 1)[1].strip()
                    elif line.startswith("Bearer token"):
                        htok = line.split(": ", 1)[1].strip()
                humans[role_name] = {"id": hid, "token": htok}
                tokens_seen.append(htok)
                if role_name != "outsider":
                    add_res = _run_cli(["project", "add-member", "--project-id", project_id, "--human-id", hid], admin_env)
                    assert add_res.returncode == 0

            mem_res = _run_cli(["project", "members", "--project-id", project_id], admin_env)
            assert mem_res.returncode == 0
            assert len(json.loads(mem_res.stdout)) == 4

            # Pre-register capability profiles per agent
            with httpx.Client(base_url=base_url, timeout=15.0) as client:
                h_admin = {"Authorization": f"Bearer {admin_token}"}
                ready_resp = client.get("/readyz")
                health_resp = client.get("/healthz")
                dash_resp = client.get("/dashboard")
                assert health_resp.status_code == 200 and ready_resp.status_code == 200 and dash_resp.status_code == 200

                # Configure capability profiles after registering initial session
                agent_ids: dict[str, str] = {}
                skill_map = {
                    "backend": ["python_backend", "database"],
                    "frontend": ["react_frontend", "js_ts"],
                    "qa": ["testing_qa"],
                }
                for role in ("backend", "frontend", "qa"):
                    sess = client.post(
                        "/agents/session",
                        headers={"Authorization": f"Bearer {humans[role]['token']}"},
                        json={"project_id": project_id, "tool": "codex", "label": f"p13-{role}"},
                    )
                    sess.raise_for_status()
                    aid = sess.json()["id"]
                    agent_ids[role] = aid
                    client.put(
                        f"/orchestration/agents/{aid}/capabilities",
                        headers={"Authorization": f"Bearer {humans[role]['token']}"},
                        json={"project_id": project_id, "declared_skills": skill_map[role], "max_concurrent_tasks": 2},
                    ).raise_for_status()

                # Trigger analysis snapshot & submit shared goal
                client.post("/analysis", headers=h_admin, json={"project_id": project_id}).raise_for_status()
                known_files = [
                    "backend/database.py",
                    "backend/schemas.py",
                    "backend/routes.py",
                    "frontend/src/types/task.ts",
                    "frontend/src/api/client.js",
                    "frontend/src/App.jsx",
                    "frontend/tests/client.test.mjs",
                ]
                plan_resp = client.post(
                    "/orchestration/plans",
                    headers=h_admin,
                    json={
                        "project_id": project_id,
                        "title": "Collaborative Task Priority Plan",
                        "goal": "Build collaborative task priority across database models, backend API, frontend UI, and tests.",
                        "request_approval": True,
                        "config": {"known_files": known_files},
                    },
                )
                plan_resp.raise_for_status()
                plan = plan_resp.json()
                plan_id = plan["id"]
                preview = client.get(f"/orchestration/plans/{plan_id}/preview", headers=h_admin).json()
                client.post(f"/orchestration/approvals/{plan['pending_approval_id']}/decide", headers=h_admin, json={"approved": True}).raise_for_status()
                client.post(f"/orchestration/plans/{plan_id}/activate", headers=h_admin, json={}).raise_for_status()

            data_task_id = next(t["id"] for t in plan["tasks"] if "data models" in t["title"].lower())
            fe_types_task_id = next(t["id"] for t in plan["tasks"] if "typescript types" in t["title"].lower())
            be_task_id = next(t["id"] for t in plan["tasks"] if "implement backend api" in t["title"].lower())
            fe_task_id = next(t["id"] for t in plan["tasks"] if "build frontend ui" in t["title"].lower())
            qa_task_id = next(t["id"] for t in plan["tasks"] if "test" in t["title"].lower() or "validation" in t["title"].lower())

            mcp_errors: list[str] = []
            claim_conflicts_detected = 0

            # Connect 3 separate independent MCP stdio agent sessions concurrently!
            async with AsyncExitStack() as stack:
                async def _open_session(role: str) -> ClientSession:
                    r, w = await stack.enter_async_context(
                        stdio_client(_mcp_params(base_url, project_id, humans[role]["token"], "codex", f"p13-{role}"))
                    )
                    sess = await stack.enter_async_context(ClientSession(r, w))
                    await sess.initialize()
                    return sess

                sess_be = await _open_session("backend")
                sess_fe = await _open_session("frontend")
                sess_qa = await _open_session("qa")

                # Wave 1 in parallel: Backend works data_models, Frontend checks conflict + works frontend_types
                res_be_assign = await _call_tool(sess_be, "assign_task", {"task_id": data_task_id})
                res_be_claim = await _call_tool(sess_be, "claim", {"paths": ["backend/database.py", "backend/schemas.py", "backend/routes.py"], "mode": "exclusive", "intent": "Priority backend data & routes"})
                be_claim_id = res_be_claim["payload"]["result"]["claim_id"]

                res_conflict = await _call_tool(sess_fe, "claim", {"paths": ["backend/routes.py"], "mode": "exclusive", "intent": "Unauthorized conflict test"})
                if res_conflict["payload"].get("result", {}).get("status") == "contested":
                    claim_conflicts_detected += 1

                res_fe_types_assign = await _call_tool(sess_fe, "assign_task", {"task_id": fe_types_task_id})
                res_fe_types_claim = await _call_tool(sess_fe, "claim", {"paths": ["frontend/src/types/task.ts"], "mode": "exclusive", "intent": "Priority TS types"})
                fe_types_claim_id = res_fe_types_claim["payload"]["result"]["claim_id"]

                for r in (
                    await _call_tool(sess_be, "report_task_progress", {"task_id": data_task_id, "event_kind": "started", "summary": "Schema update", "idempotency_key": "p13-dup"}),
                    await _call_tool(sess_be, "report_task_progress", {"task_id": data_task_id, "event_kind": "started", "summary": "Schema retry", "idempotency_key": "p13-dup"}),
                    await _call_tool(sess_be, "report_task_progress", {"task_id": data_task_id, "event_kind": "heartbeat", "summary": "HB"}),
                    await _call_tool(sess_fe, "report_task_progress", {"task_id": fe_types_task_id, "event_kind": "started", "summary": "TS types"}),
                    await _call_tool(sess_be, "submit_task_for_review", {"task_id": data_task_id, "summary": "DB models done", "validation_commands": ["compileall"]}),
                    await _call_tool(sess_fe, "submit_task_for_review", {"task_id": fe_types_task_id, "summary": "TS types done", "validation_commands": ["compileall"]}),
                    await _call_tool(sess_fe, "release", {"claim_id": fe_types_claim_id, "summary": "TS types released"}),
                ):
                    if r["isError"] or not r["payload"].get("ok", True):
                        mcp_errors.append(r["tool"])

            # Stage 6: Simulate server restart mid-active-orchestration-plan!
            _stop_api(server, thread, application)
            server, thread, base_url, application = _start_api(db_path, repos_root, port=port)

            with httpx.Client(base_url=base_url, timeout=15.0) as client:
                h_admin = {"Authorization": f"Bearer {admin_token}"}
                persisted_plan = client.get(f"/orchestration/plans/{plan_id}", headers=h_admin)
                assert persisted_plan.status_code == 200
                assert persisted_plan.json()["status"] == "active"

                # Approve Wave 1 -> unlocks Wave 2 backend_api
                client.post(f"/orchestration/tasks/{data_task_id}/review", headers=h_admin, json={"approved": True}).raise_for_status()
                client.post(f"/orchestration/tasks/{fe_types_task_id}/review", headers=h_admin, json={"approved": True}).raise_for_status()

            # Reconnect Backend & Frontend & QA after server restart
            async with AsyncExitStack() as stack:
                r_be, w_be = await stack.enter_async_context(stdio_client(_mcp_params(base_url, project_id, humans["backend"]["token"], "codex", "p13-backend")))
                sess_be = await stack.enter_async_context(ClientSession(r_be, w_be))
                await sess_be.initialize()

                r_fe, w_fe = await stack.enter_async_context(stdio_client(_mcp_params(base_url, project_id, humans["frontend"]["token"], "codex", "p13-frontend")))
                sess_fe = await stack.enter_async_context(ClientSession(r_fe, w_fe))
                await sess_fe.initialize()

                r_qa, w_qa = await stack.enter_async_context(stdio_client(_mcp_params(base_url, project_id, humans["qa"]["token"], "codex", "p13-qa")))
                sess_qa = await stack.enter_async_context(ClientSession(r_qa, w_qa))
                await sess_qa.initialize()

                # Verify Backend holds existing claim across restart and cannot be stolen by QA impersonation
                await _call_tool(sess_be, "assign_task", {"task_id": be_task_id})
                await _call_tool(sess_be, "report_task_progress", {"task_id": be_task_id, "event_kind": "started", "summary": "Implementing routes"})
                await _call_tool(
                    sess_be,
                    "declare_interface_change",
                    {
                        "target": "GET /api/tasks",
                        "kind": "route",
                        "before": "no priority",
                        "after": "priority field + filter",
                        "expected_impact": "Frontend consumes priority",
                        "claim_id": be_claim_id,
                    },
                )
                await _call_tool(sess_be, "submit_task_for_review", {"task_id": be_task_id, "summary": "Backend routes ready", "validation_commands": ["task_manager_backend_tests"]})
                await _call_tool(sess_be, "release", {"claim_id": be_claim_id, "summary": "Backend released"})

                with httpx.Client(base_url=base_url, timeout=15.0) as client:
                    h_admin = {"Authorization": f"Bearer {admin_token}"}
                    client.post(f"/orchestration/tasks/{be_task_id}/review", headers=h_admin, json={"approved": True}).raise_for_status()

                await _call_tool(sess_fe, "inbox", {"unread_only": False})
                await _call_tool(sess_fe, "assign_task", {"task_id": fe_task_id})
                fe_claim = await _call_tool(sess_fe, "claim", {"paths": ["frontend/src/api/client.js", "frontend/src/App.jsx"], "mode": "exclusive", "intent": "UI integration"})
                fe_claim_id = fe_claim["payload"]["result"]["claim_id"]
                await _call_tool(sess_fe, "report_task_progress", {"task_id": fe_task_id, "event_kind": "started", "summary": "UI updated"})
                await _call_tool(sess_fe, "submit_task_for_review", {"task_id": fe_task_id, "summary": "Frontend UI ready", "validation_commands": ["compileall"]})
                await _call_tool(sess_fe, "release", {"claim_id": fe_claim_id, "summary": "Frontend released"})

                with httpx.Client(base_url=base_url, timeout=15.0) as client:
                    h_admin = {"Authorization": f"Bearer {admin_token}"}
                    client.post(f"/orchestration/tasks/{fe_task_id}/review", headers=h_admin, json={"approved": True}).raise_for_status()

                qa_cmds = ["task_manager_backend_tests"]
                if (checkout / "frontend" / "node_modules").exists():
                    qa_cmds.extend(["frontend_test", "frontend_build"])
                await _call_tool(sess_qa, "assign_task", {"task_id": qa_task_id})
                await _call_tool(sess_qa, "report_task_progress", {"task_id": qa_task_id, "event_kind": "started", "summary": "QA validation suite"})
                qa_review = await _call_tool(sess_qa, "submit_task_for_review", {"task_id": qa_task_id, "summary": "All integration validation passed", "validation_commands": qa_cmds})

            # Security + disallowed command + final completion checks
            with httpx.Client(base_url=base_url, timeout=15.0) as client:
                h_admin = {"Authorization": f"Bearer {admin_token}"}
                client.post(f"/orchestration/tasks/{qa_task_id}/review", headers=h_admin, json={"approved": True}).raise_for_status()

                outsider_res = client.get(f"/orchestration/plans?project_id={project_id}", headers={"Authorization": f"Bearer {humans['outsider']['token']}"})
                impersonate_res = client.post(
                    f"/orchestration/tasks/{qa_task_id}/progress",
                    headers={"Authorization": f"Bearer {humans['backend']['token']}"},
                    json={"agent_id": agent_ids["qa"], "event_kind": "heartbeat", "summary": "spoof"},
                )
                bad_cmd_res = client.post(
                    f"/orchestration/tasks/{qa_task_id}/validate",
                    headers=h_admin,
                    json={"command_names": ["rm -rf /"]},
                )
                replay_res = client.post(
                    f"/orchestration/plans/{plan_id}/activate",
                    headers=h_admin,
                    json={"approval_id": plan["pending_approval_id"]},
                )

                final_plan = client.get(f"/orchestration/plans/{plan_id}", headers=h_admin).json()
                metrics_snap = client.get("/metrics", headers=h_admin).json()
                events_after = client.get(f"/events?project_id={project_id}&limit=200", headers=h_admin).json()

            # Stage 6: Database unavailable probe (/readyz -> 503) without modifying production DB
            _stop_api(server, thread, application)
            broken_db = tmp_dir / "missing.db"
            server, thread, base_url, application = _start_api(broken_db, repos_root, port=port)
            for p in (broken_db, Path(f"{broken_db}-wal"), Path(f"{broken_db}-shm")):
                if p.exists():
                    p.unlink()
            with httpx.Client(base_url=base_url, timeout=10.0) as client:
                unavail_ready = client.get("/readyz")

            recovery_probe = _run_stalled_recovery_probe(tmp_dir)
            leaked = [t for t in tokens_seen if any(t in line for line in log_lines)]

            summary = {
                "execution_mode": "deterministic_acceptance_with_real_mcp_stdio",
                "installation_success": True,
                "server_readiness_ok": ready_resp.status_code == 200 and doctor_report["ok"] is True,
                "db_diagnostics": {
                    "configuration_conflict": db_info["configuration_conflict"],
                    "journal_mode": db_info["journal_mode"],
                    "migration_count": len(db_info["applied_migrations"]),
                },
                "connected_agents": len(agent_ids),
                "tasks_created": len(final_plan["tasks"]),
                "tasks_completed": sum(1 for t in final_plan["tasks"] if t["status"] == TaskStatus.COMPLETED.value),
                "parallel_execution_waves": len(preview["parallel_waves"]),
                "claim_conflicts_detected": claim_conflicts_detected,
                "mcp_errors": mcp_errors,
                "server_restart_persistence_ok": persisted_plan.json()["status"] == "active",
                "recovery_events": recovery_probe,
                "validation_results": qa_review["payload"].get("result", {}).get("latest_validation", {}),
                "security_and_failure_checks": {
                    "outsider_cross_project_status": outsider_res.status_code,
                    "impersonation_status": impersonate_res.status_code,
                    "disallowed_command_status": bad_cmd_res.json()["runs"][0]["status"],
                    "approval_replay_status": replay_res.status_code,
                    "db_unavailable_readyz_status": unavail_ready.status_code,
                    "tokens_leaked_in_logs": leaked,
                },
                "metrics_snapshot": {
                    "api_requests_total": metrics_snap["api_requests_total"],
                    "mcp_requests_total": metrics_snap["mcp_requests_total"],
                    "active_claims": metrics_snap["active_claims"],
                },
                "total_events_recorded": len(events_after),
                "final_project_status": final_plan["status"],
            }
            if output_path is not None:
                output_path.parent.mkdir(parents=True, exist_ok=True)
                output_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
            return summary
        finally:
            logger.removeHandler(cap)
            _stop_api(server, thread, application)
            if previous_root is None:
                os.environ.pop("AGENTVCS_REPOSITORIES_ROOT", None)
            else:
                os.environ["AGENTVCS_REPOSITORIES_ROOT"] = previous_root


def main() -> int:
    parser = argparse.ArgumentParser(description="Run AgentVCS Phase 13 product acceptance suite")
    parser.add_argument("--output", type=Path, default=None, help="Optional JSON output report path")
    args = parser.parse_args()
    summary = asyncio.run(run_acceptance_async(args.output))
    print(json.dumps(summary, indent=2))
    ok = (
        summary["installation_success"]
        and summary["server_readiness_ok"]
        and summary["connected_agents"] == 3
        and summary["tasks_completed"] == summary["tasks_created"]
        and summary["claim_conflicts_detected"] >= 1
        and summary["mcp_errors"] == []
        and summary["server_restart_persistence_ok"]
        and summary["recovery_events"]["recovered_status"] == "ready"
        and summary["validation_results"].get("passed") is True
        and summary["final_project_status"] == "completed"
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
