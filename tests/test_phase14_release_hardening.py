"""Phase 14 security, reliability, pool exhaustion, and recovery regression tests."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import threading
import time

from urllib.parse import urlsplit
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from cli.client import LedgerClient
from server.config import database_diagnostics, load_and_validate_config
from server.main import create_app
from server.models.schemas import AgentCreate, ClaimCreate
from server.observability import check_readiness
from server.orchestration.schemas import (
    ApprovalDecisionRequest,
    ExecutionPlanCreate,
    RecoveryActionRequest,
    TaskAssignRequest,
    TaskDraftSpec,
    TaskProgressCreate,
)
from server.storage.backup import create_sqlite_backup, restore_sqlite_backup, verify_sqlite_backup
from server.storage.postgres_repo import PostgresRepository


def test_lifespan_closes_repository_on_shutdown(tmp_path: Path) -> None:
    db_path = tmp_path / "lifespan.db"
    application = create_app(str(db_path))
    closed = {"called": False}
    original_close = application.state.repository.close

    def tracked_close() -> None:
        closed["called"] = True
        original_close()

    application.state.repository.close = tracked_close  # type: ignore[method-assign]
    with TestClient(application) as client:
        assert client.get("/readyz").status_code == 200
        assert closed["called"] is False
    assert closed["called"] is True


def test_readiness_handles_postgresql_dialect_and_uninitialized_schema() -> None:
    class FakeCursor:
        def __init__(self, row):
            self._row = row

        def fetchone(self):
            return self._row

    class FakeConnection:
        def __init__(self, regclass_value: str | None, fail: Exception | None = None):
            self.regclass_value = regclass_value
            self.fail = fail
            self.queries: list[str] = []

        def execute(self, sql: str):
            self.queries.append(sql)
            if self.fail is not None and "to_regclass" in sql:
                raise self.fail
            if "SELECT 1" in sql:
                return FakeCursor((1,))
            if "to_regclass" in sql:
                assert "sqlite_master" not in sql
                return FakeCursor({"table_name": self.regclass_value})
            raise AssertionError(f"Unexpected readiness query: {sql}")

    class FakePostgresRepo:
        dialect = "postgresql"

        def __init__(self, regclass_value: str | None, fail: Exception | None = None):
            self._conn = FakeConnection(regclass_value, fail=fail)

        @contextmanager
        def read(self):
            yield self._conn

    ready, payload = check_readiness(FakePostgresRepo("schema_migrations"))  # type: ignore[arg-type]
    assert ready is True
    assert payload == {"status": "ready", "database": "ok"}

    ready_uninit, payload_uninit = check_readiness(FakePostgresRepo(None))  # type: ignore[arg-type]
    assert ready_uninit is False
    assert payload_uninit == {"status": "not_ready", "database": "uninitialized"}

    ready_err, payload_err = check_readiness(
        FakePostgresRepo("schema_migrations", fail=RuntimeError("pool timeout"))  # type: ignore[arg-type]
    )
    assert ready_err is False
    assert payload_err == {"status": "not_ready", "database": "unavailable"}


def test_backup_and_restore_rejects_symlinks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "source.db"
    app = create_app(str(db_path))
    app.state.service.initialize("symlink-check", "Admin")
    app.state.repository.close()

    backup = create_sqlite_backup(db_path, tmp_path / "backups")
    backup_file = Path(backup["backup_path"])

    fake_symlink = tmp_path / "evil_link.db"
    original_is_symlink = Path.is_symlink

    def patched_is_symlink(self: Path) -> bool:
        if self == fake_symlink:
            return True
        return original_is_symlink(self)

    monkeypatch.setattr(Path, "is_symlink", patched_is_symlink)

    with pytest.raises(ValueError, match="symbolic link"):
        verify_sqlite_backup(fake_symlink)
    with pytest.raises(ValueError, match="symbolic link"):
        create_sqlite_backup(fake_symlink, tmp_path / "backups")
    with pytest.raises(ValueError, match="symbolic link"):
        restore_sqlite_backup(backup_file, fake_symlink, force=True)


def test_security_and_interrupted_orchestration_recovery_matrix(tmp_path: Path) -> None:
    db_path = tmp_path / "matrix.db"
    app = create_app(str(db_path))
    core = app.state.service
    orch = app.state.orchestration_service

    now_holder = {"now": datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)}
    core.clock = lambda: now_holder["now"]
    orch.clock = lambda: now_holder["now"]

    admin, admin_token, project = core.initialize("phase14-matrix", "LeadAdmin")
    member, member_token = core.create_human("DevUser")
    core.add_project_member(project.id, member["id"], admin["id"])
    backend_agent = core.register_agent(AgentCreate(project_id=project.id, tool="codex", label="be"), admin["id"])
    member_agent = core.register_agent(AgentCreate(project_id=project.id, tool="codex", label="fe"), member["id"])

    # Create active claim + pending orchestration plan
    claim = core.claim(
        ClaimCreate(project_id=project.id, agent_id=member_agent.id, paths=["frontend/app.tsx"], intent="work"),
        member["id"],
    )
    assert claim.status == "granted" and claim.claim_id is not None

    plan_res = orch.create_execution_plan(
        ExecutionPlanCreate(
            project_id=project.id,
            goal="Implement feature with backend API and frontend UI",
            tasks=[
                TaskDraftSpec(
                    key="be_api",
                    title="Backend API",
                    description="Create API route",
                    required_capabilities=["python_backend"],
                    relevant_files=["backend/api.py"],
                ),
            ],
        ),
        admin["id"],
    )
    plan_id = plan_res["id"]
    approval_id = plan_res["pending_approval_id"]
    orch.decide_approval(
        approval_id,
        ApprovalDecisionRequest(approved=True, note="safe to launch"),
        admin["id"],
    )
    orch.activate_execution_plan(plan_id, admin["id"], approval_id=approval_id)
    task_id = plan_res["tasks"][0]["id"]

    # Assign with short lease, send idempotent progress twice, simulate crash/restart
    orch.assign_task(
        task_id,
        TaskAssignRequest(agent_id=backend_agent.id, lease_seconds=60),
        admin["id"],
    )
    p1 = orch.report_task_progress(
        task_id,
        TaskProgressCreate(agent_id=backend_agent.id, event_kind="progress_update", summary="halfway", idempotency_key="k-1"),
        admin["id"],
    )
    p2 = orch.report_task_progress(
        task_id,
        TaskProgressCreate(agent_id=backend_agent.id, event_kind="progress_update", summary="halfway", idempotency_key="k-1"),
        admin["id"],
    )
    assert p1["id"] == p2["id"] == task_id
    with app.state.repository.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM task_progress_events WHERE task_id = ?", (task_id,)).fetchone()[0] == 1

    # Simulate server restart while plan & tasks are mid-execution
    app.state.repository.close()
    restarted_app = create_app(str(db_path))
    now_holder["now"] = now_holder["now"] + timedelta(seconds=120)
    restarted_app.state.service.clock = lambda: now_holder["now"]
    restarted_app.state.orchestration_service.clock = lambda: now_holder["now"]

    with TestClient(restarted_app) as client:
        # Approval replay must be rejected (409)
        replay = client.post(
            f"/orchestration/plans/{plan_id}/activate",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"approval_id": approval_id},
        )
        assert replay.status_code == 409

        # Metrics strictly admin-only
        assert client.get("/metrics", headers={"Authorization": f"Bearer {member_token}"}).status_code == 403
        assert client.get("/metrics", headers={"Authorization": f"Bearer {admin_token}"}).status_code == 200

        # Non-admin member still isolated from admin rotation / other human's agent
        assert (
            client.post(
                f"/orchestration/tasks/{task_id}/progress",
                headers={"Authorization": f"Bearer {member_token}"},
                json={"agent_id": backend_agent.id, "event_kind": "heartbeat", "summary": "spoof"},
            ).status_code
            == 403
        )

        # Stalled recovery detects expired task lease and recovers without destroying active claim
        rec = client.get(
            f"/orchestration/recovery?project_id={project.id}",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert rec.status_code == 200
        assert len(rec.json()["alerts"]) == 1
        assert rec.json()["alerts"][0]["condition"] == "lease_expired"

        # Unapproved destructive recovery rejected (409)
        unapproved_rec = client.post(
            f"/orchestration/tasks/{task_id}/recover",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"action": "release_to_ready", "reason": "recover interrupted task"},
        )
        assert unapproved_rec.status_code == 409

        # Create + approve bound task.recovery approval; parameter tampering must return 403
        rec_appr = client.post(
            "/orchestration/approvals",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={
                "project_id": project.id,
                "action_type": "task.recovery",
                "resource_id": task_id,
                "parameters": {"task_id": task_id, "action": "release_to_ready"},
            },
        )
        assert rec_appr.status_code == 201
        rec_appr_id = rec_appr.json()["id"]
        assert (
            client.post(
                f"/orchestration/approvals/{rec_appr_id}/decide",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"approved": True, "note": "approved release_to_ready"},
            ).status_code
            == 200
        )

        tampered_rec = client.post(
            f"/orchestration/tasks/{task_id}/recover",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={
                "action": "reassign",
                "target_agent_id": member_agent.id,
                "approval_id": rec_appr_id,
                "reason": "tampered action",
            },
        )
        assert tampered_rec.status_code == 403

        applied_resp = client.post(
            f"/orchestration/tasks/{task_id}/recover",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={
                "action": "release_to_ready",
                "approval_id": rec_appr_id,
                "reason": "recover interrupted task",
            },
        )
        assert applied_resp.status_code == 200
        assert applied_resp.json()["status"] == "ready"
        active_claims = restarted_app.state.service.list_claims(project.id, human_id=member["id"]).claims
        assert len(active_claims) == 1 and active_claims[0].id == claim.claim_id

        # Token rotation invalidates old member token immediately
        rot = client.post(
            f"/humans/{member['id']}/tokens/rotate",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={"label": "p14-rot", "reason": "rotation check"},
        )
        assert rot.status_code == 200
        assert client.get("/auth/me", headers={"Authorization": f"Bearer {member_token}"}).status_code == 401
        new_member_token = rot.json()["token"]
        assert client.get("/auth/me", headers={"Authorization": f"Bearer {new_member_token}"}).status_code == 200


@pytest.mark.skipif(
    not os.environ.get("AGENTVCS_TEST_POSTGRES_URL"),
    reason="Set AGENTVCS_TEST_POSTGRES_URL to run live PostgreSQL integration tests",
)
def test_live_postgres_readiness_diagnostics_and_pool_exhaustion(monkeypatch: pytest.MonkeyPatch) -> None:
    dsn = os.environ["AGENTVCS_TEST_POSTGRES_URL"]
    monkeypatch.delenv("AGENTVCS_DATABASE_PATH", raising=False)
    monkeypatch.setenv("AGENTVCS_DATABASE_URL", dsn)
    monkeypatch.setenv("AGENTVCS_DB_POOL_MIN_SIZE", "1")
    monkeypatch.setenv("AGENTVCS_DB_POOL_MAX_SIZE", "1")
    monkeypatch.setenv("AGENTVCS_DB_POOL_TIMEOUT", "0.3")

    app = create_app(dsn)
    assert isinstance(app.state.repository, PostgresRepository)
    with app.state.repository.transaction(immediate=True) as conn:
        conn.execute("TRUNCATE TABLE projects, humans, auth_audit_events RESTART IDENTITY CASCADE")
    admin, admin_token, project = app.state.service.initialize(f"pg-p14-{uuid4().hex[:8]}", "PgAdmin")

    diag = database_diagnostics()
    assert diag["backend"] == "postgresql"
    assert diag["postgres_driver_available"] is True
    assert diag["postgres_reachable"] is True
    assert "008_phase11_orchestration" in diag["applied_migrations"]
    dsn_password = urlsplit(dsn).password
    if dsn_password:
        assert dsn_password not in (diag["effective_database_path"] or "")

    with TestClient(app, raise_server_exceptions=False) as client:
        ready = client.get("/readyz")
        assert ready.status_code == 200
        assert ready.json() == {"status": "ready", "database": "ok"}

        # Hold the single pooled connection to force a fast PoolTimeout on concurrent access
        held = threading.Event()
        release = threading.Event()

        def hold_pool_connection() -> None:
            with app.state.repository.read():
                held.set()
                release.wait(timeout=3.0)

        holder = threading.Thread(target=hold_pool_connection, daemon=True)
        holder.start()
        assert held.wait(timeout=2.0)

        started = time.perf_counter()
        try:
            exhausted = client.get(
                f"/orchestration/plans?project_id={project.id}",
                headers={"Authorization": f"Bearer {admin_token}"},
            )
            elapsed = time.perf_counter() - started
        finally:
            release.set()
            holder.join(timeout=3.0)

        assert exhausted.status_code == 503
        assert exhausted.json()["detail"] == "Database temporarily unavailable"
        assert "correlation_id" in exhausted.json()
        assert elapsed < 3.0
        assert dsn not in exhausted.text
        assert admin_token not in exhausted.text

        # Pool recovers cleanly once connection returns
        recovered = client.get(
            f"/orchestration/plans?project_id={project.id}",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert recovered.status_code == 200
        assert client.get("/readyz").status_code == 200


def test_ledger_client_timeout_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENTVCS_HTTP_TIMEOUT", raising=False)
    default_client = LedgerClient("http://127.0.0.1:8000", "tok-test")
    try:
        assert default_client._client.timeout.read == 30.0
        assert default_client._client.timeout.connect == 5.0
    finally:
        default_client.close()

    monkeypatch.setenv("AGENTVCS_HTTP_TIMEOUT", "45.0")
    env_client = LedgerClient("http://127.0.0.1:8000", "tok-test")
    try:
        assert env_client._client.timeout.read == 45.0
    finally:
        env_client.close()


def test_runtime_config_dev_test_production_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "prod_cfg.db"
    monkeypatch.delenv("AGENTVCS_DATABASE_PATH", raising=False)
    monkeypatch.delenv("AGENTVCS_DATABASE_URL", raising=False)
    monkeypatch.delenv("AGENTVCS_DISABLE_DOCS", raising=False)
    monkeypatch.delenv("AGENTVCS_RATE_LIMIT_PER_MINUTE", raising=False)
    monkeypatch.delenv("AGENTVCS_ALLOWED_ORIGINS", raising=False)
    monkeypatch.delenv("AGENTVCS_GITHUB_WEBHOOK_SECRET", raising=False)

    monkeypatch.setenv("AGENTVCS_ENV", "invalid-env")
    with pytest.raises(ValueError, match="AGENTVCS_ENV"):
        load_and_validate_config(str(db_file))

    monkeypatch.setenv("AGENTVCS_ENV", "testing")
    test_cfg = load_and_validate_config(":memory:")
    assert test_cfg.log_level == "WARNING"
    assert test_cfg.disable_docs is False
    assert test_cfg.rate_limit_per_minute == 0

    monkeypatch.setenv("AGENTVCS_ENV", "production")
    with pytest.raises(ValueError, match=":memory:"):
        load_and_validate_config(":memory:")

    monkeypatch.setenv("AGENTVCS_DATABASE_URL", "postgresql://agentvcs:changeme@db:5432/agentvcs")
    with pytest.raises(ValueError, match="strong non-placeholder password"):
        load_and_validate_config()

    monkeypatch.setenv("AGENTVCS_DATABASE_URL", "postgresql://agentvcs:Str0ng_Pr0d_P4ss_2026!@db:5432/agentvcs")
    monkeypatch.setenv("AGENTVCS_ALLOWED_ORIGINS", "*")
    with pytest.raises(ValueError, match="wildcard"):
        load_and_validate_config()

    monkeypatch.setenv("AGENTVCS_ALLOWED_ORIGINS", "https://dash.example.com")
    monkeypatch.setenv("AGENTVCS_GITHUB_WEBHOOK_SECRET", "too-short")
    with pytest.raises(ValueError, match="16 characters"):
        load_and_validate_config()

    monkeypatch.setenv("AGENTVCS_GITHUB_WEBHOOK_SECRET", "a-very-strong-webhook-secret-value")
    prod_cfg = load_and_validate_config()
    assert prod_cfg.env == "production"
    assert prod_cfg.disable_docs is True
    assert prod_cfg.rate_limit_per_minute == 600
    assert prod_cfg.allowed_origins == ("https://dash.example.com",)


def test_rate_limiting_cors_and_backup_retention(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "rate.db"
    monkeypatch.setenv("AGENTVCS_ENV", "testing")
    monkeypatch.setenv("AGENTVCS_RATE_LIMIT_PER_MINUTE", "2")
    monkeypatch.setenv("AGENTVCS_ALLOWED_ORIGINS", "https://ui.example.com")

    app = create_app(str(db_file))
    admin, _token, _proj = app.state.service.initialize("rl-proj", "Admin")
    assert admin["is_admin"] == 1

    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/readyz").status_code == 200
        # Requests within limit succeed and carry explicit CORS origin
        r1 = client.get("/auth/me", headers={"Origin": "https://ui.example.com"})
        r2 = client.get("/auth/me", headers={"Origin": "https://ui.example.com"})
        assert r1.status_code == 401
        assert r2.status_code == 401
        assert r1.headers.get("access-control-allow-origin") == "https://ui.example.com"
        # 3rd request hits 429; /healthz & /readyz remain unthrottled
        r3 = client.get("/auth/me")
        assert r3.status_code == 429
        assert r3.headers.get("retry-after") is not None
        assert r3.json()["detail"] == "Rate limit exceeded"
        assert client.get("/healthz").status_code == 200
        assert client.get("/readyz").status_code == 200

    # Migration idempotency check
    app2 = create_app(str(db_file))
    app2.state.repository.initialize()
    app2.state.repository.close()

    # Backup retention keep>=1 enforcement and safe pruning
    backup_dir = tmp_path / "backups"
    b1 = create_sqlite_backup(db_file, backup_dir / "agentvcs-backup-20261212T000001Z.db")
    b2 = create_sqlite_backup(db_file, backup_dir / "agentvcs-backup-20261212T000002Z.db")
    b3 = create_sqlite_backup(db_file, backup_dir / "agentvcs-backup-20261212T000003Z.db", keep=2)
    assert len(b3["pruned_backups"]) == 1
    assert Path(b1["backup_path"]).exists() is False
    assert Path(b2["backup_path"]).exists() is True
    assert Path(b3["backup_path"]).exists() is True
    with pytest.raises(ValueError, match="at least 1"):
        create_sqlite_backup(db_file, backup_dir / "agentvcs-backup-20261212T000004Z.db", keep=0)
