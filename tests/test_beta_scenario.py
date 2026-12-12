"""Tests for the reproducible external beta test scenario and task ordering fixes."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from demo.beta_scenario import run_beta_scenario_async
from server.models.schemas import AgentCreate, ContractCreate, ContractKind
from server.orchestration.schemas import ApprovalDecisionRequest, ExecutionPlanCreate, TaskAssignRequest, TaskDraftSpec
from server.orchestration.service import OrchestrationService
from server.services.core import ConflictError, CoreService
from server.storage.sqlite_repo import SQLiteRepository


def test_execution_plan_orders_ready_tasks_first_and_exposes_task_key(tmp_path: Path) -> None:
    repo = SQLiteRepository(str(tmp_path / "ordering.db"))
    try:
        core = CoreService(repo)
        orch = OrchestrationService(repo, core_service=core)
        admin, _, project = core.initialize("ordering-proj", "Admin")
        agent = core.register_agent(AgentCreate(project_id=project.id, tool="codex", label="worker"), admin["id"])

        # Deliberately pass the dependent task FIRST and omit custom priorities so old UUID tie-breaks would fail.
        plan = orch.create_execution_plan(
            ExecutionPlanCreate(
                project_id=project.id,
                goal="Verify deterministic wave/readiness ordering",
                config={"owner": "beta"},
                tasks=[
                    TaskDraftSpec(
                        key="downstream_fe",
                        title="AAA Frontend consumer",
                        description="Depends on backend",
                        depends_on=["upstream_be"],
                    ),
                    TaskDraftSpec(
                        key="upstream_be",
                        title="ZZZ Backend producer",
                        description="Root wave 0 task",
                    ),
                ],
                request_approval=True,
            ),
            admin["id"],
        )

        # Internal _task_meta must never leak into public plan config
        assert plan["config"] == {"owner": "beta"}
        # Even before activation, wave-0 root task sorts ahead of downstream wave-1 task
        assert [t["task_key"] for t in plan["tasks"]] == ["upstream_be", "downstream_fe"]
        assert all(t["assignable"] is False for t in plan["tasks"])
        assert plan["ready_task_ids"] == []

        orch.decide_approval(plan["pending_approval_id"], ApprovalDecisionRequest(approved=True), admin["id"])
        active = orch.activate_execution_plan(plan["id"], admin["id"])

        assert active["tasks"][0]["task_key"] == "upstream_be"
        assert active["tasks"][0]["status"] == "ready"
        assert active["tasks"][0]["assignable"] is True
        assert active["tasks"][0]["wave_index"] == 0
        assert active["tasks"][1]["task_key"] == "downstream_fe"
        assert active["tasks"][1]["status"] == "proposed"
        assert active["tasks"][1]["assignable"] is False
        assert active["tasks"][1]["wave_index"] == 1
        assert active["ready_task_ids"] == [active["tasks"][0]["id"]]

        # Premature assignment on proposed dependent task fails with clear dependency context
        with pytest.raises(ConflictError, match="incomplete dependencies"):
            orch.assign_task(active["tasks"][1]["id"], TaskAssignRequest(agent_id=agent.id), admin["id"])
    finally:
        repo.close()


def test_interface_change_inbox_requires_active_claim_while_ledger_remains_readable(tmp_path: Path) -> None:
    repo = SQLiteRepository(str(tmp_path / "inbox_scope.db"))
    try:
        core = CoreService(repo)
        admin, _, project = core.initialize("inbox-proj", "Admin")
        h_a, _ = core.create_human("Human A", created_by=admin["id"])
        h_b, _ = core.create_human("Human B", created_by=admin["id"])
        core.add_project_member(project.id, h_a["id"], admin["id"])
        core.add_project_member(project.id, h_b["id"], admin["id"])
        agent_a = core.register_agent(AgentCreate(project_id=project.id, tool="codex", label="a"), h_a["id"])
        agent_b = core.register_agent(AgentCreate(project_id=project.id, tool="codex", label="b"), h_b["id"])

        core.declare_interface_change(
            ContractCreate(
                project_id=project.id,
                agent_id=agent_a.id,
                target="GET /api/v1/items",
                kind=ContractKind.ROUTE,
                before="[]",
                after="{items: []}",
                expected_impact="Notify only active-claim holders",
            ),
            h_a["id"],
        )

        # Agent B holds no active claims -> 0 inbox notices, but contract is visible on the ledger
        assert core.list_inbox(project.id, agent_b.id, h_b["id"], unread_only=False) == []
        ledger = core.get_ledger(project.id, agent_b.id, h_b["id"])
        assert any(c["target"] == "GET /api/v1/items" for c in ledger["contracts"])
    finally:
        repo.close()


def test_reproducible_beta_scenario() -> None:
    report = asyncio.run(run_beta_scenario_async())
    assert report["ok"] is True, report
    assert report["first_task_ready_on_activate"] is True
    assert report["shared_claims_granted"] is True
    assert report["exclusive_file_contested"] is True
    assert report["parent_dir_contested"] is True
    assert report["git_verify_blocked_conflict"] is True
    assert report["dependent_task_blocked"] is True
    assert report["idle_agent_inbox_empty"] is True
    assert report["idle_agent_sees_contract_in_ledger"] is True
    assert report["contract_notice_received"] is True
    assert report["recovered_to_ready"] is True
    assert report["approval_replay_blocked"] is True
    assert report["released_and_reclaimed"] is True
    assert report["active_claims_after_cleanup"] == 0
    assert report["tokens_leaked_in_server_logs"] is False
