import hashlib
import hmac
import json
import uuid

from fastapi.testclient import TestClient

from server.main import create_app
from server.models.schemas import AgentCreate, ClaimCreate, ContractCreate, ProjectCreate
from server.services.core import CoreService


SECRET = "test-webhook-secret"
REPOSITORY = "example-team/agentvcs-demo"


def _headers(event_type, body, *, delivery_id=None, timestamp=None, secret=SECRET):
    headers = {
        "content-type": "application/json",
        "x-github-event": event_type,
        "x-github-delivery": delivery_id or str(uuid.uuid4()),
        "x-hub-signature-256": "sha256="
        + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest(),
    }
    if timestamp is not None:
        headers["x-agentvcs-timestamp"] = str(timestamp)
    return headers


def _send(client, monkeypatch, event_type, payload, **kwargs):
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return client.post(
        "/webhooks/github",
        content=body,
        headers=_headers(event_type, body, **kwargs),
    )


def _setup(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTVCS_GITHUB_WEBHOOK_SECRET", SECRET)
    app = create_app(str(tmp_path / "webhook.db"))
    service: CoreService = app.state.service
    admin, _token = service.create_human("Administrator", is_admin=True)
    agent_human, _agent_token = service.create_human("Agent")
    project = service.create_project(
        ProjectCreate(name="Webhook Project", repo_url=f"https://github.com/{REPOSITORY}.git"),
        admin["id"],
    )
    service.add_project_member(project.id, agent_human["id"], admin["id"])
    agent = service.register_agent(
        AgentCreate(project_id=project.id, tool="codex", label="webhook-tests"),
        agent_human["id"],
    )
    return app, service, project, agent_human, agent


def _claim(service, project, human, agent, branch):
    result = service.claim(
        ClaimCreate(
            project_id=project.id,
            agent_id=agent.id,
            paths=["src/auth.py"],
            intent=f"Work on {branch}",
            branch=branch,
        ),
        human["id"],
    )
    return result.claim_id


def test_github_signature_validation_timestamp_and_request_validation(tmp_path, monkeypatch):
    app, _service, _project, _human, _agent = _setup(tmp_path, monkeypatch)
    client = TestClient(app)
    payload = {
        "repository": {"full_name": REPOSITORY},
        "ref": "refs/heads/main",
        "deleted": False,
    }
    body = json.dumps(payload).encode("utf-8")

    invalid_signature = _headers("push", body)
    invalid_signature["x-hub-signature-256"] = "sha256=" + ("0" * 64)
    assert client.post("/webhooks/github", content=body, headers=invalid_signature).status_code == 401

    valid_headers = _headers("push", body)
    valid_headers["x-github-delivery"] = "not-a-uuid"
    assert client.post("/webhooks/github", content=body, headers=valid_headers).status_code == 400

    stale = _headers("push", body, timestamp=1)
    assert client.post("/webhooks/github", content=body, headers=stale).status_code == 400
    invalid_timestamp = _headers("push", body, timestamp="NaN")
    assert client.post(
        "/webhooks/github",
        content=body,
        headers=invalid_timestamp,
    ).status_code == 400
    assert client.post(
        "/webhooks/github",
        content=body,
        headers={"content-type": "text/plain"},
    ).status_code == 415


def test_valid_push_and_duplicate_deliveries_are_processed_once(tmp_path, monkeypatch):
    app, service, project, human, agent = _setup(tmp_path, monkeypatch)
    claim_id = _claim(service, project, human, agent, "feature/auth")
    service.declare_interface_change(
        ContractCreate(
            project_id=project.id,
            agent_id=agent.id,
            claim_id=claim_id,
            target="src/auth.py",
            kind="signature",
            before="old()",
            after="new()",
            expected_impact="Callers must update",
        ),
        human["id"],
    )
    client = TestClient(app)
    payload = {
        "repository": {"full_name": REPOSITORY},
        "ref": "refs/heads/feature/auth",
        "deleted": False,
    }
    delivery_id = str(uuid.uuid4())

    pushed = _send(client, monkeypatch, "push", payload, delivery_id=delivery_id)
    assert pushed.status_code == 202
    assert pushed.json()["duplicate"] is False
    repeated_delivery = _send(client, monkeypatch, "push", payload, delivery_id=delivery_id)
    assert repeated_delivery.json()["duplicate"] is True
    repeated_payload = _send(client, monkeypatch, "push", payload)
    assert repeated_payload.json()["duplicate"] is True

    with service.repository.read() as connection:
        contract = connection.execute(
            "SELECT status FROM contracts WHERE claim_id = ?",
            (claim_id,),
        ).fetchone()
        delivery_count = connection.execute(
            "SELECT COUNT(*) AS count FROM webhook_deliveries WHERE project_id = ?",
            (project.id,),
        ).fetchone()["count"]
        event_count = connection.execute(
            "SELECT COUNT(*) AS count FROM events WHERE project_id = ? AND type = 'webhook.push'",
            (project.id,),
        ).fetchone()["count"]
    assert contract["status"] == "committed"
    assert delivery_count == 2
    assert event_count == 1


def test_merged_pull_request_releases_claim_and_merges_contract(tmp_path, monkeypatch):
    app, service, project, human, agent = _setup(tmp_path, monkeypatch)
    claim_id = _claim(service, project, human, agent, "feature/auth")
    service.declare_interface_change(
        ContractCreate(
            project_id=project.id,
            agent_id=agent.id,
            claim_id=claim_id,
            target="src/auth.py",
            kind="signature",
            after="new()",
            expected_impact="Callers must update",
        ),
        human["id"],
    )
    client = TestClient(app)
    payload = {
        "action": "closed",
        "repository": {"full_name": REPOSITORY},
        "pull_request": {
            "number": 42,
            "merged": True,
            "head": {"ref": "feature/auth", "repo": {"full_name": REPOSITORY}},
            "base": {"ref": "main", "repo": {"full_name": REPOSITORY}},
        },
    }

    response = _send(client, monkeypatch, "pull_request", payload)

    assert response.status_code == 202
    assert response.json()["affected_claims"] == [claim_id]
    with service.repository.read() as connection:
        claim = connection.execute("SELECT status FROM claims WHERE id = ?", (claim_id,)).fetchone()
        contract = connection.execute(
            "SELECT status FROM contracts WHERE claim_id = ?",
            (claim_id,),
        ).fetchone()
    assert claim["status"] == "done"
    assert contract["status"] == "merged"


def test_delete_event_abandons_claim_and_rejects_unregistered_repository(tmp_path, monkeypatch):
    app, service, project, human, agent = _setup(tmp_path, monkeypatch)
    claim_id = _claim(service, project, human, agent, "feature/auth")
    client = TestClient(app)
    payload = {
        "repository": {"full_name": REPOSITORY},
        "ref": "feature/auth",
        "ref_type": "branch",
    }

    response = _send(client, monkeypatch, "delete", payload)
    assert response.status_code == 202
    assert response.json()["affected_claims"] == [claim_id]
    with service.repository.read() as connection:
        claim = connection.execute("SELECT status FROM claims WHERE id = ?", (claim_id,)).fetchone()
    assert claim["status"] == "abandoned"

    unregistered = {**payload, "repository": {"full_name": "other/repository"}}
    assert _send(client, monkeypatch, "delete", unregistered).status_code == 404


def test_missing_secret_and_invalid_event_are_rejected(tmp_path, monkeypatch):
    app, _service, _project, _human, _agent = _setup(tmp_path, monkeypatch)
    client = TestClient(app)
    payload = {"repository": {"full_name": REPOSITORY}, "ref": "refs/heads/main"}
    body = json.dumps(payload).encode("utf-8")
    monkeypatch.delenv("AGENTVCS_GITHUB_WEBHOOK_SECRET")
    assert client.post(
        "/webhooks/github",
        content=body,
        headers=_headers("push", body),
    ).status_code == 503

    monkeypatch.setenv("AGENTVCS_GITHUB_WEBHOOK_SECRET", SECRET)
    assert _send(client, monkeypatch, "issues", payload).status_code == 422
