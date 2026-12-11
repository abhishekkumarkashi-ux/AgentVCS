"""Tests for Phase 11 Stages 2-10 orchestration core, scheduler, recovery, approvals, and validation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

import pytest

from server.analysis.service import AnalysisService
from server.intelligence.service import IntelligenceService
from server.models.schemas import AgentCreate, ClaimCreate, ClaimMode, ContractCreate
from server.orchestration.planner import decompose_goal, validate_task_dag
from server.orchestration.schemas import (
    AgentCapabilityUpsert,
    ApprovalCreateRequest,
    ApprovalDecisionRequest,
    AssignmentMode,
    CapabilityAvailability,
    ExecutionPlanCreate,
    OrchestrationRiskLevel,
    RecoveryActionRequest,
    TaskAssignRequest,
    TaskAssignmentDecisionRequest,
    TaskDraftSpec,
    TaskProgressCreate,
    TaskReviewDecisionRequest,
    TaskReviewSubmitRequest,
    TaskStatus,
    ValidationRunRequest,
)
from server.orchestration.service import OrchestrationService
from server.services.core import ConflictError, CoreService, ForbiddenError
from server.storage.sqlite_repo import SQLiteRepository


def _setup(tmp_path: Path, now_box: list[datetime] | None = None):
    clock = (lambda: now_box[0]) if now_box is not None else (lambda: datetime.now(timezone.utc))
    repo = SQLiteRepository(str(tmp_path / "orch.db"))
    core = CoreService(repo, clock=clock)
    analysis = AnalysisService(repo, clock=clock)
    intel = IntelligenceService(repo, clock=clock)
    orch = OrchestrationService(
        repo,
        clock=clock,
        core_service=core,
        analysis_service=analysis,
        intelligence_service=intel,
    )
    admin, _, project = core.initialize("orch-project", "Admin")
    member_a, _ = core.create_human("Backend Dev", created_by=admin["id"])
    member_b, _ = core.create_human("Frontend Dev", created_by=admin["id"])
    core.add_project_member(project.id, member_a["id"], admin["id"])
    core.add_project_member(project.id, member_b["id"], admin["id"])
    agent_be = core.register_agent(AgentCreate(project_id=project.id, tool="codex", label="be"), member_a["id"])
    agent_fe = core.register_agent(AgentCreate(project_id=project.id, tool="codex", label="fe"), member_b["id"])
    return {
        "repo": repo,
        "core": core,
        "analysis": analysis,
        "intel": intel,
        "orch": orch,
        "admin": admin,
        "member_a": member_a,
        "member_b": member_b,
        "project": project,
        "agent_be": agent_be,
        "agent_fe": agent_fe,
    }


def test_dag_cycle_detection_and_deterministic_goal_decomposition() -> None:
    cyclic = [
        TaskDraftSpec(key="a", title="A", description="Task A", depends_on=["b"]),
        TaskDraftSpec(key="b", title="B", description="Task B", depends_on=["a"]),
    ]
    with pytest.raises(ValueError, match="dependency cycle"):
        validate_task_dag(cyclic)

    specs = decompose_goal(
        "Add a priority-based task management feature with backend API, frontend interface and tests.",
        known_files=[
            "backend/schemas.py",
            "backend/routes.py",
            "frontend/src/types/task.ts",
            "frontend/src/api/client.js",
            "frontend/src/components/TaskPriorityBadge.tsx",
            "frontend/tests/client.test.mjs",
        ],
    )
    keys = [s.key for s in specs]
    assert "data_models" in keys
    assert "backend_api" in keys
    assert "frontend_ui" in keys
    assert "integration_tests" in keys
    be_spec = next(s for s in specs if s.key == "backend_api")
    fe_spec = next(s for s in specs if s.key == "frontend_ui")
    assert "backend_api" in fe_spec.depends_on
    assert "python_backend" in be_spec.required_capabilities


def test_plan_approval_scheduler_assignment_progress_and_review_lifecycle(tmp_path: Path) -> None:
    env = _setup(tmp_path)
    orch: OrchestrationService = env["orch"]
    core: CoreService = env["core"]
    admin, ma, mb = env["admin"], env["member_a"], env["member_b"]
    proj = env["project"]
    agent_be, agent_fe = env["agent_be"], env["agent_fe"]

    # Configure capability profiles cleanly without inventing unmeasured stats
    prof_be = orch.upsert_agent_capabilities(
        agent_be.id,
        AgentCapabilityUpsert(
            project_id=proj.id,
            declared_skills=["python_backend", "database"],
            max_concurrent_tasks=2,
        ),
        ma["id"],
    )
    assert prof_be["measured_metrics"]["task_failure_rate"] is None
    assert prof_be["measured_metrics"]["verification_reliability_score"] is None
    orch.upsert_agent_capabilities(
        agent_fe.id,
        AgentCapabilityUpsert(
            project_id=proj.id,
            declared_skills=["react_frontend", "js_ts"],
            max_concurrent_tasks=1,
        ),
        mb["id"],
    )

    # Create plan (pending_approval; never auto-executes)
    plan = orch.create_execution_plan(
        ExecutionPlanCreate(
            project_id=proj.id,
            goal="Build backend API, frontend login page, and tests.",
            tasks=[
                TaskDraftSpec(
                    key="api",
                    title="Backend API",
                    description="Implement auth routes",
                    required_capabilities=["python_backend"],
                    relevant_files=["backend/routes.py"],
                    priority=90,
                ),
                TaskDraftSpec(
                    key="ui",
                    title="Frontend UI",
                    description="Implement login form",
                    required_capabilities=["react_frontend"],
                    relevant_files=["frontend/Login.tsx"],
                    depends_on=["api"],
                    priority=80,
                ),
            ],
            request_approval=True,
        ),
        ma["id"],
    )
    assert plan["status"] == "pending_approval"
    api_task = next(t for t in plan["tasks"] if t["title"] == "Backend API")
    ui_task = next(t for t in plan["tasks"] if t["title"] == "Frontend UI")
    assert api_task["status"] == "proposed"

    # Cannot launch or assign before admin approves plan
    with pytest.raises(ConflictError):
        orch.activate_execution_plan(plan["id"], admin["id"])

    # Admin approves bound plan.execute approval and activates plan
    orch.decide_approval(
        plan["pending_approval_id"],
        ApprovalDecisionRequest(approved=True, note="Looks clean"),
        admin["id"],
    )
    active_plan = orch.activate_execution_plan(plan["id"], admin["id"], approval_id=plan["pending_approval_id"])
    assert active_plan["status"] == "active"

    # Preview execution waves
    preview = orch.preview_execution_plan(plan["id"], admin["id"])
    assert len(preview["parallel_waves"]) == 2

    # Ready tasks includes only root task `api`; `ui` remains proposed/blocked
    ready_state = orch.get_ready_tasks(proj.id, ma["id"], plan_id=plan["id"])
    assert [t["id"] for t in ready_state["ready_tasks"]] == [api_task["id"]]

    # Cannot assign dependent `ui` prematurely
    with pytest.raises(ConflictError):
        orch.assign_task(ui_task["id"], TaskAssignRequest(agent_id=agent_fe.id), admin["id"])

    # Recommendation prefers `be` agent cleanly
    rec = orch.recommend_task_assignment(api_task["id"], admin["id"])
    assert rec["recommended_agent"]["agent_id"] == agent_be.id
    assert "python_backend" in rec["recommended_agent"]["matched_capabilities"]

    # Assign `api` to `agent_be`; assignment does NOT grant file ownership
    orch.assign_task(
        api_task["id"],
        TaskAssignRequest(agent_id=agent_be.id, mode=AssignmentMode.RECOMMENDED),
        admin["id"],
    )
    assert core.list_claims(proj.id, human_id=admin["id"]).claims == []

    # Idempotent progress updates & start
    orch.report_task_progress(
        api_task["id"],
        TaskProgressCreate(
            agent_id=agent_be.id,
            event_kind="started",
            summary="Starting auth API",
            idempotency_key="start-1",
        ),
        ma["id"],
    )
    orch.report_task_progress(
        api_task["id"],
        TaskProgressCreate(
            agent_id=agent_be.id,
            event_kind="started",
            summary="Duplicate retry",
            idempotency_key="start-1",
        ),
        ma["id"],
    )
    assert len(orch.get_task(api_task["id"], ma["id"])["progress_events"]) == 1

    # Submit for review using safe allowlisted custom check profile and complete
    checkout = tmp_path / "checkout"
    (checkout / "backend").mkdir(parents=True)
    (checkout / "backend" / "routes.py").write_text("x = 1\n", encoding="utf-8")
    submitted = orch.submit_task_for_review(
        api_task["id"],
        TaskReviewSubmitRequest(
            agent_id=agent_be.id,
            summary="Auth routes complete",
            validation_commands=["compileall"],
        ),
        ma["id"],
        checkout_root=checkout,
    )
    assert submitted["status"] == TaskStatus.REVIEW.value
    assert submitted["latest_validation"]["passed"] is True

    orch.decide_task_review(
        api_task["id"],
        TaskReviewDecisionRequest(approved=True, note="Ship it"),
        admin["id"],
    )

    # Downstream `ui` automatically promoted to ready
    ready_after = orch.get_ready_tasks(proj.id, mb["id"], plan_id=plan["id"])
    assert [t["id"] for t in ready_after["ready_tasks"]] == [ui_task["id"]]

    # Measured metrics reflect real completed count & completion duration
    updated_prof = orch.get_agent_capability_profile(proj.id, agent_be.id, admin["id"])
    assert updated_prof["measured_metrics"]["historical_completed_tasks"] == 1
    assert updated_prof["measured_metrics"]["avg_task_completion_seconds"] is not None


def test_stalled_recovery_approvals_binding_and_validation_security(tmp_path: Path) -> None:
    clock = [datetime(2026, 12, 11, 12, 0, 0, tzinfo=timezone.utc)]
    env = _setup(tmp_path, clock)
    orch: OrchestrationService = env["orch"]
    core: CoreService = env["core"]
    admin, ma, mb = env["admin"], env["member_a"], env["member_b"]
    proj = env["project"]
    agent_be, agent_fe = env["agent_be"], env["agent_fe"]

    plan = orch.create_execution_plan(
        ExecutionPlanCreate(
            project_id=proj.id,
            goal="Backend route work",
            tasks=[
                TaskDraftSpec(
                    key="work",
                    title="Backend work",
                    description="Edit routes",
                    relevant_files=["backend/routes.py"],
                    risk_level=OrchestrationRiskLevel.HIGH,
                    lease_seconds=120,
                )
            ],
            request_approval=True,
        ),
        admin["id"],
    )
    orch.decide_approval(plan["pending_approval_id"], ApprovalDecisionRequest(approved=True), admin["id"])
    orch.activate_execution_plan(plan["id"], admin["id"])
    task_id = plan["tasks"][0]["id"]

    # Approval replay fails when attempted twice
    with pytest.raises(ConflictError):
        orch.activate_execution_plan(plan["id"], admin["id"], approval_id=plan["pending_approval_id"])

    orch.assign_task(task_id, TaskAssignRequest(agent_id=agent_be.id, lease_seconds=120), admin["id"])
    orch.report_task_progress(
        task_id,
        TaskProgressCreate(agent_id=agent_be.id, event_kind="started", summary="Working", lease_seconds=120),
        ma["id"],
    )
    # Agent BE acquires a real file claim with a longer valid lease
    core.claim(
        ClaimCreate(
            project_id=proj.id,
            agent_id=agent_be.id,
            paths=["backend/routes.py"],
            mode=ClaimMode.EXCLUSIVE,
            intent="Editing routes",
            lease_seconds=3600,
        ),
        ma["id"],
    )

    # Advance 40 seconds (within grace period): NOT stalled!
    clock[0] += timedelta(seconds=40)
    rec_early = orch.get_recovery_recommendations(proj.id, admin["id"], heartbeat_timeout_seconds=60, grace_period_seconds=30)
    assert rec_early["alerts"] == []

    # Advance past lease expiration: detected as lease_expired, valid file claim still intact
    clock[0] += timedelta(seconds=200)
    rec_expired = orch.get_recovery_recommendations(proj.id, admin["id"], heartbeat_timeout_seconds=60, grace_period_seconds=30)
    assert rec_expired["alerts"][0]["condition"] == "lease_expired"
    assert len(core.list_claims(proj.id, human_id=admin["id"]).claims) == 1

    # Destructive recovery without approval fails
    with pytest.raises(ConflictError):
        orch.execute_recovery_action(task_id, RecoveryActionRequest(action="release_to_ready"), admin["id"])

    # Approval bound to `plan.execute` cannot be misapplied to `task.recovery`
    wrong_appr = orch.create_approval_request(
        ApprovalCreateRequest(
            project_id=proj.id,
            action_type="task.reassign",
            resource_id=task_id,
            parameters={"task_id": task_id, "target_agent_id": agent_fe.id},
        ),
        admin["id"],
    )
    orch.decide_approval(wrong_appr["id"], ApprovalDecisionRequest(approved=True), admin["id"])
    with pytest.raises(ForbiddenError):
        orch.execute_recovery_action(
            task_id,
            RecoveryActionRequest(action="release_to_ready", approval_id=wrong_appr["id"]),
            admin["id"],
        )

    # Proper bound recovery approval succeeds, and valid file claim is preserved
    rel_appr = orch.create_approval_request(
        ApprovalCreateRequest(
            project_id=proj.id,
            action_type="task.recovery",
            resource_id=task_id,
            parameters={"task_id": task_id, "action": "release_to_ready"},
        ),
        admin["id"],
    )
    orch.decide_approval(rel_appr["id"], ApprovalDecisionRequest(approved=True), admin["id"])
    recovered = orch.execute_recovery_action(
        task_id,
        RecoveryActionRequest(action="release_to_ready", approval_id=rel_appr["id"], reason="Lease expired"),
        admin["id"],
    )
    assert recovered["status"] == TaskStatus.READY.value
    assert len(core.list_claims(proj.id, human_id=admin["id"]).claims) == 1

    # Sandboxed validation blocks unknown/injected command names
    blocked = orch.run_task_validation(
        task_id,
        ValidationRunRequest(command_names=["rm -rf /; echo pwned"]),
        admin["id"],
        checkout_root=tmp_path,
    )
    assert blocked["passed"] is False
    assert blocked["runs"][0]["status"] == "blocked"


def _sqlite_assign_worker(db_path: str, task_id: str, agent_id: str, human_id: str, barrier, queue) -> None:
    repo = SQLiteRepository(db_path)
    try:
        orch = OrchestrationService(repo)
        barrier.wait(timeout=15)
        try:
            task = orch.assign_task(task_id, TaskAssignRequest(agent_id=agent_id, mode=AssignmentMode.MANUAL), human_id)
            queue.put((agent_id, "assigned", task["assigned_agent_id"]))
        except ConflictError:
            queue.put((agent_id, "conflict", None))
    finally:
        repo.close()


def test_orchestration_sqlite_multiprocess_assignment_race(tmp_path: Path) -> None:
    import multiprocessing

    db_path = str(tmp_path / "mp_assign.db")
    repo = SQLiteRepository(db_path)
    try:
        core = CoreService(repo)
        orch = OrchestrationService(repo, core_service=core)
        admin, _, proj = core.initialize("mp-orch", "Admin")
        agents = [
            core.register_agent(AgentCreate(project_id=proj.id, tool="codex", label=f"w{i}"), admin["id"])
            for i in range(6)
        ]
        plan = orch.create_execution_plan(
            ExecutionPlanCreate(
                project_id=proj.id,
                goal="Single hot task",
                tasks=[TaskDraftSpec(key="hot", title="Hot Task", description="Contested single task")],
                request_approval=True,
            ),
            admin["id"],
        )
        orch.decide_approval(plan["pending_approval_id"], ApprovalDecisionRequest(approved=True), admin["id"])
        orch.activate_execution_plan(plan["id"], admin["id"])
        task_id = plan["tasks"][0]["id"]
    finally:
        repo.close()

    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(len(agents))
    queue = ctx.Queue()
    procs = [
        ctx.Process(target=_sqlite_assign_worker, args=(db_path, task_id, a.id, admin["id"], barrier, queue))
        for a in agents
    ]
    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=30)
        assert p.exitcode == 0

    outcomes = [queue.get(timeout=5) for _ in agents]
    assigned = [o for o in outcomes if o[1] == "assigned"]
    conflicts = [o for o in outcomes if o[1] == "conflict"]
    assert len(assigned) == 1
    assert len(conflicts) == len(agents) - 1


def test_orchestration_security_isolation_impersonation_and_bounds(tmp_path: Path, monkeypatch) -> None:
    from fastapi.testclient import TestClient
    from server.main import create_app
    from server.orchestration.validation import run_allowlisted_validation

    db_path = str(tmp_path / "sec_orch.db")
    app = create_app(db_path)
    core: CoreService = app.state.service
    orch: OrchestrationService = app.state.orchestration_service
    admin, admin_token, proj = core.initialize("sec-proj", "Sec Admin")
    ma, token_a = core.create_human("Member A", created_by=admin["id"])
    mb, token_b = core.create_human("Member B", created_by=admin["id"])
    outsider, token_out = core.create_human("Outsider", created_by=admin["id"])
    core.add_project_member(proj.id, ma["id"], admin["id"])
    core.add_project_member(proj.id, mb["id"], admin["id"])
    agent_a = core.register_agent(AgentCreate(project_id=proj.id, tool="codex", label="a"), ma["id"])
    agent_b = core.register_agent(AgentCreate(project_id=proj.id, tool="codex", label="b"), mb["id"])

    client = TestClient(app)
    h_admin = {"Authorization": f"Bearer {admin_token}"}
    h_a = {"Authorization": f"Bearer {token_a}"}
    h_out = {"Authorization": f"Bearer {token_out}"}

    # Oversized task list rejected (>50 tasks)
    oversized = [{"key": f"t{i}", "title": f"Task {i}", "description": "x"} for i in range(51)]
    assert (
        client.post(
            "/orchestration/plans",
            headers=h_admin,
            json={"project_id": proj.id, "goal": "Too many", "tasks": oversized},
        ).status_code
        == 422
    )

    plan_resp = client.post(
        "/orchestration/plans",
        headers=h_a,
        json={
            "project_id": proj.id,
            "goal": "Implement backend routes and tests",
            "tasks": [
                {"key": "t1", "title": "Task 1", "description": "Backend"},
                {"key": "t2", "title": "Task 2", "description": "Tests"},
            ],
            "request_approval": True,
        },
    )
    assert plan_resp.status_code == 201
    plan = plan_resp.json()
    approval_id = plan["pending_approval_id"]
    t1, t2 = plan["tasks"][0]["id"], plan["tasks"][1]["id"]

    # Unauthenticated and outsider cross-project isolation
    assert client.get(f"/orchestration/plans?project_id={proj.id}").status_code == 401
    assert client.get(f"/orchestration/plans?project_id={proj.id}", headers=h_out).status_code == 403
    assert client.get(f"/orchestration/tasks/{t1}", headers=h_out).status_code == 403
    assert client.get(f"/orchestration/risks?project_id={proj.id}", headers=h_out).status_code == 403

    # Non-admin member cannot approve or activate plan
    assert (
        client.post(
            f"/orchestration/approvals/{approval_id}/decide",
            headers=h_a,
            json={"approved": True, "note": "Self approve"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/orchestration/plans/{plan['id']}/activate",
            headers=h_a,
            params={"approval_id": approval_id},
        ).status_code
        == 403
    )

    # Admin approves and activates, then pauses/resumes
    assert (
        client.post(
            f"/orchestration/approvals/{approval_id}/decide",
            headers=h_admin,
            json={"approved": True, "note": "Approved"},
        ).status_code
        == 200
    )
    assert client.post(f"/orchestration/plans/{plan['id']}/activate", headers=h_admin).status_code == 200
    assert client.post(f"/orchestration/plans/{plan['id']}/pause", headers=h_admin).status_code == 200
    assert (
        client.post(
            f"/orchestration/tasks/{t1}/assign",
            headers=h_admin,
            json={"agent_id": agent_a.id},
        ).status_code
        == 409
    )
    assert client.post(f"/orchestration/plans/{plan['id']}/resume", headers=h_admin).status_code == 200

    # Workload cap enforcement (max_concurrent_tasks=1)
    assert (
        client.put(
            f"/orchestration/agents/{agent_a.id}/capabilities",
            headers=h_a,
            json={"project_id": proj.id, "declared_skills": ["python_backend"], "max_concurrent_tasks": 1},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/orchestration/tasks/{t1}/assign",
            headers=h_admin,
            json={"agent_id": agent_a.id},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/orchestration/tasks/{t2}/assign",
            headers=h_admin,
            json={"agent_id": agent_a.id},
        ).status_code
        == 409
    )

    # Agent impersonation blocked: member A cannot report progress or submit review as agent_b
    assert (
        client.post(
            f"/orchestration/tasks/{t1}/progress",
            headers=h_a,
            json={"agent_id": agent_b.id, "event_kind": "progress_update", "summary": "Spoofed"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/orchestration/tasks/{t1}/submit-review",
            headers=h_a,
            json={"agent_id": agent_b.id, "summary": "Spoofed review"},
        ).status_code
        == 403
    )

    # Secret stripping & output redaction inside allowlisted validation sandbox
    monkeypatch.setenv("AGENTVCS_TOKEN", "avcs_super_secret_token_value")
    env_check = run_allowlisted_validation(
        "probe_env",
        tmp_path,
        profiles={
            "probe_env": {
                "argv": [
                    sys.executable,
                    "-c",
                    "import os; print('ENV=' + os.environ.get('AGENTVCS_TOKEN', 'MISSING')); print('Bearer abcdef12345')",
                ],
                "subdir": ".",
                "timeout_seconds": 15,
            }
        },
    )
    assert env_check["status"] == "passed"
    assert "ENV=MISSING" in env_check["output_excerpt"]
    assert "avcs_super_secret_token_value" not in env_check["output_excerpt"]
    assert "abcdef12345" not in env_check["output_excerpt"]
    assert "[REDACTED]" in env_check["output_excerpt"]

    # Approval expiry check using short-lived approval + manual clock advance on service
    expiring = orch.create_approval_request(
        ApprovalCreateRequest(
            project_id=proj.id,
            action_type="task.reassign",
            resource_id=t1,
            parameters={"task_id": t1, "target_agent_id": agent_b.id},
            expires_in_seconds=60,
        ),
        admin["id"],
    )
    orch.decide_approval(expiring["id"], ApprovalDecisionRequest(approved=True), admin["id"])
    with orch.repository.transaction(immediate=True) as conn:
        conn.execute(
            "UPDATE approval_requests SET expires_at = ? WHERE id = ?",
            ((datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat(), expiring["id"]),
        )
    with pytest.raises(ConflictError, match="expired"):
        orch.assign_task(
            t1,
            TaskAssignRequest(agent_id=agent_b.id, approval_id=expiring["id"]),
            admin["id"],
        )

