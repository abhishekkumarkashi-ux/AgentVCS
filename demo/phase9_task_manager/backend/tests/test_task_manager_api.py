"""Automated API and persistence tests for the Phase 9 Team Task Manager."""

from __future__ import annotations

from pathlib import Path
import sys

from fastapi.testclient import TestClient

TASK_MANAGER_ROOT = Path(__file__).resolve().parents[2]
if str(TASK_MANAGER_ROOT) not in sys.path:
    sys.path.insert(0, str(TASK_MANAGER_ROOT))

from backend.app import create_app


def _register(client: TestClient, username: str, password: str = "StrongPass123!") -> tuple[str, dict]:
    response = client.post(
        "/api/auth/register",
        json={"username": username, "password": password, "display_name": username.title()},
    )
    assert response.status_code == 201, response.text
    payload = response.json()
    return payload["token"], payload["user"]


def test_health_and_authentication_lifecycle(tmp_path: Path) -> None:
    db_path = tmp_path / "tasks.db"
    client = TestClient(create_app(db_path))

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    # Unauthenticated task access fails
    assert client.get("/api/tasks").status_code == 401

    token, user = _register(client, "alice")
    assert user["username"] == "alice"

    # Duplicate registration fails cleanly
    dup = client.post(
        "/api/auth/register",
        json={"username": "alice", "password": "StrongPass123!"},
    )
    assert dup.status_code == 409

    # Valid bearer token reaches /api/auth/me
    headers = {"Authorization": f"Bearer {token}"}
    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["username"] == "alice"

    # Logout revokes session token
    assert client.post("/api/auth/logout", headers=headers).status_code == 204
    assert client.get("/api/auth/me", headers=headers).status_code == 401

    # Login creates a new valid token; wrong password fails
    bad_login = client.post("/api/auth/login", json={"username": "alice", "password": "wrong"})
    assert bad_login.status_code == 401
    good_login = client.post("/api/auth/login", json={"username": "alice", "password": "StrongPass123!"})
    assert good_login.status_code == 200
    assert "token" in good_login.json()


def test_task_crud_validation_and_persistence(tmp_path: Path) -> None:
    db_path = tmp_path / "tasks_persist.db"
    app_one = create_app(db_path)
    client_one = TestClient(app_one)
    token, _ = _register(client_one, "bob")
    headers = {"Authorization": f"Bearer {token}"}

    created = client_one.post(
        "/api/tasks",
        headers=headers,
        json={"title": "Design schema", "description": "Initial SQLite tables", "status": "todo"},
    )
    assert created.status_code == 201
    task = created.json()
    task_id = task["id"]
    assert task["status"] == "todo"
    assert task["owner_username"] == "bob"

    # Blank title rejected
    invalid_blank = client_one.post(
        "/api/tasks",
        headers=headers,
        json={"title": "   ", "description": "", "status": "todo"},
    )
    assert invalid_blank.status_code == 422

    # Unsupported status rejected by Pydantic schema
    invalid_status = client_one.post(
        "/api/tasks",
        headers=headers,
        json={"title": "Bad status", "status": "archived"},
    )
    assert invalid_status.status_code == 422

    # Update task title and status
    updated = client_one.patch(
        f"/api/tasks/{task_id}",
        headers=headers,
        json={"title": "Design SQLite schema", "status": "in_progress"},
    )
    assert updated.status_code == 200
    assert updated.json()["status"] == "in_progress"
    assert updated.json()["title"] == "Design SQLite schema"

    # Filter by status
    filtered = client_one.get("/api/tasks?status=in_progress", headers=headers)
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1

    # Recreate FastAPI app against same DB to verify SQLite persistence
    app_two = create_app(db_path)
    client_two = TestClient(app_two)
    fetched = client_two.get(f"/api/tasks/{task_id}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["title"] == "Design SQLite schema"

    # Delete task and verify 404 afterwards
    assert client_two.delete(f"/api/tasks/{task_id}", headers=headers).status_code == 204
    assert client_two.get(f"/api/tasks/{task_id}", headers=headers).status_code == 404
