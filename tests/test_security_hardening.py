from fastapi.testclient import TestClient

from server.main import create_app
from server.models.schemas import AgentCreate, ClaimCreate, ProjectCreate


def test_security_headers_and_dashboard_csp(tmp_path):
    app = create_app(str(tmp_path / "sec.db"))
    with TestClient(app) as client:
        health = client.get("/healthz")
        assert health.status_code == 200
        assert health.headers["x-content-type-options"] == "nosniff"
        assert health.headers["x-frame-options"] == "DENY"
        assert health.headers["referrer-policy"] == "no-referrer"
        assert health.headers["cache-control"] == "no-store"

        dash = client.get("/dashboard")
        assert dash.status_code == 200
        assert "default-src 'self'" in dash.headers["content-security-policy"]
        assert "frame-ancestors 'none'" in dash.headers["content-security-policy"]


def test_disable_docs_toggle_hides_openapi(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTVCS_DISABLE_DOCS", "true")
    app = create_app(str(tmp_path / "nodocs.db"))
    with TestClient(app) as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404


def test_malformed_tokens_and_oserror_path_disclosure_protection(tmp_path, monkeypatch):
    app = create_app(str(tmp_path / "err.db"))
    service = app.state.service
    admin, admin_token, project = service.initialize("sec-proj", "Admin")

    with TestClient(app) as client:
        # Oversized or whitespace tokens are rejected early with 401
        assert client.get(
            "/auth/me",
            headers={"Authorization": f"Bearer {'a' * 600}"},
        ).status_code == 401
        assert client.get(
            "/auth/me",
            headers={"Authorization": "Bearer bad token\nline"},
        ).status_code == 401

        # OSError during repository access never leaks host filesystem path
        secret_root = str(tmp_path / "private_host_root_secret_dir")
        monkeypatch.setattr(
            "server.api.routes.repository_checkout_path",
            lambda _pid: (_ for _ in ()).throw(PermissionError(f"denied: {secret_root}")),
        )
        res = client.post(
            "/analysis",
            json={"project_id": project.id},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert res.status_code == 503
        assert secret_root not in res.text
        assert res.json()["detail"] == "configured checkout for this project could not be accessed"


def test_events_endpoint_sanitizes_url_credentials_and_enforces_isolation(tmp_path):
    app = create_app(str(tmp_path / "events.db"))
    service = app.state.service
    admin, admin_token, project = service.initialize("proj-a", "Admin")
    outsider, outsider_token = service.create_human("Outsider")
    agent = service.register_agent(
        AgentCreate(project_id=project.id, tool="codex", label="a1"),
        admin["id"],
    )
    service.claim(
        ClaimCreate(
            project_id=project.id,
            agent_id=agent.id,
            paths=["src/app.py"],
            intent="clone https://user:supersecret@example.com/repo.git",
        ),
        admin["id"],
    )

    with TestClient(app) as client:
        denied = client.get(
            "/events",
            params={"project_id": project.id},
            headers={"Authorization": f"Bearer {outsider_token}"},
        )
        assert denied.status_code == 403

        events = client.get(
            "/events",
            params={"project_id": project.id},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert events.status_code == 200
        assert "supersecret" not in events.text


def test_mcp_config_rejects_embedded_credentials_in_server_url():
    import pytest
    from agentvcs_mcp.config import MCPConfigError, load_config

    with pytest.raises(MCPConfigError, match="server_url"):
        load_config(
            environ={
                "AGENTVCS_TOKEN": "tok-123",
                "AGENTVCS_PROJECT_ID": "p_demo",
                "AGENTVCS_SERVER_URL": "https://user:secret@example.test",
            }
        )


def test_sqlite_db_file_permissions_restricted_on_posix(tmp_path):
    import os
    import stat
    from server.storage.sqlite_repo import SQLiteRepository

    db_file = tmp_path / "perm.db"
    SQLiteRepository(db_file)
    if os.name == "posix":
        mode = stat.S_IMODE(db_file.stat().st_mode)
        assert mode == 0o600
    else:
        assert db_file.exists()
