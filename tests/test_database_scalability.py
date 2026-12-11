"""Tests for Stage 7 database scalability: SQLite WAL tuning, SQL translation, and PostgreSQL backend."""

from __future__ import annotations

import multiprocessing
import os
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from typer.testing import CliRunner

from cli.main import app as cli_app
from server.config import database_diagnostics, is_postgres_url, sanitize_url
from server.main import create_app
from server.models.schemas import AgentCreate, ClaimCreate, ClaimMode, ProjectCreate
from server.services.core import CoreService, DuplicateError
from server.storage.factory import create_repository
from server.storage.postgres_repo import HybridRow, PostgresRepository, translate_sqlite_sql_to_postgres
from server.storage.sqlite_repo import SQLiteRepository


def _sqlite_claim_worker(db_path: str, project_id: str, agent_id: str, human_id: str, barrier, queue) -> None:
    repo = SQLiteRepository(db_path)
    try:
        core = CoreService(repo)
        barrier.wait(timeout=15)
        result = core.claim(
            ClaimCreate(
                project_id=project_id,
                agent_id=agent_id,
                paths=["shared/target.py"],
                mode=ClaimMode.EXCLUSIVE,
                intent=f"race-{agent_id}",
                branch="main",
                lease_seconds=600,
            ),
            human_id,
        )
        queue.put((agent_id, result.status.value))
    finally:
        repo.close()


def _postgres_claim_worker(dsn: str, project_id: str, agent_id: str, human_id: str, barrier, queue) -> None:
    repo = create_repository(dsn)
    try:
        core = CoreService(repo)
        barrier.wait(timeout=20)
        result = core.claim(
            ClaimCreate(
                project_id=project_id,
                agent_id=agent_id,
                paths=["shared/pg_target.py"],
                mode=ClaimMode.EXCLUSIVE,
                intent=f"pg-race-{agent_id}",
                branch="main",
                lease_seconds=600,
            ),
            human_id,
        )
        queue.put((agent_id, result.status.value))
    finally:
        repo.close()


def test_translate_sqlite_sql_to_postgres_preserves_literals_and_adds_returning() -> None:
    sql_events, ret_events = translate_sqlite_sql_to_postgres(
        "INSERT INTO events (project_id, type, payload_json, ts) VALUES (?, 'why?', ?, ?)"
    )
    assert sql_events == (
        "INSERT INTO events (project_id, type, payload_json, ts) "
        "VALUES (%s, 'why?', %s, %s) RETURNING seq"
    )
    assert ret_events == "seq"

    sql_audit, ret_audit = translate_sqlite_sql_to_postgres(
        "INSERT INTO auth_audit_events (action, ts) VALUES (?, ?)"
    )
    assert ret_audit == "id"
    assert sql_audit.endswith("RETURNING id")

    sql_ignore, ret_ignore = translate_sqlite_sql_to_postgres(
        "INSERT OR IGNORE INTO project_members (project_id, human_id) VALUES (?, ?)"
    )
    assert ret_ignore is None
    assert sql_ignore == "INSERT INTO project_members (project_id, human_id) VALUES (%s, %s) ON CONFLICT DO NOTHING"

    sql_meta, _ = translate_sqlite_sql_to_postgres(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'human_tokens'"
    )
    assert "information_schema.tables" in sql_meta
    assert "table_name = 'human_tokens'" in sql_meta

    sql_rowid, _ = translate_sqlite_sql_to_postgres("SELECT rowid FROM notices WHERE id = ?")
    assert "SELECT ctid FROM notices WHERE id = %s" == sql_rowid


def test_hybrid_row_supports_named_and_positional_access() -> None:
    row = HybridRow({"id": "claim_1", "status": "active"})
    assert row["id"] == "claim_1"
    assert row[0] == "claim_1"
    assert row[1] == "active"
    assert dict(row) == {"id": "claim_1", "status": "active"}


def test_postgres_url_diagnostics_and_redaction(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    dsn = "postgresql://agentvcs_user:super-secret-password@db.internal:5432/agentvcs"
    assert is_postgres_url(dsn) is True
    assert sanitize_url(dsn) == "postgresql://db.internal:5432/agentvcs"

    monkeypatch.setenv("AGENTVCS_DATABASE_URL", dsn)
    monkeypatch.delenv("AGENTVCS_DATABASE_PATH", raising=False)
    diag = database_diagnostics()
    assert diag["backend"] == "postgresql"
    assert diag["effective_database_path"] == "postgresql://db.internal:5432/agentvcs"
    assert "super-secret-password" not in str(diag)
    assert diag["configuration_conflict"] is False

    conflict_path = tmp_path / "local.db"
    monkeypatch.setenv("AGENTVCS_DATABASE_PATH", str(conflict_path))
    conflict_diag = database_diagnostics()
    assert conflict_diag["backend"] == "sqlite"
    assert conflict_diag["configuration_conflict"] is True
    assert "super-secret-password" not in str(conflict_diag)


def test_cli_db_backup_and_restore_reject_postgres_targets(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    runner = CliRunner()
    monkeypatch.setenv("AGENTVCS_DATABASE_URL", "postgresql://user:pw@localhost:5432/agentvcs")
    monkeypatch.delenv("AGENTVCS_DATABASE_PATH", raising=False)

    backup_res = runner.invoke(cli_app, ["db", "backup"])
    assert backup_res.exit_code != 0
    assert "pg_dump" in backup_res.output

    dummy_backup = tmp_path / "dummy.db"
    dummy_backup.write_text("", encoding="utf-8")
    restore_res = runner.invoke(cli_app, ["db", "restore", str(dummy_backup), "--confirm"])
    assert restore_res.exit_code != 0
    assert "pg_restore" in restore_res.output


def test_sqlite_multiprocess_exclusive_claim_atomicity(tmp_path: Path) -> None:
    db_path = str(tmp_path / "multiprocess_claims.db")
    repo = SQLiteRepository(db_path)
    try:
        core = CoreService(repo)
        human, _, project = core.initialize("mp-sqlite", "Admin")
        agent_ids = [
            core.register_agent(AgentCreate(project_id=project.id, tool="codex", label=f"w{i}"), human["id"]).id
            for i in range(6)
        ]
    finally:
        repo.close()

    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(len(agent_ids))
    queue = ctx.Queue()
    procs = [
        ctx.Process(
            target=_sqlite_claim_worker,
            args=(db_path, project.id, aid, human["id"], barrier, queue),
        )
        for aid in agent_ids
    ]
    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=25)
        assert p.exitcode == 0

    results = [queue.get(timeout=5) for _ in agent_ids]
    granted = [status for _, status in results if status == "granted"]
    contested = [status for _, status in results if status == "contested"]
    assert len(granted) == 1
    assert len(contested) == len(agent_ids) - 1


@pytest.mark.skipif(
    not os.environ.get("AGENTVCS_TEST_POSTGRES_URL"),
    reason="Set AGENTVCS_TEST_POSTGRES_URL to run live PostgreSQL integration tests",
)
def test_postgres_live_core_api_and_multiprocess_claims() -> None:
    dsn = os.environ["AGENTVCS_TEST_POSTGRES_URL"]
    repo = create_repository(dsn)
    assert isinstance(repo, PostgresRepository)
    try:
        with repo.transaction(immediate=True) as conn:
            conn.execute("TRUNCATE TABLE projects, humans, auth_audit_events RESTART IDENTITY CASCADE")
    finally:
        repo.close()

    app = create_app(dsn)
    try:
        with TestClient(app) as client:
            core = app.state.service
            admin, admin_token, project = core.initialize("pg-live", "PG Admin")
            other_human, other_token = core.create_human("Other User", is_admin=False, created_by=admin["id"])
            isolated_project = core.create_project(
                ProjectCreate(name="isolated-pg", default_branch="main"),
                admin["id"],
            )
            core.add_project_member(isolated_project.id, other_human["id"], admin["id"])

            # Duplicate path policy should map psycopg IntegrityError -> DuplicateError.
            core.add_protected_path(project.id, "secrets/**")
            with pytest.raises(DuplicateError):
                core.add_protected_path(project.id, "secrets/**")

            health = client.get("/healthz")
            assert health.status_code == 200
            ready = client.get("/readyz")
            assert ready.status_code == 200
            assert ready.json()["status"] == "ready"

            headers_admin = {"Authorization": f"Bearer {admin_token}"}
            headers_other = {"Authorization": f"Bearer {other_token}"}

            # Cross-project isolation check.
            assert client.get(f"/claims?project_id={project.id}", headers=headers_other).status_code == 403
            assert client.get(f"/claims?project_id={isolated_project.id}", headers=headers_other).status_code == 200
            assert client.get("/metrics", headers=headers_admin).status_code == 200

            agent_ids = [
                core.register_agent(AgentCreate(project_id=project.id, tool="codex", label=f"pgw{i}"), admin["id"]).id
                for i in range(8)
            ]
    finally:
        app.state.repository.close()

    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(len(agent_ids))
    queue = ctx.Queue()
    procs = [
        ctx.Process(
            target=_postgres_claim_worker,
            args=(dsn, project.id, aid, admin["id"], barrier, queue),
        )
        for aid in agent_ids
    ]
    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=30)
        assert p.exitcode == 0

    results = [queue.get(timeout=5) for _ in agent_ids]
    granted = [status for _, status in results if status == "granted"]
    contested = [status for _, status in results if status == "contested"]
    assert len(granted) == 1
    assert len(contested) == len(agent_ids) - 1

    # Verify PostgreSQL migrations (001-007) and admin token recovery / auth lifecycle.
    pg_repo = create_repository(dsn)
    try:
        pg_core = CoreService(pg_repo)
        with pg_repo.read() as conn:
            versions = [
                row["version"]
                for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()
            ]
        assert "001_initial" in versions
        assert "007_phase7_tokens_and_audit" in versions
        recovered_admin, _, recovery_token, revoked_ids = pg_core.recover_admin_token(
            human_id=admin["id"],
            label="pg-recovery",
        )
        assert recovered_admin["id"] == admin["id"]
        assert revoked_ids
        assert pg_core.authenticate(admin_token) is None
        authed = pg_core.authenticate(recovery_token)
        assert authed is not None and authed["id"] == admin["id"]
    finally:
        pg_repo.close()


def _postgres_assign_worker(dsn: str, task_id: str, agent_id: str, human_id: str, barrier, queue) -> None:
    from server.orchestration.schemas import AssignmentMode, TaskAssignRequest
    from server.orchestration.service import OrchestrationService
    from server.services.core import ConflictError

    repo = create_repository(dsn)
    try:
        orch = OrchestrationService(repo)
        barrier.wait(timeout=20)
        try:
            task = orch.assign_task(task_id, TaskAssignRequest(agent_id=agent_id, mode=AssignmentMode.MANUAL), human_id)
            queue.put((agent_id, "assigned", task["assigned_agent_id"]))
        except ConflictError:
            queue.put((agent_id, "conflict", None))
    finally:
        repo.close()


@pytest.mark.skipif(
    not os.environ.get("AGENTVCS_TEST_POSTGRES_URL"),
    reason="Set AGENTVCS_TEST_POSTGRES_URL to run live PostgreSQL integration tests",
)
def test_orchestration_postgres_live_and_multiprocess_assignment(tmp_path: Path) -> None:
    from server.orchestration.schemas import (
        ApprovalDecisionRequest,
        ExecutionPlanCreate,
        TaskDraftSpec,
        TaskProgressCreate,
        TaskReviewDecisionRequest,
        TaskReviewSubmitRequest,
        TaskStatus,
    )
    from server.orchestration.service import OrchestrationService

    dsn = os.environ["AGENTVCS_TEST_POSTGRES_URL"]
    repo = create_repository(dsn)
    assert isinstance(repo, PostgresRepository)
    try:
        with repo.transaction(immediate=True) as conn:
            conn.execute("TRUNCATE TABLE projects, humans, auth_audit_events RESTART IDENTITY CASCADE")
        core = CoreService(repo)
        orch = OrchestrationService(repo, core_service=core)
        admin, _, project = core.initialize("pg-orch", "PG Admin")
        agents = [
            core.register_agent(AgentCreate(project_id=project.id, tool="codex", label=f"pgo{i}"), admin["id"])
            for i in range(6)
        ]
        with repo.read() as conn:
            versions = [
                row["version"]
                for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()
            ]
        assert "008_phase11_orchestration" in versions

        plan = orch.create_execution_plan(
            ExecutionPlanCreate(
                project_id=project.id,
                goal="Postgres concurrent assignment race",
                tasks=[TaskDraftSpec(key="pg_task", title="PG Hot Task", description="Shared work")],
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
        ctx.Process(target=_postgres_assign_worker, args=(dsn, task_id, a.id, admin["id"], barrier, queue))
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

    winner_id = assigned[0][0]
    pg_repo = create_repository(dsn)
    try:
        pg_orch = OrchestrationService(pg_repo)
        pg_orch.report_task_progress(
            task_id,
            TaskProgressCreate(agent_id=winner_id, event_kind="started", summary="PG winner running"),
            admin["id"],
        )
        (tmp_path / "ok.py").write_text("x = 1\n", encoding="utf-8")
        submitted = pg_orch.submit_task_for_review(
            task_id,
            TaskReviewSubmitRequest(agent_id=winner_id, summary="Done on PG", validation_commands=["compileall"]),
            admin["id"],
            checkout_root=tmp_path,
        )
        assert submitted["status"] == TaskStatus.REVIEW.value
        completed = pg_orch.decide_task_review(
            task_id,
            TaskReviewDecisionRequest(approved=True, note="Looks good on PG"),
            admin["id"],
        )
        assert completed["status"] == TaskStatus.COMPLETED.value
    finally:
        pg_repo.close()

