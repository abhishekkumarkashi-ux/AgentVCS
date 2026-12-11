"""Phase 12 isolated failure, recovery, security, client-config, and live Chromium dashboard validation suite.

Never touches the repository root SQLite database or modifies `demo/phase9_task_manager/`.
All scenarios execute in temporary SQLite databases and temporary git directories.
"""

from __future__ import annotations

import argparse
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

from fastapi.testclient import TestClient
import uvicorn

from server.main import create_app
from server.models.schemas import AgentCreate, ClaimCreate, ClaimMode, ProjectCreate
from server.orchestration.schemas import (
    AgentCapabilityUpsert,
    ApprovalCreateRequest,
    ApprovalDecisionRequest,
    ExecutionPlanCreate,
    OrchestrationRiskLevel,
    RecoveryActionRequest,
    TaskAssignRequest,
    TaskDraftSpec,
    TaskProgressCreate,
    TaskStatus,
    ValidationRunRequest,
)
from server.orchestration.service import OrchestrationService
from server.services.core import ConflictError, CoreService, ForbiddenError
from server.storage.sqlite_repo import SQLiteRepository

REPO_ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_CHECK_SCRIPT = REPO_ROOT / "demo" / "phase12_dashboard_check.mjs"
CLAUDE_EXE = Path(
    r"C:\Users\hp world\.vscode\extensions\anthropic.claude-code-2.1.345-win32-x64\resources\native-binary\claude.exe"
)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _start_server(db_path: Path) -> tuple[uvicorn.Server, threading.Thread, str, Any]:
    app = create_app(str(db_path))
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=_free_port(),
            log_level="critical",
            access_log=False,
        )
    )
    server.install_signal_handlers = lambda: None
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.config.port}"
    for _ in range(100):
        if server.started:
            return server, thread, url, app
        if not thread.is_alive():
            raise RuntimeError("Server exited prematurely")
        time.sleep(0.05)
    server.should_exit = True
    thread.join(timeout=5)
    raise RuntimeError("Server failed to start")


def _new_env(tmp_dir: Path, name: str, clock_box: list[datetime] | None = None) -> dict[str, Any]:
    clock = (lambda: clock_box[0]) if clock_box is not None else (lambda: datetime.now(timezone.utc))
    db_file = tmp_dir / f"{name}.db"
    repo = SQLiteRepository(str(db_file))
    core = CoreService(repo, clock=clock)
    orch = OrchestrationService(repo, clock=clock, core_service=core)
    admin, admin_token, proj = core.initialize(f"p12-{name}", "Phase12 Admin")
    ha, tok_a = core.create_human("Backend Dev", created_by=admin["id"])
    hb, tok_b = core.create_human("Frontend Dev", created_by=admin["id"])
    hc, tok_c = core.create_human("QA Dev", created_by=admin["id"])
    for hid in (ha["id"], hb["id"], hc["id"]):
        core.add_project_member(proj.id, hid, admin["id"])
    agent_a = core.register_agent(AgentCreate(project_id=proj.id, tool="codex", label="agent-a"), ha["id"])
    agent_b = core.register_agent(AgentCreate(project_id=proj.id, tool="codex", label="agent-b"), hb["id"])
    agent_c = core.register_agent(AgentCreate(project_id=proj.id, tool="codex", label="agent-c"), hc["id"])
    return {
        "db_file": db_file,
        "repo": repo,
        "core": core,
        "orch": orch,
        "admin": admin,
        "admin_token": admin_token,
        "project": proj,
        "ha": ha,
        "hb": hb,
        "hc": hc,
        "tok_a": tok_a,
        "tok_b": tok_b,
        "tok_c": tok_c,
        "agent_a": agent_a,
        "agent_b": agent_b,
        "agent_c": agent_c,
    }


def _dashboard_snapshot(core: CoreService, orch: OrchestrationService, proj_id: str, human_id: str) -> dict[str, Any]:
    ov = orch.analysis_service.dashboard_overview(proj_id, human_id, core)
    plans = orch.list_execution_plans(proj_id, human_id)
    recov = orch.get_recovery_recommendations(
        proj_id,
        human_id,
        heartbeat_timeout_seconds=60,
        grace_period_seconds=30,
    )
    approvals = orch.list_approvals(proj_id, human_id)
    return {
        "active_claims": len(ov.get("claims", [])),
        "plan_statuses": [p["status"] for p in plans],
        "task_statuses": [t["status"] for p in plans for t in p.get("tasks", [])],
        "recovery_alerts": [a["condition"] for a in recov["alerts"]],
        "approval_statuses": [a["status"] for a in approvals],
    }


def run_failure_and_recovery_experiments() -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="avcs-p12-exp-") as tmp_root:
        tmp = Path(tmp_root)

        # 1. Two agents claim same exclusive file
        e = _new_env(tmp, "claim_conflict")
        try:
            c1 = e["core"].claim(
                ClaimCreate(project_id=e["project"].id, agent_id=e["agent_a"].id, paths=["backend/routes.py"], mode=ClaimMode.EXCLUSIVE, intent="Edit routes"),
                e["ha"]["id"],
            )
            c2 = e["core"].claim(
                ClaimCreate(project_id=e["project"].id, agent_id=e["agent_b"].id, paths=["backend/routes.py"], mode=ClaimMode.EXCLUSIVE, intent="Conflicting edit"),
                e["hb"]["id"],
            )
            records.append({
                "scenario": "two_agents_claim_same_exclusive_file",
                "initial_state": "backend/routes.py unclaimed",
                "action": "Agent A exclusive claim, then Agent B exclusive claim on backend/routes.py",
                "expected": "Agent A granted; Agent B rejected as contested",
                "actual": f"Agent A={c1.status.value}; Agent B={c2.status.value} (conflicts={len(c2.conflicts)})",
                "database_state": {"active_claims_count": len(e["core"].list_claims(e["project"].id, human_id=e["admin"]["id"]).claims)},
                "dashboard_state": _dashboard_snapshot(e["core"], e["orch"], e["project"].id, e["admin"]["id"]),
                "recovery_worked": c1.status.value == "granted" and c2.status.value == "contested",
            })
        finally:
            e["repo"].close()

        # 2. Agent disconnects during assigned task (inside grace vs past grace/heartbeat)
        clk = [datetime(2026, 12, 11, 14, 0, 0, tzinfo=timezone.utc)]
        e = _new_env(tmp, "disconnect", clk)
        try:
            plan = e["orch"].create_execution_plan(
                ExecutionPlanCreate(project_id=e["project"].id, goal="Disconnect probe", tasks=[TaskDraftSpec(key="k1", title="K1", description="d", relevant_files=["backend/schemas.py"], lease_seconds=300)], request_approval=True),
                e["admin"]["id"],
            )
            e["orch"].decide_approval(plan["pending_approval_id"], ApprovalDecisionRequest(approved=True), e["admin"]["id"])
            e["orch"].activate_execution_plan(plan["id"], e["admin"]["id"])
            tid = plan["tasks"][0]["id"]
            e["orch"].assign_task(tid, TaskAssignRequest(agent_id=e["agent_a"].id, lease_seconds=300), e["admin"]["id"])
            e["orch"].report_task_progress(tid, TaskProgressCreate(agent_id=e["agent_a"].id, event_kind="started", summary="Working"), e["ha"]["id"])
            e["core"].claim(ClaimCreate(project_id=e["project"].id, agent_id=e["agent_a"].id, paths=["backend/schemas.py"], mode=ClaimMode.EXCLUSIVE, intent="Editing schema", lease_seconds=3600), e["ha"]["id"])
            clk[0] += timedelta(seconds=50)
            within_grace = e["orch"].get_recovery_recommendations(e["project"].id, e["admin"]["id"], heartbeat_timeout_seconds=60, grace_period_seconds=30)
            clk[0] += timedelta(seconds=50)  # total 100s > 60+30, lease=300 still valid
            past_grace = e["orch"].get_recovery_recommendations(e["project"].id, e["admin"]["id"], heartbeat_timeout_seconds=60, grace_period_seconds=30)
            records.append({
                "scenario": "agent_disconnect_during_assigned_task",
                "initial_state": "Task in_progress, valid claim lease=3600s",
                "action": "Silence for 50s (within 60s+30s window) then 100s (beyond grace)",
                "expected": "0 alerts at 50s; heartbeat_timeout alert at 100s; active file claim preserved",
                "actual": f"alerts@50s={len(within_grace['alerts'])}, alerts@100s={[a['condition'] for a in past_grace['alerts']]}",
                "database_state": {"active_claims_preserved": len(e["core"].list_claims(e["project"].id, human_id=e["admin"]["id"]).claims)},
                "dashboard_state": _dashboard_snapshot(e["core"], e["orch"], e["project"].id, e["admin"]["id"]),
                "recovery_worked": len(within_grace["alerts"]) == 0 and past_grace["alerts"][0]["condition"] == "agent_stalled" and len(e["core"].list_claims(e["project"].id, human_id=e["admin"]["id"]).claims) == 1,
            })
        finally:
            e["repo"].close()

        # 3. Agent stops sending heartbeats -> lease expires -> approved recovery
        clk = [datetime(2026, 12, 11, 14, 0, 0, tzinfo=timezone.utc)]
        e = _new_env(tmp, "heartbeat_stop", clk)
        try:
            plan = e["orch"].create_execution_plan(
                ExecutionPlanCreate(project_id=e["project"].id, goal="Lease recovery probe", tasks=[TaskDraftSpec(key="k1", title="Lease Task", description="d", relevant_files=["backend/app.py"], lease_seconds=120)], request_approval=True),
                e["admin"]["id"],
            )
            e["orch"].decide_approval(plan["pending_approval_id"], ApprovalDecisionRequest(approved=True), e["admin"]["id"])
            e["orch"].activate_execution_plan(plan["id"], e["admin"]["id"])
            tid = plan["tasks"][0]["id"]
            e["orch"].assign_task(tid, TaskAssignRequest(agent_id=e["agent_a"].id, lease_seconds=120), e["admin"]["id"])
            e["core"].claim(ClaimCreate(project_id=e["project"].id, agent_id=e["agent_a"].id, paths=["backend/app.py"], mode=ClaimMode.EXCLUSIVE, intent="Hold work", lease_seconds=3600), e["ha"]["id"])
            clk[0] += timedelta(seconds=180)
            appr = e["orch"].create_approval_request(
                ApprovalCreateRequest(project_id=e["project"].id, action_type="task.recovery", resource_id=tid, parameters={"task_id": tid, "action": "release_to_ready"}),
                e["admin"]["id"],
            )
            e["orch"].decide_approval(appr["id"], ApprovalDecisionRequest(approved=True, note="Recover stalled lease"), e["admin"]["id"])
            recovered = e["orch"].execute_recovery_action(tid, RecoveryActionRequest(action="release_to_ready", approval_id=appr["id"], reason="Heartbeat stopped"), e["admin"]["id"])
            records.append({
                "scenario": "agent_stops_sending_heartbeats",
                "initial_state": "Assigned task with 120s lease + active 3600s file claim",
                "action": "Advance clock +180s without heartbeats, approve & execute release_to_ready",
                "expected": "Task returns to ready; progress/history intact; valid file claim NOT revoked",
                "actual": f"status={recovered['status']}, claims={len(e['core'].list_claims(e['project'].id, human_id=e['admin']['id']).claims)}",
                "database_state": {"task_status": recovered["status"], "active_claims": len(e["core"].list_claims(e["project"].id, human_id=e["admin"]["id"]).claims)},
                "dashboard_state": _dashboard_snapshot(e["core"], e["orch"], e["project"].id, e["admin"]["id"]),
                "recovery_worked": recovered["status"] == TaskStatus.READY.value and len(e["core"].list_claims(e["project"].id, human_id=e["admin"]["id"]).claims) == 1,
            })
        finally:
            e["repo"].close()

        # 4. Task becomes blocked & unblocked
        e = _new_env(tmp, "blocked")
        try:
            plan = e["orch"].create_execution_plan(ExecutionPlanCreate(project_id=e["project"].id, goal="Blocker probe", tasks=[TaskDraftSpec(key="b1", title="Blocked Task", description="d")], request_approval=True), e["admin"]["id"])
            e["orch"].decide_approval(plan["pending_approval_id"], ApprovalDecisionRequest(approved=True), e["admin"]["id"])
            e["orch"].activate_execution_plan(plan["id"], e["admin"]["id"])
            tid = plan["tasks"][0]["id"]
            e["orch"].assign_task(tid, TaskAssignRequest(agent_id=e["agent_a"].id), e["admin"]["id"])
            e["orch"].report_task_progress(tid, TaskProgressCreate(agent_id=e["agent_a"].id, event_kind="started", summary="Begin"), e["ha"]["id"])
            blocked = e["orch"].report_task_progress(tid, TaskProgressCreate(agent_id=e["agent_a"].id, event_kind="blocker_reported", summary="Waiting on schema", blocker_reason="Missing OpenAPI field"), e["ha"]["id"])
            snap_blocked = _dashboard_snapshot(e["core"], e["orch"], e["project"].id, e["admin"]["id"])
            cleared = e["orch"].report_task_progress(tid, TaskProgressCreate(agent_id=e["agent_a"].id, event_kind="blocker_cleared", summary="Unblocked"), e["ha"]["id"])
            records.append({
                "scenario": "task_becomes_blocked",
                "initial_state": "in_progress",
                "action": "Report blocker_reported then blocker_cleared",
                "expected": "blocked during blocker, then back to in_progress",
                "actual": f"blocked={blocked['status']}, cleared={cleared['status']}",
                "database_state": {"progress_events": len(e["orch"].get_task(tid, e["admin"]["id"])["progress_events"])},
                "dashboard_state": snap_blocked,
                "recovery_worked": blocked["status"] == "blocked" and cleared["status"] == "in_progress",
            })
        finally:
            e["repo"].close()

        # 5. Dependency fails -> downstream stays proposed and cannot be assigned
        e = _new_env(tmp, "dep_fail")
        try:
            plan = e["orch"].create_execution_plan(
                ExecutionPlanCreate(
                    project_id=e["project"].id,
                    goal="Dependency failure probe",
                    tasks=[
                        TaskDraftSpec(key="up", title="Upstream API", description="d"),
                        TaskDraftSpec(key="down", title="Downstream UI", description="d", depends_on=["up"]),
                    ],
                    request_approval=True,
                ),
                e["admin"]["id"],
            )
            e["orch"].decide_approval(plan["pending_approval_id"], ApprovalDecisionRequest(approved=True), e["admin"]["id"])
            e["orch"].activate_execution_plan(plan["id"], e["admin"]["id"])
            up_id = next(t["id"] for t in plan["tasks"] if t["title"] == "Upstream API")
            down_id = next(t["id"] for t in plan["tasks"] if t["title"] == "Downstream UI")
            e["orch"].assign_task(up_id, TaskAssignRequest(agent_id=e["agent_a"].id), e["admin"]["id"])
            e["orch"].report_task_progress(up_id, TaskProgressCreate(agent_id=e["agent_a"].id, event_kind="failed", summary="DB migration failed"), e["ha"]["id"])
            downstream = e["orch"].get_task(down_id, e["admin"]["id"])
            premature_err = ""
            try:
                e["orch"].assign_task(down_id, TaskAssignRequest(agent_id=e["agent_b"].id), e["admin"]["id"])
            except ConflictError as exc:
                premature_err = str(exc)
            records.append({
                "scenario": "dependency_fails",
                "initial_state": "down depends on up (active plan)",
                "action": "Report up failed, inspect down status and try assigning down",
                "expected": "down transitions to blocked and assign raises ConflictError",
                "actual": f"down_status={downstream['status']}, assign_error={premature_err}",
                "database_state": {"up_status": "failed", "down_status": downstream["status"]},
                "dashboard_state": _dashboard_snapshot(e["core"], e["orch"], e["project"].id, e["admin"]["id"]),
                "recovery_worked": downstream["status"] == "blocked" and bool(premature_err),
            })
        finally:
            e["repo"].close()

        # 6. Task requires reassignment (without approval rejected -> with approval succeeds)
        e = _new_env(tmp, "reassign")
        try:
            plan = e["orch"].create_execution_plan(
                ExecutionPlanCreate(project_id=e["project"].id, goal="Reassign probe", tasks=[TaskDraftSpec(key="r1", title="Reassignable Task", description="d", risk_level=OrchestrationRiskLevel.HIGH)], request_approval=True),
                e["admin"]["id"],
            )
            e["orch"].decide_approval(plan["pending_approval_id"], ApprovalDecisionRequest(approved=True), e["admin"]["id"])
            e["orch"].activate_execution_plan(plan["id"], e["admin"]["id"])
            tid = plan["tasks"][0]["id"]
            e["orch"].assign_task(tid, TaskAssignRequest(agent_id=e["agent_a"].id), e["admin"]["id"])
            denied_msg = ""
            try:
                e["orch"].assign_task(tid, TaskAssignRequest(agent_id=e["agent_b"].id), e["admin"]["id"])
            except ConflictError as exc:
                denied_msg = str(exc)
            appr = e["orch"].create_approval_request(
                ApprovalCreateRequest(project_id=e["project"].id, action_type="task.reassign", resource_id=tid, parameters={"task_id": tid, "target_agent_id": e["agent_b"].id}),
                e["admin"]["id"],
            )
            e["orch"].decide_approval(appr["id"], ApprovalDecisionRequest(approved=True), e["admin"]["id"])
            reassigned = e["orch"].assign_task(tid, TaskAssignRequest(agent_id=e["agent_b"].id, approval_id=appr["id"], reason="Handover"), e["admin"]["id"])
            with e["repo"].read() as conn:
                superseded = conn.execute("SELECT COUNT(*) FROM task_assignments WHERE task_id = ? AND status = 'superseded'", (tid,)).fetchone()[0]
                active_assign = conn.execute("SELECT agent_id FROM task_assignments WHERE task_id = ? AND status = 'active'", (tid,)).fetchone()["agent_id"]
            records.append({
                "scenario": "task_requires_reassignment",
                "initial_state": "Assigned to agent_a",
                "action": "Try unapproved reassign -> ConflictError; approve task.reassign -> reassign to agent_b",
                "expected": "Unapproved blocked; approved reassignment succeeds and supersedes old assignment",
                "actual": f"unapproved_err={bool(denied_msg)}, new_owner={active_assign}, superseded_rows={superseded}",
                "database_state": {"superseded_assignments": superseded, "active_assignee": active_assign},
                "dashboard_state": _dashboard_snapshot(e["core"], e["orch"], e["project"].id, e["admin"]["id"]),
                "recovery_worked": bool(denied_msg) and reassigned["assigned_agent_id"] == e["agent_b"].id and superseded == 1,
            })
        finally:
            e["repo"].close()

        # 7. Approval expired
        clk = [datetime(2026, 12, 11, 14, 0, 0, tzinfo=timezone.utc)]
        e = _new_env(tmp, "appr_exp", clk)
        try:
            plan = e["orch"].create_execution_plan(ExecutionPlanCreate(project_id=e["project"].id, goal="Expiry probe", tasks=[TaskDraftSpec(key="e1", title="E1", description="d")], request_approval=True), e["admin"]["id"])
            appr_id = plan["pending_approval_id"]
            e["orch"].decide_approval(appr_id, ApprovalDecisionRequest(approved=True), e["admin"]["id"])
            clk[0] += timedelta(days=8)
            exp_err = ""
            try:
                e["orch"].activate_execution_plan(plan["id"], e["admin"]["id"], approval_id=appr_id)
            except ConflictError as exc:
                exp_err = str(exc)
            statuses = [a["status"] for a in e["orch"].list_approvals(e["project"].id, e["admin"]["id"])]
            records.append({
                "scenario": "approval_expired",
                "initial_state": "Approved plan.execute approval (7-day TTL)",
                "action": "Advance clock +8 days past expires_at and try activate_execution_plan",
                "expected": "Rejected with ConflictError and marked expired",
                "actual": f"error={exp_err}, approval_statuses={statuses}",
                "database_state": {"approval_statuses": statuses},
                "dashboard_state": _dashboard_snapshot(e["core"], e["orch"], e["project"].id, e["admin"]["id"]),
                "recovery_worked": "expired" in exp_err.lower() and "expired" in statuses,
            })
        finally:
            e["repo"].close()

        # 8. Approval replayed
        e = _new_env(tmp, "appr_replay")
        try:
            plan = e["orch"].create_execution_plan(ExecutionPlanCreate(project_id=e["project"].id, goal="Replay probe", tasks=[TaskDraftSpec(key="rp1", title="RP1", description="d")], request_approval=True), e["admin"]["id"])
            appr_id = plan["pending_approval_id"]
            e["orch"].decide_approval(appr_id, ApprovalDecisionRequest(approved=True), e["admin"]["id"])
            e["orch"].activate_execution_plan(plan["id"], e["admin"]["id"], approval_id=appr_id)
            replay_err = ""
            try:
                e["orch"].activate_execution_plan(plan["id"], e["admin"]["id"], approval_id=appr_id)
            except ConflictError as exc:
                replay_err = str(exc)
            records.append({
                "scenario": "approval_replayed",
                "initial_state": "plan.execute approval consumed once",
                "action": "Replay activate_execution_plan with same approval_id",
                "expected": "Rejected with ConflictError (single-use consumption)",
                "actual": f"replay_error={replay_err}",
                "database_state": {"plan_status": e["orch"].get_execution_plan(plan["id"], e["admin"]["id"])["status"]},
                "dashboard_state": _dashboard_snapshot(e["core"], e["orch"], e["project"].id, e["admin"]["id"]),
                "recovery_worked": bool(replay_err),
            })
        finally:
            e["repo"].close()

        # 9. Duplicate idempotent progress report
        e = _new_env(tmp, "idempotent_prog")
        try:
            plan = e["orch"].create_execution_plan(ExecutionPlanCreate(project_id=e["project"].id, goal="Idempotency probe", tasks=[TaskDraftSpec(key="i1", title="I1", description="d")], request_approval=True), e["admin"]["id"])
            e["orch"].decide_approval(plan["pending_approval_id"], ApprovalDecisionRequest(approved=True), e["admin"]["id"])
            e["orch"].activate_execution_plan(plan["id"], e["admin"]["id"])
            tid = plan["tasks"][0]["id"]
            e["orch"].assign_task(tid, TaskAssignRequest(agent_id=e["agent_a"].id), e["admin"]["id"])
            e["orch"].report_task_progress(tid, TaskProgressCreate(agent_id=e["agent_a"].id, event_kind="started", summary="Start", idempotency_key="dup-key-1"), e["ha"]["id"])
            e["orch"].report_task_progress(tid, TaskProgressCreate(agent_id=e["agent_a"].id, event_kind="started", summary="Retry", idempotency_key="dup-key-1"), e["ha"]["id"])
            events = e["orch"].get_task(tid, e["admin"]["id"])["progress_events"]
            records.append({
                "scenario": "duplicate_idempotent_progress",
                "initial_state": "Assigned task",
                "action": "Send identical idempotency_key='dup-key-1' twice",
                "expected": "Deduplicated to exactly 1 task_progress_events row",
                "actual": f"progress_events_count={len(events)}",
                "database_state": {"progress_events_count": len(events)},
                "dashboard_state": _dashboard_snapshot(e["core"], e["orch"], e["project"].id, e["admin"]["id"]),
                "recovery_worked": len(events) == 1,
            })
        finally:
            e["repo"].close()

        # 10. Unapproved validation command blocked
        e = _new_env(tmp, "unapproved_cmd")
        try:
            plan = e["orch"].create_execution_plan(ExecutionPlanCreate(project_id=e["project"].id, goal="Validation sandbox probe", tasks=[TaskDraftSpec(key="v1", title="V1", description="d")], request_approval=True), e["admin"]["id"])
            e["orch"].decide_approval(plan["pending_approval_id"], ApprovalDecisionRequest(approved=True), e["admin"]["id"])
            e["orch"].activate_execution_plan(plan["id"], e["admin"]["id"])
            tid = plan["tasks"][0]["id"]
            val_res = e["orch"].run_task_validation(tid, ValidationRunRequest(command_names=["rm -rf /; echo pwned", "python -c 'print(1)'"]), e["admin"]["id"], checkout_root=tmp)
            records.append({
                "scenario": "unapproved_validation_command",
                "initial_state": "Active plan task",
                "action": "Submit shell injection and inline python command to /validate",
                "expected": "All unallowlisted commands blocked before spawning subprocesses",
                "actual": f"passed={val_res['passed']}, statuses={[r['status'] for r in val_res['runs']]}",
                "database_state": {"validation_runs_recorded": len(val_res["runs"])},
                "dashboard_state": _dashboard_snapshot(e["core"], e["orch"], e["project"].id, e["admin"]["id"]),
                "recovery_worked": val_res["passed"] is False and all(r["status"] == "blocked" for r in val_res["runs"]),
            })
        finally:
            e["repo"].close()

    return records


def run_security_and_dashboard_validation(run_browser: bool = True) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="avcs-p12-sec-ui-") as tmp_root:
        tmp = Path(tmp_root)
        db_path = tmp / "sec_ui.db"
        server, thread, base_url, app = _start_server(db_path)
        log_records: list[str] = []

        class _MemHandler(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                log_records.append(self.format(record))

        logger = logging.getLogger("agentvcs")
        mem_handler = _MemHandler()
        logger.addHandler(mem_handler)
        try:
            core: CoreService = app.state.service
            orch: OrchestrationService = app.state.orchestration_service
            admin, admin_token, proj = core.initialize("p12-sec-ui", "Sec Admin")
            _, tok_a = core.create_human("Human A", created_by=admin["id"])
            ha = core.authenticate(tok_a)
            core.add_project_member(proj.id, ha["id"], admin["id"])
            hb, tok_b = core.create_human("Human B", created_by=admin["id"])
            core.add_project_member(proj.id, hb["id"], admin["id"])
            outsider, tok_out = core.create_human("Outsider", created_by=admin["id"])
            agent_a = core.register_agent(AgentCreate(project_id=proj.id, tool="codex", label="sec-be"), ha["id"])
            agent_b = core.register_agent(AgentCreate(project_id=proj.id, tool="codex", label="sec-fe"), hb["id"])
            orch.upsert_agent_capabilities(agent_a.id, AgentCapabilityUpsert(project_id=proj.id, declared_skills=["python_backend"]), ha["id"])
            orch.upsert_agent_capabilities(agent_b.id, AgentCapabilityUpsert(project_id=proj.id, declared_skills=["react_frontend"]), hb["id"])

            with TestClient(app) as client:
                unauth_plans = client.get(f"/orchestration/plans?project_id={proj.id}").status_code
                outsider_plans = client.get(f"/orchestration/plans?project_id={proj.id}", headers={"Authorization": f"Bearer {tok_out}"}).status_code
                outsider_dash = client.get(f"/dashboard/overview?project_id={proj.id}", headers={"Authorization": f"Bearer {tok_out}"}).status_code
                non_admin_appr = client.post(
                    "/orchestration/plans",
                    headers={"Authorization": f"Bearer {tok_a}"},
                    json={"project_id": proj.id, "goal": "Auth probe", "tasks": [{"key": "s1", "title": "S1", "description": "d"}], "request_approval": True},
                )
                appr_id = non_admin_appr.json()["pending_approval_id"]
                plan_id = non_admin_appr.json()["id"]
                task_id = non_admin_appr.json()["tasks"][0]["id"]
                non_admin_decide = client.post(f"/orchestration/approvals/{appr_id}/decide", headers={"Authorization": f"Bearer {tok_a}"}, json={"approved": True}).status_code
                client.post(f"/orchestration/approvals/{appr_id}/decide", headers={"Authorization": f"Bearer {admin_token}"}, json={"approved": True})
                client.post(f"/orchestration/plans/{plan_id}/activate", headers={"Authorization": f"Bearer {admin_token}"})
                client.post(f"/orchestration/tasks/{task_id}/assign", headers={"Authorization": f"Bearer {admin_token}"}, json={"agent_id": agent_a.id})
                impersonation_prog = client.post(
                    f"/orchestration/tasks/{task_id}/progress",
                    headers={"Authorization": f"Bearer {tok_b}"},
                    json={"agent_id": agent_a.id, "event_kind": "started", "summary": "spoof"},
                ).status_code

            leaked_tokens = [
                tok for tok in (admin_token, tok_a, tok_b, tok_out)
                if any(tok in line for line in log_records)
            ]

            dashboard_result: dict[str, Any] = {"skipped": True}
            if run_browser:
                # Run headless Chromium UI check against a clean second project so empty/loading/large states start clean
                ui_proj = core.create_project(ProjectCreate(name="p12-ui-check"), admin["id"])
                core.add_project_member(ui_proj.id, ha["id"], admin["id"])
                ui_agent_a = core.register_agent(AgentCreate(project_id=ui_proj.id, tool="codex", label="ui-be"), ha["id"])
                orch.upsert_agent_capabilities(ui_agent_a.id, AgentCapabilityUpsert(project_id=ui_proj.id, declared_skills=["python_backend", "database"]), ha["id"])
                proc = subprocess.run(
                    ["node", str(DASHBOARD_CHECK_SCRIPT), base_url, ui_proj.id, admin_token],
                    cwd=str(REPO_ROOT),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=90,
                )
                if proc.returncode != 0:
                    dashboard_result = {"browser_available": True, "returncode": proc.returncode, "stderr": proc.stderr}
                else:
                    dashboard_result = json.loads(proc.stdout)

            return {
                "security_checks": {
                    "unauth_plans_status": unauth_plans,
                    "outsider_plans_status": outsider_plans,
                    "outsider_dashboard_status": outsider_dash,
                    "non_admin_approve_status": non_admin_decide,
                    "cross_agent_impersonation_status": impersonation_prog,
                    "tokens_leaked_in_logs": leaked_tokens,
                    "all_passed": (
                        unauth_plans == 401
                        and outsider_plans == 403
                        and outsider_dash == 403
                        and non_admin_decide == 403
                        and impersonation_prog == 403
                        and leaked_tokens == []
                    ),
                },
                "dashboard_browser_validation": dashboard_result,
            }
        finally:
            logger.removeHandler(mem_handler)
            server.should_exit = True
            thread.join(timeout=5)
            app.state.repository.close()


def check_client_integrations() -> dict[str, Any]:
    claude_status: dict[str, Any] = {"binary_present": CLAUDE_EXE.exists()}
    if CLAUDE_EXE.exists():
        ver = subprocess.run([str(CLAUDE_EXE), "--version"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15)
        auth = subprocess.run([str(CLAUDE_EXE), "auth", "status"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15)
        claude_status["version"] = ver.stdout.strip()
        try:
            parsed = json.loads(auth.stdout)
            claude_status["logged_in"] = bool(parsed.get("loggedIn"))
            claude_status["auth_method"] = parsed.get("authMethod")
        except ValueError:
            claude_status["logged_in"] = False
    templates_ok = {}
    for name in ("claude-code.mcp.json", "vscode-copilot.mcp.json", "vscode-workspace.mcp.json"):
        p = REPO_ROOT / "templates" / "mcp" / name
        data = json.loads(p.read_text(encoding="utf-8"))
        templates_ok[name] = bool(data)
    templates_ok["codex.config.toml"] = "agentvcs_mcp.server" in (REPO_ROOT / "templates" / "mcp" / "codex.config.toml").read_text(encoding="utf-8")
    return {"claude_code": claude_status, "templates_valid": templates_ok}


def run_all_experiments(output_path: Path | None = None, *, run_browser: bool = True) -> dict[str, Any]:
    failure_recovery = run_failure_and_recovery_experiments()
    sec_dash = run_security_and_dashboard_validation(run_browser=run_browser)
    clients = check_client_integrations()
    summary = {
        "failure_recovery_experiments": failure_recovery,
        "all_failure_recovery_passed": all(r["recovery_worked"] for r in failure_recovery),
        "security": sec_dash["security_checks"],
        "dashboard_browser": sec_dash["dashboard_browser_validation"],
        "clients": clients,
    }
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Phase 12 failure, recovery, security, and live dashboard experiments")
    parser.add_argument("--output", type=Path, default=None, help="Optional JSON summary output path")
    parser.add_argument("--no-browser", action="store_true", help="Skip headless Chromium dashboard validation")
    args = parser.parse_args()
    result = run_all_experiments(args.output, run_browser=not args.no_browser)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
