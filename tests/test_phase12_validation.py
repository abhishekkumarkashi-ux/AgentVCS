"""Automated regression tests for Phase 12 validation experiments and discovered fixes."""

from __future__ import annotations

from pathlib import Path

from demo.phase12_experiments import (
    check_client_integrations,
    run_failure_and_recovery_experiments,
    run_security_and_dashboard_validation,
)
from server.models.schemas import AgentCreate
from server.orchestration.schemas import ApprovalDecisionRequest, ExecutionPlanCreate
from server.orchestration.service import OrchestrationService
from server.services.core import CoreService
from server.storage.sqlite_repo import SQLiteRepository


def test_phase12_all_ten_failure_recovery_scenarios_pass() -> None:
    results = run_failure_and_recovery_experiments()
    assert len(results) == 10
    for item in results:
        assert item["recovery_worked"] is True, f"Scenario failed: {item['scenario']} -> {item['actual']}"


def test_phase12_security_and_template_checks() -> None:
    sec = run_security_and_dashboard_validation(run_browser=False)["security_checks"]
    assert sec["all_passed"] is True
    assert sec["tokens_leaked_in_logs"] == []

    clients = check_client_integrations()
    assert all(clients["templates_valid"].values())


def test_list_execution_plans_includes_waves_metadata(tmp_path: Path) -> None:
    repo = SQLiteRepository(str(tmp_path / "waves.db"))
    try:
        core = CoreService(repo)
        orch = OrchestrationService(repo, core_service=core)
        admin, _, proj = core.initialize("waves-proj", "Admin")
        core.register_agent(AgentCreate(project_id=proj.id, tool="codex", label="dev"), admin["id"])
        plan = orch.create_execution_plan(
            ExecutionPlanCreate(
                project_id=proj.id,
                goal="Add a priority-based task management feature with backend API, frontend UI and tests.",
                request_approval=True,
                config={
                    "known_files": [
                        "backend/schemas.py",
                        "backend/routes.py",
                        "frontend/src/types/task.ts",
                        "frontend/src/api/client.js",
                    ]
                },
            ),
            admin["id"],
        )
        orch.decide_approval(plan["pending_approval_id"], ApprovalDecisionRequest(approved=True), admin["id"])
        orch.activate_execution_plan(plan["id"], admin["id"])

        listed = orch.list_execution_plans(proj.id, admin["id"])
        assert len(listed) == 1
        assert len(listed[0]["waves"]) >= 3
        detail = orch.get_execution_plan(plan["id"], admin["id"])
        assert len(listed[0]["waves"]) == len(detail["waves"])
    finally:
        repo.close()
