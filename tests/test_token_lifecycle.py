import hashlib
from pathlib import Path
import re
import sqlite3

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from cli.main import app
from server.main import create_app
from server.models.schemas import AgentCreate, ProjectCreate
from server.services.core import CoreService
from server.storage.sqlite_repo import SQLiteRepository


def test_migration_007_preserves_existing_humans_agents_and_tokens(tmp_path):
    database = tmp_path / "legacy.db"
    migrations_dir = Path(__file__).resolve().parents[1] / "server" / "storage" / "migrations"
    conn = sqlite3.connect(database)
    for migration in sorted(migrations_dir.glob("00[1-6]_*.sql")):
        conn.executescript(migration.read_text(encoding="utf-8"))
    raw_token = "legacy-existing-token-value-123456"
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    conn.execute(
        """INSERT INTO humans (id, name, token_hash, is_admin, created_at)
           VALUES ('h_legacy', 'Legacy Admin', ?, 1, '2026-12-09T00:00:00Z')""",
        (token_hash,),
    )
    conn.execute(
        """INSERT INTO projects (id, name, default_branch, created_at)
           VALUES ('p_legacy', 'Legacy Project', 'main', '2026-12-09T00:00:00Z')"""
    )
    conn.execute(
        """INSERT INTO project_members (project_id, human_id, granted_by, granted_at)
           VALUES ('p_legacy', 'h_legacy', 'h_legacy', '2026-12-09T00:00:00Z')"""
    )
    conn.execute(
        """INSERT INTO agents (id, project_id, human_id, tool, label, last_seen)
           VALUES ('a_legacy', 'p_legacy', 'h_legacy', 'codex', 'legacy', NULL)"""
    )
    conn.commit()
    conn.close()

    repo = SQLiteRepository(database)
    service = CoreService(repo)
    auth = service.authenticate(raw_token)
    assert auth is not None
    assert auth["id"] == "h_legacy"
    assert auth["is_admin"] == 1
    assert service.list_project_members("p_legacy", "h_legacy")[0].human_id == "h_legacy"


def test_token_creation_rotation_revocation_and_audit(tmp_path):
    database = tmp_path / "tokens.db"
    application = create_app(str(database))
    service: CoreService = application.state.service
    admin, admin_token, project = service.initialize("token-project", "Admin")
    human, initial_token = service.create_human("Asha")
    service.add_project_member(project.id, human["id"], admin["id"])

    with TestClient(application) as client:
        admin_headers = {"Authorization": f"Bearer {admin_token}"}
        # Non-admin cannot manage tokens
        forbidden = client.post(
            f"/humans/{human['id']}/tokens",
            json={"label": "extra"},
            headers={"Authorization": f"Bearer {initial_token}"},
        )
        assert forbidden.status_code == 403

        # List humans without exposing token hashes
        humans = client.get("/humans", headers=admin_headers)
        assert humans.status_code == 200
        assert len(humans.json()) == 2
        assert "token_hash" not in humans.text

        # Create additional token
        created = client.post(
            f"/humans/{human['id']}/tokens",
            json={"label": "ci-runner"},
            headers=admin_headers,
        )
        assert created.status_code == 201
        created_data = created.json()
        extra_token = created_data["token"]
        extra_token_id = created_data["id"]

        # Both initial and additional tokens authenticate
        assert client.get("/auth/me", headers={"Authorization": f"Bearer {initial_token}"}).status_code == 200
        assert client.get("/auth/me", headers={"Authorization": f"Bearer {extra_token}"}).status_code == 200

        # List tokens never leaks plaintext or hashes
        tokens_list = client.get(f"/humans/{human['id']}/tokens", headers=admin_headers)
        assert tokens_list.status_code == 200
        assert initial_token not in tokens_list.text
        assert extra_token not in tokens_list.text
        assert "token_hash" not in tokens_list.text

        # Revoke additional token; initial token continues working
        revoked = client.post(
            f"/tokens/{extra_token_id}/revoke",
            json={"reason": "compromised"},
            headers=admin_headers,
        )
        assert revoked.status_code == 200
        assert revoked.json()["already_revoked"] is False
        assert client.get("/auth/me", headers={"Authorization": f"Bearer {extra_token}"}).status_code == 401
        assert client.get("/auth/me", headers={"Authorization": f"Bearer {initial_token}"}).status_code == 200

        # Admin cannot accidentally revoke currently authenticating token without allow_current
        admin_tokens = client.get(f"/humans/{admin['id']}/tokens", headers=admin_headers).json()
        self_revoke = client.post(
            f"/tokens/{admin_tokens[0]['id']}/revoke",
            json={"reason": "oops"},
            headers=admin_headers,
        )
        assert self_revoke.status_code == 409

        # Rotate human token: revokes initial_token and issues replacement
        rotated = client.post(
            f"/humans/{human['id']}/tokens/rotate",
            json={"label": "rotated-ci", "reason": "scheduled rotation"},
            headers=admin_headers,
        )
        assert rotated.status_code == 200
        new_token = rotated.json()["token"]
        assert client.get("/auth/me", headers={"Authorization": f"Bearer {initial_token}"}).status_code == 401
        assert client.get("/auth/me", headers={"Authorization": f"Bearer {new_token}"}).status_code == 200

        # Audit log records creation, revocation, and rotation without plaintext tokens
        audit = client.get("/auth/audit", headers=admin_headers)
        assert audit.status_code == 200
        event_types = [item["event_type"] for item in audit.json()]
        assert "token.created" in event_types
        assert "token.revoked" in event_types
        assert "token.rotated" in event_types
        assert extra_token not in audit.text
        assert new_token not in audit.text


def test_local_admin_token_recovery_preserves_state_and_requires_existing_db(tmp_path):
    runner = CliRunner()
    missing_db = tmp_path / "missing.db"
    missing_result = runner.invoke(
        app,
        ["admin", "recover-token", "--database", str(missing_db), "--confirm"],
    )
    assert missing_result.exit_code != 0
    assert not missing_db.exists()

    implicit_db = tmp_path / "implicit-recover.db"
    implicit_repo = SQLiteRepository(implicit_db)
    implicit_service = CoreService(implicit_repo)
    implicit_admin, implicit_token, _ = implicit_service.initialize("implicit-proj", "ImplicitAdmin")
    implicit_repo.close()
    implicit_result = runner.invoke(
        app,
        ["admin", "recover-token", "--confirm"],
        env={"AGENTVCS_DATABASE_PATH": str(implicit_db)},
    )
    assert implicit_result.exit_code != 0
    assert "requires an explicit --database target" in implicit_result.output
    assert CoreService(SQLiteRepository(implicit_db)).authenticate(implicit_token)["id"] == implicit_admin["id"]

    database = tmp_path / "recover.db"
    repo = SQLiteRepository(database)
    service = CoreService(repo)
    admin, original_admin_token, project = service.initialize("prod-proj", "RootAdmin")
    member, member_token = service.create_human("Dev")
    service.add_project_member(project.id, member["id"], admin["id"])
    agent = service.register_agent(
        AgentCreate(project_id=project.id, tool="codex", label="dev-agent"),
        member["id"],
    )

    recovered = runner.invoke(
        app,
        ["admin", "recover-token", "--database", str(database), "--confirm"],
    )
    assert recovered.exit_code == 0, recovered.output
    match = re.search(r"Administrator token \(store securely; shown once\): (\S+)", recovered.output)
    assert match is not None
    recovered_token = match.group(1)

    # Original admin token is revoked, recovered admin token works, member and project remain intact
    assert service.authenticate(original_admin_token) is None
    assert service.authenticate(recovered_token)["id"] == admin["id"]
    assert service.authenticate(member_token)["id"] == member["id"]
    assert len(service.list_project_members(project.id, admin["id"])) == 2
    assert service.get_ledger(project.id, agent.id, member["id"])["project_id"] == project.id
