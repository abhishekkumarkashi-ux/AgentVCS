from fastapi.testclient import TestClient

from server.main import create_app
from server.models.schemas import ProjectCreate


def test_rest_claim_lifecycle_and_authentication(tmp_path):
    app = create_app(str(tmp_path / "api.db"))
    service = app.state.service
    admin, admin_token = service.create_human("Admin", is_admin=True)
    owner, owner_token = service.create_human("Owner")
    other, other_token = service.create_human("Other")
    client = TestClient(app)

    assert client.get("/healthz").status_code == 200
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {admin_token}"}).json()["is_admin"]
    openapi = client.get("/openapi.json").json()
    assert "HTTPBearer" in openapi["components"]["securitySchemes"]
    assert openapi["paths"]["/claims"]["post"]["security"] == [{"HTTPBearer": []}]
    assert client.post("/projects", json={"name": "unauthorized"}).status_code == 401
    project_response = client.post(
        "/projects",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"name": "api-project"},
    )
    assert project_response.status_code == 201
    project_id = project_response.json()["id"]

    agent_response = client.post(
        "/agents/session",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={"project_id": project_id, "tool": "codex", "label": "owner"},
    )
    assert agent_response.status_code == 201
    agent_id = agent_response.json()["id"]
    agent_two_response = client.post(
        "/agents/session",
        headers={"Authorization": f"Bearer {other_token}"},
        json={"project_id": project_id, "tool": "claude_code", "label": "other"},
    )
    assert agent_two_response.status_code == 201
    agent_two = agent_two_response.json()["id"]

    claim_response = client.post(
        "/claims",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={
            "project_id": project_id,
            "agent_id": agent_id,
            "paths": ["src/auth.py"],
            "intent": "Implement authentication",
        },
    )
    assert claim_response.status_code == 200
    claim_id = claim_response.json()["claim_id"]

    contested = client.post(
        "/claims",
        headers={"Authorization": f"Bearer {other_token}"},
        json={
            "project_id": project_id,
            "agent_id": agent_two,
            "paths": ["src/auth.py"],
            "intent": "Change authentication",
        },
    )
    assert contested.status_code == 409
    assert contested.json()["status"] == "contested"

    listed = client.get(
        "/claims",
        params={"project_id": project_id},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert listed.status_code == 200
    assert len(listed.json()["claims"]) == 1

    spoofed_check = client.post(
        "/claims/check",
        headers={"Authorization": f"Bearer {other_token}"},
        json={
            "project_id": project_id,
            "agent_id": agent_id,
            "paths": ["src/auth.py"],
        },
    )
    assert spoofed_check.status_code == 403

    heartbeat = client.post(
        f"/claims/{claim_id}/heartbeat",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={"agent_id": agent_id, "lease_seconds": 60},
    )
    assert heartbeat.status_code == 200
    assert heartbeat.json()["status"] == "active"

    released = client.post(
        f"/claims/{claim_id}/release",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={"agent_id": agent_id, "summary": "Authentication complete"},
    )
    assert released.status_code == 200
    assert released.json()["status"] == "done"

    events = client.get(
        "/events",
        params={"project_id": project_id},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert events.status_code == 200
    assert [event["seq"] for event in events.json()] == sorted(event["seq"] for event in events.json())


def test_rest_validates_paths_and_enforces_protected_approval(tmp_path):
    app = create_app(str(tmp_path / "protected.db"))
    service = app.state.service
    admin, admin_token = service.create_human("Admin", is_admin=True)
    owner, owner_token = service.create_human("Owner")
    project = service.create_project(ProjectCreate(name="protected"))
    client = TestClient(app)
    agent = client.post(
        "/agents/session",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={"project_id": project.id, "tool": "custom", "label": "protected-agent"},
    ).json()
    headers = {"Authorization": f"Bearer {admin_token}"}
    protect = client.post(
        f"/projects/{project.id}/protected-paths",
        headers=headers,
        json={"pattern": "db/"},
    )
    assert protect.status_code == 201

    invalid = client.post(
        "/claims",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={
            "project_id": project.id,
            "agent_id": agent["id"],
            "paths": ["../outside.py"],
            "intent": "invalid",
        },
    )
    assert invalid.status_code == 422

    pending = client.post(
        "/claims",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={
            "project_id": project.id,
            "agent_id": agent["id"],
            "paths": ["db/schema.sql"],
            "intent": "Update schema",
        },
    )
    assert pending.status_code == 202
    claim_id = pending.json()["claim_id"]
    approved = client.post(f"/claims/{claim_id}/approve", headers=headers)
    assert approved.status_code == 200
    assert approved.json()["status"] == "active"
