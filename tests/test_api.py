import json

from fastapi.testclient import TestClient

from server.main import create_app
from server.models.schemas import ProjectCreate


def test_public_root_redirects_to_dashboard_and_health_checks_remain_available(tmp_path):
    app = create_app(str(tmp_path / "root-redirect.db"))
    client = TestClient(app, follow_redirects=False)

    root = client.get("/")
    assert root.status_code == 302
    assert root.headers["location"] == "/dashboard"
    assert client.get("/dashboard").status_code == 200
    assert client.get("/healthz").status_code == 200
    assert client.get("/readyz").status_code == 200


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
    assert client.put(
        f"/projects/{project_id}/members/{owner['id']}",
        headers={"Authorization": f"Bearer {admin_token}"},
    ).status_code == 200
    assert client.put(
        f"/projects/{project_id}/members/{other['id']}",
        headers={"Authorization": f"Bearer {admin_token}"},
    ).status_code == 200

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
    project = service.create_project(ProjectCreate(name="protected"), admin["id"])
    service.add_project_member(project.id, owner["id"], admin["id"])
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


def test_rest_ledger_contract_inbox_decisions_and_agent_isolation(tmp_path):
    app = create_app(str(tmp_path / "coordination.db"))
    service = app.state.service
    admin, _admin_token = service.create_human("Admin", is_admin=True)
    owner, owner_token = service.create_human("Owner")
    other, other_token = service.create_human("Other")
    project = service.create_project(ProjectCreate(name="coordination-project"), admin["id"])
    service.add_project_member(project.id, owner["id"], admin["id"])
    service.add_project_member(project.id, other["id"], admin["id"])
    client = TestClient(app)
    owner_agent = client.post(
        "/agents/session",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={"project_id": project.id, "tool": "codex", "label": "owner"},
    ).json()
    other_agent = client.post(
        "/agents/session",
        headers={"Authorization": f"Bearer {other_token}"},
        json={"project_id": project.id, "tool": "claude_code", "label": "other"},
    ).json()
    owner_headers = {"Authorization": f"Bearer {owner_token}"}
    other_headers = {"Authorization": f"Bearer {other_token}"}
    owner_claim = client.post(
        "/claims",
        headers=owner_headers,
        json={
            "project_id": project.id,
            "agent_id": owner_agent["id"],
            "paths": ["src/auth.py"],
            "intent": "Change authentication contract",
        },
    ).json()
    other_claim = client.post(
        "/claims",
        headers=other_headers,
        json={
            "project_id": project.id,
            "agent_id": other_agent["id"],
            "paths": ["src/client.py"],
            "intent": "Update API client",
        },
    ).json()

    contract = client.post(
        "/contracts",
        headers=owner_headers,
        json={
            "project_id": project.id,
            "agent_id": owner_agent["id"],
            "claim_id": owner_claim["claim_id"],
            "target": "src/auth.py:get_user",
            "kind": "signature",
            "before": "get_user(token) -> User",
            "after": "get_user(request) -> User | None",
            "expected_impact": "Callers must handle a missing user.",
        },
    )
    assert contract.status_code == 201
    assert contract.json()["likely_impact"]["analysis_complete"] is False

    inbox = client.get(
        "/inbox",
        headers=other_headers,
        params={"project_id": project.id, "agent_id": other_agent["id"]},
    )
    assert inbox.status_code == 200
    assert inbox.json()[0]["kind"] == "contract_change"
    assert inbox.json()[0]["payload"]["target"] == "src/auth.py:get_user"
    assert client.get(
        "/inbox",
        headers=other_headers,
        params={"project_id": project.id, "agent_id": owner_agent["id"]},
    ).status_code == 403

    decision = client.post(
        "/decisions",
        headers=other_headers,
        json={
            "project_id": project.id,
            "agent_id": other_agent["id"],
            "title": "Handle nullable user",
            "description": "Callers check for None.",
            "reasoning": "The auth interface now returns an optional result.",
            "related_files": ["src/client.py"],
        },
    )
    assert decision.status_code == 201
    assert decision.json()["related_files"] == ["src/client.py"]

    ledger = client.get(
        "/ledger",
        headers=other_headers,
        params={"project_id": project.id, "agent_id": other_agent["id"]},
    )
    assert ledger.status_code == 200
    assert len(ledger.json()["claims"]) == 2
    assert ledger.json()["contracts"][0]["id"] == contract.json()["id"]
    assert ledger.json()["decisions"][0]["id"] == decision.json()["id"]
    assert client.get(
        "/ledger",
        headers=other_headers,
        params={"project_id": project.id, "agent_id": owner_agent["id"]},
    ).status_code == 403

    with service.repository.read() as connection:
        counts = {
            "humans": connection.execute("SELECT COUNT(*) FROM humans").fetchone()[0],
            "contracts": connection.execute("SELECT COUNT(*) FROM contracts").fetchone()[0],
            "decisions": connection.execute("SELECT COUNT(*) FROM decisions").fetchone()[0],
        }
    assert counts == {"humans": 3, "contracts": 1, "decisions": 1}


def test_project_membership_gates_access_and_revokes_active_claims(tmp_path):
    app = create_app(str(tmp_path / "membership.db"))
    service = app.state.service
    _admin, admin_token = service.create_human("Admin", is_admin=True)
    outsider, outsider_token = service.create_human("Outsider")
    client = TestClient(app)
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    outsider_headers = {"Authorization": f"Bearer {outsider_token}"}

    project = client.post(
        "/projects",
        headers=admin_headers,
        json={"name": "private-project"},
    ).json()
    project_id = project["id"]
    initial_members = client.get(
        f"/projects/{project_id}/members",
        headers=admin_headers,
    )
    assert initial_members.status_code == 200
    assert [member["human_id"] for member in initial_members.json()] == [_admin["id"]]

    denied = client.post(
        "/agents/session",
        headers=outsider_headers,
        json={"project_id": project_id, "tool": "codex", "label": "uninvited"},
    )
    assert denied.status_code == 403
    assert client.get(
        "/claims",
        params={"project_id": project_id},
        headers=outsider_headers,
    ).status_code == 403
    assert client.get(
        "/events",
        params={"project_id": project_id},
        headers=outsider_headers,
    ).status_code == 403
    assert client.get(
        "/ledger",
        params={"project_id": project_id, "agent_id": "not-a-member"},
        headers=outsider_headers,
    ).status_code == 403
    assert client.get(
        "/inbox",
        params={"project_id": project_id, "agent_id": "not-a-member"},
        headers=outsider_headers,
    ).status_code == 403
    assert client.get(
        f"/projects/{project_id}/protected-paths",
        headers=outsider_headers,
    ).status_code == 403
    assert client.post(
        "/claims/check",
        headers=outsider_headers,
        json={"project_id": project_id, "paths": ["private.py"]},
    ).status_code == 403
    assert client.get(
        f"/projects/{project_id}/members",
        headers=outsider_headers,
    ).status_code == 403
    assert client.put(
        f"/projects/{project_id}/members/{outsider['id']}",
        headers=outsider_headers,
    ).status_code == 403

    provisioned = client.post("/humans", headers=admin_headers, json={"name": "Invited"})
    assert provisioned.status_code == 201
    invited = provisioned.json()
    assert invited["token"]
    assert client.get(
        "/auth/me",
        headers={"Authorization": f"Bearer {invited['token']}"},
    ).status_code == 200
    assert client.post("/humans", headers=outsider_headers, json={"name": "Denied"}).status_code == 403

    add_member = client.put(
        f"/projects/{project_id}/members/{invited['id']}",
        headers=admin_headers,
    )
    assert add_member.status_code == 200
    assert add_member.json()["human_id"] == invited["id"]
    assert client.put(
        f"/projects/{project_id}/members/{invited['id']}",
        headers=admin_headers,
    ).json() == add_member.json()

    invited_headers = {"Authorization": f"Bearer {invited['token']}"}
    agent = client.post(
        "/agents/session",
        headers=invited_headers,
        json={"project_id": project_id, "tool": "codex", "label": "invited"},
    )
    assert agent.status_code == 201
    claim = client.post(
        "/claims",
        headers=invited_headers,
        json={
            "project_id": project_id,
            "agent_id": agent.json()["id"],
            "paths": ["private.py"],
            "intent": "Test access revocation",
        },
    )
    assert claim.status_code == 200

    assert client.get(
        f"/projects/{project_id}/members",
        headers=admin_headers,
    ).status_code == 200
    assert client.get(
        f"/projects/{project_id}/members",
        headers=invited_headers,
    ).status_code == 403

    revoked = client.delete(
        f"/projects/{project_id}/members/{invited['id']}",
        headers=admin_headers,
    )
    assert revoked.status_code == 204
    assert client.post(
        "/claims",
        headers=invited_headers,
        json={
            "project_id": project_id,
            "agent_id": agent.json()["id"],
            "paths": ["other.py"],
            "intent": "Should be denied after revocation",
        },
    ).status_code == 403
    with service.repository.read() as connection:
        claim_status = connection.execute(
            "SELECT status FROM claims WHERE id = ?",
            (claim.json()["claim_id"],),
        ).fetchone()["status"]
    assert claim_status == "stale"
    assert client.delete(
        f"/projects/{project_id}/members/{invited['id']}",
        headers=admin_headers,
    ).status_code == 404


def test_intelligence_routes_require_project_membership_and_validate_responses(tmp_path):
    app = create_app(str(tmp_path / "intelligence.db"))
    service = app.state.service
    admin, _admin_token = service.create_human("Admin", is_admin=True)
    owner, owner_token = service.create_human("Owner")
    outsider, outsider_token = service.create_human("Outsider")
    project = service.create_project(ProjectCreate(name="intelligence-project"), admin["id"])
    service.add_project_member(project.id, owner["id"], admin["id"])
    client = TestClient(app)
    agent = client.post(
        "/agents/session",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={"project_id": project.id, "tool": "codex", "label": "owner"},
    ).json()

    reliability_url = (
        f"/intelligence/agents/{agent['id']}/reliability?project_id={project.id}"
    )
    assert client.get(reliability_url).status_code == 401
    outsider_headers = {"Authorization": f"Bearer {outsider_token}"}
    assert client.get(reliability_url, headers=outsider_headers).status_code == 403
    owner_headers = {"Authorization": f"Bearer {owner_token}"}
    reliability = client.get(reliability_url, headers=owner_headers)
    assert reliability.status_code == 200
    assert reliability.json()["score"] is None
    assert reliability.json()["agent_id"] == agent["id"]

    replay = client.post(
        "/intelligence/replay",
        headers=owner_headers,
        json={"project_id": project.id, "limit": 20},
    )
    assert replay.status_code == 200
    assert replay.json()["state"]["historical"] is True
    assert client.post(
        "/intelligence/replay",
        headers=outsider_headers,
        json={"project_id": project.id},
    ).status_code == 403


def test_recorded_cli_verification_contributes_to_reliability(tmp_path):
    app = create_app(str(tmp_path / "verification-intelligence.db"))
    service = app.state.service
    admin, _admin_token = service.create_human("Admin", is_admin=True)
    owner, owner_token = service.create_human("Owner")
    project = service.create_project(ProjectCreate(name="verification-project"), admin["id"])
    service.add_project_member(project.id, owner["id"], admin["id"])
    client = TestClient(app)
    agent = client.post(
        "/agents/session",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={"project_id": project.id, "tool": "codex", "label": "owner"},
    ).json()
    owner_headers = {"Authorization": f"Bearer {owner_token}"}

    passed = client.post(
        "/intelligence/verification",
        headers=owner_headers,
        json={
            "project_id": project.id,
            "agent_id": agent["id"],
            "passed": True,
            "branch": "main",
            "mode": "all",
            "changed_file_count": 1,
            "violation_count": 0,
        },
    )
    assert passed.status_code == 201
    failed = client.post(
        "/intelligence/verification",
        headers=owner_headers,
        json={
            "project_id": project.id,
            "agent_id": agent["id"],
            "passed": False,
            "branch": "main",
            "mode": "all",
            "changed_file_count": 1,
            "violation_count": 1,
        },
    )
    assert failed.status_code == 201
    reliability = client.get(
        f"/intelligence/agents/{agent['id']}/reliability?project_id={project.id}",
        headers=owner_headers,
    )
    assert reliability.json()["score"] == 40
    assert reliability.json()["negative_evidence"][0]["event_id"] == failed.json()["event_id"]
    assert client.post(
        "/intelligence/verification",
        headers=owner_headers,
        json={
            "project_id": project.id,
            "agent_id": agent["id"],
            "passed": True,
            "branch": "main",
            "mode": "all",
            "changed_file_count": 1,
            "violation_count": 1,
        },
    ).status_code == 422


def test_phase10_cross_language_endpoints_and_project_isolation(tmp_path, monkeypatch):
    app = create_app(str(tmp_path / "phase10_api.db"))
    service = app.state.service
    admin, admin_token = service.create_human("Admin", is_admin=True)
    outsider, outsider_token = service.create_human("Outsider")
    project = service.create_project(ProjectCreate(name="phase10-api"), admin["id"])

    repos_root = tmp_path / "repos"
    checkout = repos_root / project.id
    (checkout / "backend").mkdir(parents=True)
    (checkout / "frontend" / "src").mkdir(parents=True)
    (checkout / "backend" / "routes.py").write_text(
        "from fastapi import APIRouter\nrouter = APIRouter()\n\n@router.get('/api/items')\ndef list_items():\n    return []\n",
        encoding="utf-8",
    )
    (checkout / "frontend" / "src" / "client.js").write_text(
        "export async function fetchItems() { const res = await fetch('/api/items'); return res.json(); }\n",
        encoding="utf-8",
    )
    (checkout / "frontend" / "src" / "App.tsx").write_text(
        "import { fetchItems } from './client';\nexport function App() { void fetchItems(); return <div />; }\n",
        encoding="utf-8",
    )
    (checkout / "openapi.json").write_text(
        json.dumps(
            {
                "openapi": "3.1.0",
                "paths": {
                    "/api/items": {
                        "get": {
                            "responses": {
                                "200": {
                                    "content": {
                                        "application/json": {
                                            "schema": {
                                                "type": "object",
                                                "properties": {"priority": {"type": "string"}},
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTVCS_REPOSITORIES_ROOT", str(repos_root))

    client = TestClient(app)
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    outsider_headers = {"Authorization": f"Bearer {outsider_token}"}

    agent_fe = client.post(
        "/agents/session",
        headers=admin_headers,
        json={"project_id": project.id, "tool": "codex", "label": "fe"},
    ).json()
    claim_fe = client.post(
        "/claims",
        headers=admin_headers,
        json={
            "project_id": project.id,
            "agent_id": agent_fe["id"],
            "paths": ["frontend/src/client.js"],
            "mode": "exclusive",
            "intent": "Own frontend client",
        },
    ).json()
    assert claim_fe["status"] == "granted"

    run1 = client.post("/analysis", headers=admin_headers, json={"project_id": project.id})
    assert run1.status_code == 200

    # Break response contract for priority (string -> object) and re-analyze.
    (checkout / "openapi.json").write_text(
        json.dumps(
            {
                "openapi": "3.1.0",
                "paths": {
                    "/api/items": {
                        "get": {
                            "responses": {
                                "200": {
                                    "content": {
                                        "application/json": {
                                            "schema": {
                                                "type": "object",
                                                "properties": {"priority": {"type": "object"}},
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    run2 = client.post("/analysis", headers=admin_headers, json={"project_id": project.id})
    assert run2.status_code == 200

    graph_js = client.get(
        "/analysis/graph",
        headers=admin_headers,
        params={"project_id": project.id, "language": "javascript", "limit": 10, "offset": 0},
    )
    assert graph_js.status_code == 200
    assert graph_js.json()["languages"]["javascript"] >= 1
    assert any(n["path"] == "frontend/src/client.js" for n in graph_js.json()["nodes"])

    summary_graph = client.get(
        "/analysis/graph",
        headers=admin_headers,
        params={"project_id": project.id, "summary_only": True},
    )
    assert summary_graph.status_code == 200
    assert summary_graph.json()["nodes"] == []
    assert summary_graph.json()["total_nodes"] >= 3

    consumers = client.get(
        "/analysis/api-consumers",
        headers=admin_headers,
        params={"project_id": project.id, "method": "GET", "path": "/api/items"},
    )
    assert consumers.status_code == 200
    ep = consumers.json()["endpoints"][0]
    assert ep["endpoint_id"] == "GET /api/items"
    assert any(c["path"] == "frontend/src/client.js" for c in ep["consumers"])

    compat = client.get(
        "/analysis/contract-compatibility",
        headers=admin_headers,
        params={"project_id": project.id},
    )
    assert compat.status_code == 200
    assert compat.json()["summary"]["breaking_count"] >= 1
    assert compat.json()["summary"]["affected_consumer_count"] >= 1

    pre_ctx = client.post(
        "/intelligence/pre-claim-context",
        headers=admin_headers,
        json={"project_id": project.id, "paths": ["frontend/src/client.js"]},
    )
    assert pre_ctx.status_code == 200
    assert pre_ctx.json()["safe_to_claim"] is False
    assert pre_ctx.json()["hard_conflicts"]

    # Cross-project outsider isolation on all new endpoints.
    assert client.get(
        "/analysis/api-consumers",
        headers=outsider_headers,
        params={"project_id": project.id},
    ).status_code == 403
    assert client.get(
        "/analysis/contract-compatibility",
        headers=outsider_headers,
        params={"project_id": project.id},
    ).status_code == 403
    assert client.post(
        "/intelligence/pre-claim-context",
        headers=outsider_headers,
        json={"project_id": project.id, "paths": ["frontend/src/client.js"]},
    ).status_code == 403


def test_dashboard_serves_phase10_cross_language_controls_with_csp(tmp_path):
    app = create_app(str(tmp_path / "dash_p10.db"))
    client = TestClient(app)

    html = client.get("/dashboard/analysis")
    assert html.status_code == 200
    assert "script-src 'self'" in html.headers.get("Content-Security-Policy", "")
    for element_id in (
        "graph-language-filter",
        "graph-dependency-filter",
        "api-consumers",
        "contract-compatibility",
    ):
        assert element_id in html.text
    forecast = client.get("/dashboard/forecast")
    for element_id in ("risk-agent-filter", "risk-severity-filter", "forecast-matrix"):
        assert element_id in forecast.text

    js = client.get("/static/analysis.js")
    assert js.status_code == 200
    assert "/analysis/api-consumers" in js.text
    assert "/analysis/contract-compatibility" in js.text


def test_dashboard_serves_orchestration_center_with_csp(tmp_path):
    app = create_app(str(tmp_path / "dash_p11.db"))
    client = TestClient(app)

    html = client.get("/dashboard/tasks")
    assert html.status_code == 200
    assert "script-src 'self'" in html.headers.get("Content-Security-Policy", "")
    for element_id in (
        "orchestration-center",
        "orch-agent-filter",
        "orch-status-filter",
        "orch-priority-filter",
        "orch-risk-filter",
        "orch-language-filter",
        "orch-plan-form",
        "orch-goal-input",
        "orchestration-dag",
        "orchestration-plans",
        "orchestration-tasks",
        "orchestration-capabilities",
        "orchestration-recommendations",
        "orchestration-approvals",
        "orchestration-recovery",
        "orchestration-risks",
    ):
        assert element_id in html.text

    js = client.get("/static/tasks.js")
    assert js.status_code == 200
    for endpoint in (
        "/orchestration/plans",
        "/orchestration/capabilities",
        "/orchestration/recovery",
        "/orchestration/risks",
        "/orchestration/approvals",
    ):
        assert endpoint in js.text
    assert "innerHTML" not in js.text
    assert "eval(" not in js.text

