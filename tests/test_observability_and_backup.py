import json
import logging
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from agentvcs_mcp.config import MCPSettings
from agentvcs_mcp.server import diagnose_mcp
from cli.main import app
from server.main import create_app
from server.models.schemas import AgentCreate, ClaimCreate
from server.services.core import CoreService
from server.storage.backup import create_sqlite_backup, restore_sqlite_backup, verify_sqlite_backup


def test_readiness_correlation_ids_structured_logs_and_admin_metrics(tmp_path, caplog):
    db_path = tmp_path / "obs.db"
    application = create_app(str(db_path))
    service: CoreService = application.state.service
    admin, admin_token, project = service.initialize("obs-proj", "Admin")
    member, member_token = service.create_human("Member")
    service.add_project_member(project.id, member["id"], admin["id"])
    agent1 = service.register_agent(AgentCreate(project_id=project.id, tool="codex", label="a1"), admin["id"])
    agent2 = service.register_agent(AgentCreate(project_id=project.id, tool="claude_code", label="a2"), member["id"])
    service.claim(ClaimCreate(project_id=project.id, agent_id=agent1.id, paths=["src/a.py"], intent="first"), admin["id"])
    service.claim(ClaimCreate(project_id=project.id, agent_id=agent2.id, paths=["src/a.py"], intent="conflict"), member["id"])

    with TestClient(application) as client:
        ready = client.get("/readyz", headers={"X-Correlation-ID": "req-123"})
        assert ready.status_code == 200
        assert ready.json() == {"status": "ready", "database": "ok"}
        assert ready.headers["x-correlation-id"] == "req-123"

        # Metrics requires administrator privileges
        assert client.get("/metrics", headers={"Authorization": f"Bearer {member_token}"}).status_code == 403
        assert client.get("/metrics").status_code == 401
        assert client.get(
            "/auth/me",
            headers={"Authorization": f"Bearer {admin_token}", "X-AgentVCS-Client": "mcp"},
        ).status_code == 200

        metrics = client.get(
            "/metrics",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert metrics.status_code == 200
        body = metrics.json()
        assert body["database_available"] is True
        assert body["active_agents"] == 2
        assert body["active_claims"] == 1
        assert body["claim_conflicts_total"] == 1
        assert body["api_requests_total"] >= 3
        assert body["mcp_requests_total"] >= 1
        assert admin_token not in metrics.text
        assert str(db_path) not in metrics.text

        # Unhealthy SQLite returns 503 on /readyz without exposing path
        db_path.unlink()
        for sidecar in (Path(f"{db_path}-wal"), Path(f"{db_path}-shm")):
            sidecar.unlink(missing_ok=True)
        # Re-open on a missing path by pointing to a read-only missing table check
        with sqlite3.connect(db_path) as empty:
            empty.execute("CREATE TABLE dummy (x INT)")
        not_ready = client.get("/readyz")
        assert not_ready.status_code == 503
        assert not_ready.json() == {"status": "not_ready", "database": "uninitialized"}


def test_sqlite_backup_and_non_destructive_restore_preserves_state(tmp_path):
    prod_db = tmp_path / "prod.db"
    application = create_app(str(prod_db))
    service: CoreService = application.state.service
    admin, admin_token, project = service.initialize("backup-proj", "BackupAdmin")
    member, member_token = service.create_human("BackupUser")
    service.add_project_member(project.id, member["id"], admin["id"])
    agent = service.register_agent(AgentCreate(project_id=project.id, tool="codex", label="b1"), member["id"])
    claim = service.claim(
        ClaimCreate(project_id=project.id, agent_id=agent.id, paths=["src/api.py"], intent="backup test"),
        member["id"],
    )
    assert claim.claim_id is not None

    backup_dir = tmp_path / "backups"
    backup_info = create_sqlite_backup(prod_db, backup_dir)
    backup_file = Path(backup_info["backup_path"])
    assert backup_file.exists()
    assert backup_info["integrity_check"] == "ok"
    assert backup_info["record_counts"]["projects"] == 1
    assert backup_info["record_counts"]["claims"] == 1

    # Verify standalone backup check
    verified = verify_sqlite_backup(backup_file)
    assert verified["ok"] is True

    # Restore into an independent target DB (never overwriting prod_db)
    restored_db = tmp_path / "restored.db"
    restore_info = restore_sqlite_backup(backup_file, restored_db)
    assert restore_info["ok"] is True

    restored_app = create_app(str(restored_db))
    restored_service: CoreService = restored_app.state.service
    assert restored_service.authenticate(admin_token)["id"] == admin["id"]
    assert restored_service.authenticate(member_token)["id"] == member["id"]
    assert restored_service.list_claims(project.id, human_id=member["id"]).claims[0].id == claim.claim_id
    events = restored_service.list_events(project.id, since=0, human_id=admin["id"])
    assert any(ev.type == "claim.created" for ev in events)

    # CLI refuses to overwrite existing restored DB without --force
    runner = CliRunner()
    refused = runner.invoke(
        app,
        ["db", "restore", str(backup_file), "--database", str(restored_db), "--confirm"],
    )
    assert refused.exit_code != 0


def test_mcp_diagnostic_helper_reports_status_without_exposing_token(tmp_path):
    db_path = tmp_path / "mcp_diag.db"
    application = create_app(str(db_path))
    service: CoreService = application.state.service
    admin, admin_token, project = service.initialize("diag-proj", "Admin")

    with TestClient(application) as client:
        # Exercise diagnose_mcp via monkeypatched LedgerClient transport
        from unittest.mock import patch
        from cli.client import LedgerClient
        import httpx

        class ASGITransport(httpx.BaseTransport):
            def handle_request(self, request):
                resp = client.request(
                    request.method,
                    str(request.url.raw_path.decode()),
                    headers=dict(request.headers),
                    content=request.content,
                )
                return httpx.Response(resp.status_code, headers=resp.headers, content=resp.content)

        settings = MCPSettings(
            server_url="http://127.0.0.1:8000",
            project_id=project.id,
            tool="codex",
            label="diag-agent",
            token=admin_token,
        )
        orig_init = LedgerClient.__init__

        def patched_init(self, base_url=None, token=None, *, transport=None, client_tag="cli"):
            orig_init(self, base_url, token, transport=ASGITransport(), client_tag=client_tag)

        with patch.object(LedgerClient, "__init__", patched_init):
            report = diagnose_mcp(settings)
        assert report["ok"] is True
        assert report["server_readiness"]["status"] == "ready"
        assert report["authenticated_human"]["id"] == admin["id"]
        assert report["agent_session_id"].startswith("a_")
        assert admin_token not in json.dumps(report)


def test_cli_unified_doctor_reports_status_without_leaking_secrets(tmp_path, monkeypatch):
    db_path = tmp_path / "doctor.db"
    SQLiteRepository = __import__("server.storage.sqlite_repo", fromlist=["SQLiteRepository"]).SQLiteRepository
    CoreService(SQLiteRepository(db_path)).initialize("doc-proj", "Admin")
    monkeypatch.setenv("AGENTVCS_DATABASE_PATH", str(db_path))
    monkeypatch.delenv("AGENTVCS_DATABASE_URL", raising=False)
    monkeypatch.setenv("AGENTVCS_SERVER_URL", "http://127.0.0.1:59999")
    monkeypatch.setenv("AGENTVCS_TOKEN", "doctor-secret-token-never-print")

    runner = CliRunner()
    res = runner.invoke(app, ["doctor"])
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output)
    assert payload["ok"] is True
    assert payload["database"]["exists"] is True
    assert "doctor-secret-token-never-print" not in res.output
