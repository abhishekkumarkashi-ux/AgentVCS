"""Reproducible Phase 11 end-to-end multi-agent orchestration demonstration.

Demonstrates goal decomposition, bound human approval, explainable agent recommendations,
two live concurrent MCP stdio client sessions (Agent A backend, Agent B frontend) connected
to a shared FastAPI/SQLite AgentVCS coordination server, Agent C QA review, cross-language
contract-change notices, dependency-gated scheduling, isolated stalled-task recovery,
sandboxed allowlisted validation, and final merge approval on a temporary copy of the
Task Manager project.

Note: Agents are driven deterministically by this script (scripted agents over real MCP
stdio sessions), NOT autonomous external LLM inference.
"""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
from datetime import datetime, timedelta, timezone
import json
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
import uvicorn

from server.main import create_app
from server.models.schemas import AgentCreate, ClaimCreate, ClaimMode
from server.orchestration.schemas import (
    AgentCapabilityUpsert,
    ApprovalCreateRequest,
    ApprovalDecisionRequest,
    AssignmentMode,
    ExecutionPlanCreate,
    RecoveryActionRequest,
    TaskAssignRequest,
    TaskProgressCreate,
    TaskReviewDecisionRequest,
    TaskReviewSubmitRequest,
)
from server.orchestration.service import OrchestrationService
from server.services.core import CoreService
from server.storage.sqlite_repo import SQLiteRepository

REPO_ROOT = Path(__file__).resolve().parents[1]
TASK_MANAGER_SRC = REPO_ROOT / "demo" / "phase9_task_manager"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _start_api(database: str) -> tuple[uvicorn.Server, threading.Thread, str, Any]:
    application = create_app(database)
    server = uvicorn.Server(
        uvicorn.Config(
            application,
            host="127.0.0.1",
            port=_free_port(),
            log_level="critical",
            access_log=False,
        )
    )
    server.install_signal_handlers = lambda: None
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.config.port}"
    for _ in range(100):
        if server.started:
            return server, thread, base_url, application
        if not thread.is_alive():
            raise RuntimeError("FastAPI demo server exited before starting")
        time.sleep(0.05)
    server.should_exit = True
    thread.join(timeout=5)
    raise RuntimeError("FastAPI demo server did not start")


def _seed_temp_checkout(destination: Path) -> None:
    def _ignore(_src: str, names: list[str]) -> set[str]:
        return {
            name
            for name in names
            if name in {"node_modules", "dist", "__pycache__", ".pytest_cache"} or name.endswith(".db")
        }

    shutil.copytree(TASK_MANAGER_SRC, destination, ignore=_ignore)
    for cmd in (
        ["git", "init", "-b", "main"],
        ["git", "config", "user.email", "demo@agentvcs.local"],
        ["git", "config", "user.name", "AgentVCS Demo"],
        ["git", "add", "."],
        ["git", "commit", "-m", "baseline"],
        ["git", "checkout", "-b", "feature/priority-orchestration"],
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


def _run_stalled_recovery_check(tmp_dir: Path) -> dict[str, Any]:
    """Run deterministic lease-expiry stalled recovery in an isolated clock-controlled instance."""
    clock = [datetime(2026, 12, 11, 12, 0, 0, tzinfo=timezone.utc)]
    repo = SQLiteRepository(str(tmp_dir / "stalled_recovery.db"))
    try:
        core = CoreService(repo, clock=lambda: clock[0])
        orch = OrchestrationService(repo, clock=lambda: clock[0], core_service=core)
        admin, _, proj = core.initialize("recovery-demo", "Recovery Admin")
        agent_c = core.register_agent(AgentCreate(project_id=proj.id, tool="codex", label="qa-recovery"), admin["id"])
        plan = orch.create_execution_plan(
            ExecutionPlanCreate(
                project_id=proj.id,
                goal="Verify task manager regression suite",
                request_approval=True,
            ),
            admin["id"],
        )
        orch.decide_approval(plan["pending_approval_id"], ApprovalDecisionRequest(approved=True), admin["id"])
        orch.activate_execution_plan(plan["id"], admin["id"])
        task_id = plan["tasks"][0]["id"]
        orch.assign_task(task_id, TaskAssignRequest(agent_id=agent_c.id, lease_seconds=120), admin["id"])
        orch.report_task_progress(
            task_id,
            TaskProgressCreate(agent_id=agent_c.id, event_kind="started", summary="QA started", lease_seconds=120),
            admin["id"],
        )
        core.claim(
            ClaimCreate(
                project_id=proj.id,
                agent_id=agent_c.id,
                paths=["backend/tests/test_task_manager_api.py"],
                mode=ClaimMode.EXCLUSIVE,
                intent="Preserve QA work during stalled recovery",
                lease_seconds=3600,
            ),
            admin["id"],
        )
        clock[0] += timedelta(seconds=200)
        rec = orch.get_recovery_recommendations(
            proj.id,
            admin["id"],
            heartbeat_timeout_seconds=60,
            grace_period_seconds=30,
        )
        appr = orch.create_approval_request(
            ApprovalCreateRequest(
                project_id=proj.id,
                action_type="task.recovery",
                resource_id=task_id,
                parameters={"task_id": task_id, "action": "release_to_ready"},
            ),
            admin["id"],
        )
        orch.decide_approval(appr["id"], ApprovalDecisionRequest(approved=True, note="Safe recovery"), admin["id"])
        recovered = orch.execute_recovery_action(
            task_id,
            RecoveryActionRequest(action="release_to_ready", approval_id=appr["id"], reason="Heartbeat lease expired"),
            admin["id"],
        )
        preserved_claims = len(core.list_claims(proj.id, human_id=admin["id"]).claims)
        return {
            "alerts_detected": len(rec["alerts"]),
            "condition": rec["alerts"][0]["condition"] if rec["alerts"] else None,
            "recovered_status": recovered["status"],
            "preserved_active_claims": preserved_claims,
        }
    finally:
        repo.close()


async def run_demo_async(output_path: Path | None = None) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="agentvcs-phase11-demo-") as tmp_root:
        tmp_dir = Path(tmp_root)
        db_path = str(tmp_dir / "orchestration_demo.db")
        checkout = tmp_dir / "task_manager_checkout"
        _seed_temp_checkout(checkout)

        server, thread, base_url, application = _start_api(db_path)
        try:
            core: CoreService = application.state.service
            orch: OrchestrationService = application.state.orchestration_service

            admin, _, proj = core.initialize("phase11-task-manager", "Project Lead")
            be_human, be_token = core.create_human("Backend Agent Owner", created_by=admin["id"])
            fe_human, fe_token = core.create_human("Frontend Agent Owner", created_by=admin["id"])
            qa_human, _qa_token = core.create_human("QA Agent Owner", created_by=admin["id"])
            for hid in (be_human["id"], fe_human["id"], qa_human["id"]):
                core.add_project_member(proj.id, hid, admin["id"])

            agent_qa = core.register_agent(AgentCreate(project_id=proj.id, tool="codex", label="agent-c-qa"), qa_human["id"])

            # Index temporary checkout for cross-language Phase 10+11 risk intelligence
            orch.analysis_service.analyze_project(proj.id, admin["id"], checkout)

            async with AsyncExitStack() as stack:
                read_be, write_be = await stack.enter_async_context(
                    stdio_client(_mcp_params(base_url, proj.id, be_token, "codex", "agent-a-backend"))
                )
                session_be = await stack.enter_async_context(ClientSession(read_be, write_be))
                await session_be.initialize()

                read_fe, write_fe = await stack.enter_async_context(
                    stdio_client(_mcp_params(base_url, proj.id, fe_token, "codex", "agent-b-frontend"))
                )
                session_fe = await stack.enter_async_context(ClientSession(read_fe, write_fe))
                await session_fe.initialize()

                tools_be = await session_be.list_tools()
                tools_fe = await session_fe.list_tools()

                with core.repository.read() as conn:
                    agent_be_id = conn.execute(
                        "SELECT id FROM agents WHERE project_id = ? AND human_id = ? ORDER BY rowid DESC LIMIT 1",
                        (proj.id, be_human["id"]),
                    ).fetchone()["id"]
                    agent_fe_id = conn.execute(
                        "SELECT id FROM agents WHERE project_id = ? AND human_id = ? ORDER BY rowid DESC LIMIT 1",
                        (proj.id, fe_human["id"]),
                    ).fetchone()["id"]

                orch.upsert_agent_capabilities(
                    agent_be_id,
                    AgentCapabilityUpsert(
                        project_id=proj.id,
                        declared_skills=["python_backend", "database", "api_contracts"],
                        max_concurrent_tasks=2,
                    ),
                    be_human["id"],
                )
                orch.upsert_agent_capabilities(
                    agent_fe_id,
                    AgentCapabilityUpsert(
                        project_id=proj.id,
                        declared_skills=["react_frontend", "js_ts", "api_integration"],
                        max_concurrent_tasks=2,
                    ),
                    fe_human["id"],
                )
                orch.upsert_agent_capabilities(
                    agent_qa.id,
                    AgentCapabilityUpsert(
                        project_id=proj.id,
                        declared_skills=["testing_qa", "integration_validation"],
                        max_concurrent_tasks=2,
                    ),
                    qa_human["id"],
                )

                known_files = [
                    "backend/schemas.py",
                    "backend/routes.py",
                    "frontend/src/types/task.ts",
                    "frontend/src/api/client.js",
                    "frontend/src/components/TaskPriorityBadge.tsx",
                    "frontend/tests/client.test.mjs",
                ]
                plan = orch.create_execution_plan(
                    ExecutionPlanCreate(
                        project_id=proj.id,
                        title="Priority Task Management Feature",
                        goal="Add a priority-based task management feature with backend API, frontend interface and tests.",
                        request_approval=True,
                        config={"known_files": known_files},
                    ),
                    admin["id"],
                )
                preview = orch.preview_execution_plan(plan["id"], admin["id"])
                orch.decide_approval(
                    plan["pending_approval_id"],
                    ApprovalDecisionRequest(approved=True, note="Human approved priority feature DAG"),
                    admin["id"],
                )
                orch.activate_execution_plan(plan["id"], admin["id"])

                data_task = next(t for t in plan["tasks"] if "data models" in t["title"].lower())
                fe_types_task = next((t for t in plan["tasks"] if "typescript types" in t["title"].lower()), None)
                be_task = next(t for t in plan["tasks"] if "implement backend api" in t["title"].lower())
                fe_task = next(t for t in plan["tasks"] if "build frontend ui" in t["title"].lower())
                qa_task = next(t for t in plan["tasks"] if "test" in t["title"].lower() or "validation" in t["title"].lower())
                extra_tasks = [
                    t
                    for t in plan["tasks"]
                    if t["id"] not in {data_task["id"], be_task["id"], fe_task["id"], qa_task["id"]}
                    and (fe_types_task is None or t["id"] != fe_types_task["id"])
                ]

                rec_data = orch.recommend_task_assignment(data_task["id"], admin["id"])
                orch.assign_task(
                    data_task["id"],
                    TaskAssignRequest(agent_id=rec_data["recommended_agent"]["agent_id"], mode=AssignmentMode.RECOMMENDED),
                    admin["id"],
                )
                if fe_types_task is not None:
                    orch.assign_task(
                        fe_types_task["id"],
                        TaskAssignRequest(agent_id=agent_fe_id, mode=AssignmentMode.RECOMMENDED),
                        admin["id"],
                    )

                mcp_calls_be: list[dict[str, Any]] = []
                mcp_calls_fe: list[dict[str, Any]] = []

                # Wave 1: Agent A works data_models via MCP; Agent B works frontend_types if present
                mcp_calls_be.append(await _call_tool(session_be, "get_execution_plan", {"plan_id": plan["id"]}))
                claim_data = await _call_tool(
                    session_be,
                    "claim",
                    {"paths": ["backend/schemas.py"], "mode": "exclusive", "intent": "Define priority schema"},
                )
                mcp_calls_be.append(claim_data)
                claim_data_id = claim_data["payload"]["result"]["claim_id"]
                mcp_calls_be.append(
                    await _call_tool(
                        session_be,
                        "report_task_progress",
                        {
                            "task_id": data_task["id"],
                            "event_kind": "started",
                            "summary": "Adding PriorityDetail schema",
                            "idempotency_key": "be-data-1",
                        },
                    )
                )
                mcp_calls_be.append(
                    await _call_tool(
                        session_be,
                        "submit_task_for_review",
                        {"task_id": data_task["id"], "summary": "Priority schema ready", "validation_commands": []},
                    )
                )
                mcp_calls_be.append(
                    await _call_tool(
                        session_be,
                        "release",
                        {"claim_id": claim_data_id, "summary": "Schema defined"},
                    )
                )

                orch.decide_task_review(data_task["id"], TaskReviewDecisionRequest(approved=True, note="Schema clean"), admin["id"])
                if fe_types_task is not None:
                    orch.report_task_progress(
                        fe_types_task["id"],
                        TaskProgressCreate(agent_id=agent_fe_id, event_kind="started", summary="Defined TS types"),
                        fe_human["id"],
                    )
                    orch.submit_task_for_review(
                        fe_types_task["id"],
                        TaskReviewSubmitRequest(agent_id=agent_fe_id, summary="TS shapes ready", run_git_verification=False),
                        fe_human["id"],
                    )
                    orch.decide_task_review(fe_types_task["id"], TaskReviewDecisionRequest(approved=True, note="Types clean"), admin["id"])

                # Wave 2: Assign backend_api; verify frontend_ui remains dependency-blocked
                rec_be = orch.recommend_task_assignment(be_task["id"], admin["id"])
                orch.assign_task(
                    be_task["id"],
                    TaskAssignRequest(agent_id=rec_be["recommended_agent"]["agent_id"], mode=AssignmentMode.RECOMMENDED),
                    admin["id"],
                )
                ready_mid = [t["id"] for t in orch.get_ready_tasks(proj.id, admin["id"], plan_id=plan["id"])["ready_tasks"]]

                claim_be = await _call_tool(
                    session_be,
                    "claim",
                    {"paths": ["backend/routes.py"], "mode": "exclusive", "intent": "Implement priority task routes"},
                )
                mcp_calls_be.append(claim_be)
                claim_be_id = claim_be["payload"]["result"]["claim_id"]
                mcp_calls_be.append(
                    await _call_tool(
                        session_be,
                        "report_task_progress",
                        {
                            "task_id": be_task["id"],
                            "event_kind": "progress_update",
                            "summary": "Updated GET /api/tasks payload",
                            "files_modified": ["backend/routes.py"],
                        },
                    )
                )
                mcp_calls_be.append(
                    await _call_tool(
                        session_be,
                        "declare_interface_change",
                        {
                            "target": "backend/routes.py",
                            "kind": "schema",
                            "before": "priority: str",
                            "after": "priority: {level: str, weight: int}",
                            "expected_impact": "Frontend task client and PriorityBadge must parse priority object",
                            "claim_id": claim_be_id,
                        },
                    )
                )
                mcp_calls_be.append(
                    await _call_tool(
                        session_be,
                        "submit_task_for_review",
                        {"task_id": be_task["id"], "summary": "Backend routes complete", "validation_commands": []},
                    )
                )
                mcp_calls_be.append(
                    await _call_tool(
                        session_be,
                        "release",
                        {"claim_id": claim_be_id, "summary": "Routes ready"},
                    )
                )

                # Wave 3: Admin approves backend -> frontend_ui unlocks; Agent B reads inbox & risks and completes frontend_ui
                orch.decide_task_review(be_task["id"], TaskReviewDecisionRequest(approved=True, note="API ready"), admin["id"])
                rec_fe = orch.recommend_task_assignment(fe_task["id"], admin["id"])
                orch.assign_task(
                    fe_task["id"],
                    TaskAssignRequest(agent_id=rec_fe["recommended_agent"]["agent_id"], mode=AssignmentMode.RECOMMENDED),
                    admin["id"],
                )

                mcp_calls_fe.append(await _call_tool(session_fe, "get_ready_tasks", {"plan_id": plan["id"]}))
                inbox_res = await _call_tool(session_fe, "inbox", {"unread_only": False})
                mcp_calls_fe.append(inbox_res)
                mcp_calls_fe.append(await _call_tool(session_fe, "get_orchestration_risks", {"plan_id": plan["id"]}))

                claim_fe = await _call_tool(
                    session_fe,
                    "claim",
                    {
                        "paths": ["frontend/src/api/client.js", "frontend/src/components/TaskPriorityBadge.tsx"],
                        "mode": "exclusive",
                        "intent": "Update UI for priority schema",
                    },
                )
                mcp_calls_fe.append(claim_fe)
                claim_fe_id = claim_fe["payload"]["result"]["claim_id"]
                mcp_calls_fe.append(
                    await _call_tool(
                        session_fe,
                        "report_task_progress",
                        {
                            "task_id": fe_task["id"],
                            "event_kind": "started",
                            "summary": "Integrating updated task priority API",
                            "idempotency_key": "fe-1",
                        },
                    )
                )
                mcp_calls_fe.append(
                    await _call_tool(
                        session_fe,
                        "submit_task_for_review",
                        {"task_id": fe_task["id"], "summary": "Frontend integration ready", "validation_commands": []},
                    )
                )
                mcp_calls_fe.append(
                    await _call_tool(
                        session_fe,
                        "release",
                        {"claim_id": claim_fe_id, "summary": "Frontend updated"},
                    )
                )

            # Wave 4: Admin approves frontend -> QA runs allowlisted Task Manager tests -> complete plan & merge approval
            orch.decide_task_review(fe_task["id"], TaskReviewDecisionRequest(approved=True, note="Frontend clean"), admin["id"])
            rec_qa = orch.recommend_task_assignment(qa_task["id"], admin["id"])
            orch.assign_task(
                qa_task["id"],
                TaskAssignRequest(agent_id=rec_qa["recommended_agent"]["agent_id"], mode=AssignmentMode.RECOMMENDED),
                admin["id"],
            )
            orch.report_task_progress(
                qa_task["id"],
                TaskProgressCreate(agent_id=agent_qa.id, event_kind="started", summary="Running backend test suite"),
                qa_human["id"],
            )
            submitted_qa = orch.submit_task_for_review(
                qa_task["id"],
                TaskReviewSubmitRequest(
                    agent_id=agent_qa.id,
                    summary="All backend regression checks passed",
                    validation_commands=["task_manager_backend_tests"],
                    run_git_verification=False,
                ),
                qa_human["id"],
                checkout_root=checkout,
            )
            orch.decide_task_review(qa_task["id"], TaskReviewDecisionRequest(approved=True, note="QA green"), admin["id"])

            for extra in extra_tasks:
                orch.assign_task(extra["id"], TaskAssignRequest(agent_id=agent_qa.id, mode=AssignmentMode.MANUAL), admin["id"])
                orch.report_task_progress(
                    extra["id"],
                    TaskProgressCreate(agent_id=agent_qa.id, event_kind="started", summary="Finalizing follow-up task"),
                    qa_human["id"],
                )
                orch.submit_task_for_review(
                    extra["id"],
                    TaskReviewSubmitRequest(agent_id=agent_qa.id, summary="Done", run_git_verification=False),
                    qa_human["id"],
                )
                orch.decide_task_review(extra["id"], TaskReviewDecisionRequest(approved=True, note="Approved"), admin["id"])

            risk_report = orch.get_orchestration_risks(proj.id, admin["id"], plan_id=plan["id"])
            final_plan = orch.get_execution_plan(plan["id"], admin["id"])
            merge_appr = orch.create_approval_request(
                ApprovalCreateRequest(
                    project_id=proj.id,
                    action_type="git.merge",
                    resource_id="feature/priority-orchestration",
                    parameters={"source_branch": "feature/priority-orchestration", "target_branch": "main"},
                ),
                admin["id"],
            )
            merge_decided = orch.decide_approval(
                merge_appr["id"],
                ApprovalDecisionRequest(approved=True, note="Approved for main merge after QA validation"),
                admin["id"],
            )

            recovery_summary = _run_stalled_recovery_check(tmp_dir)

            be_errors = [c["tool"] for c in mcp_calls_be if c["isError"] or not c["payload"].get("ok", True)]
            fe_errors = [c["tool"] for c in mcp_calls_fe if c["isError"] or not c["payload"].get("ok", True)]
            notices = inbox_res["payload"].get("result", {}).get("notices", [])

            summary = {
                "execution_mode": "scripted_agents_plus_real_mcp_stdio",
                "plan_id": final_plan["id"],
                "plan_status": final_plan["status"],
                "task_count": len(final_plan["tasks"]),
                "task_statuses": {t["title"]: t["status"] for t in final_plan["tasks"]},
                "parallel_waves": len(preview["parallel_waves"]),
                "frontend_blocked_while_backend_active": fe_task["id"] not in ready_mid,
                "mcp_sessions": {
                    "agent_a_backend_tools_discovered": len(tools_be.tools),
                    "agent_b_frontend_tools_discovered": len(tools_fe.tools),
                    "agent_a_errors": be_errors,
                    "agent_b_errors": fe_errors,
                    "agent_b_notices_received": len(notices),
                },
                "qa_validation": submitted_qa["latest_validation"],
                "stalled_recovery_demo": recovery_summary,
                "final_risk_summary": {
                    "risk_breakdown": risk_report["risk_breakdown"],
                    "integration_checkpoints": len(risk_report["integration_checkpoints"]),
                    "contract_compatibility": risk_report["contract_compatibility"],
                },
                "merge_approval_status": merge_decided["status"],
            }
            if output_path is not None:
                output_path.parent.mkdir(parents=True, exist_ok=True)
                output_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
            return summary
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            application.state.repository.close()


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Run AgentVCS Phase 11 end-to-end orchestration demo")
    parser.add_argument("--output", type=Path, default=None, help="Optional JSON summary output path")
    args = parser.parse_args()
    result = asyncio.run(run_demo_async(args.output))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
