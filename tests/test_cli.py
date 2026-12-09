import re
from contextlib import contextmanager

from fastapi.testclient import TestClient
import httpx
from typer.testing import CliRunner

from cli.client import LedgerClient, LedgerClientError
import cli.main as cli_main
from cli.main import app
from server.main import create_app


def test_cli_expands_pathspec_patterns(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "auth.py").write_text("pass\n", encoding="utf-8")
    (tmp_path / "src" / "readme.md").write_text("notes\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert cli_main._expand_paths(["src/*.py"]) == ["src/auth.py"]


def test_rest_client_returns_contested_claim_payload():
    body = {"status": "contested", "conflicts": [], "claim_id": None}
    transport = httpx.MockTransport(
        lambda _request: httpx.Response(409, json=body)
    )
    with LedgerClient("http://ledger.test", "test-token", transport=transport) as client:
        result = client.request("POST", "/claims", json={})
    assert result == body


def test_cli_bootstrap_and_remote_claim_lifecycle(tmp_path, monkeypatch):
    runner = CliRunner()
    database = str(tmp_path / "cli.db")
    initialized = runner.invoke(app, ["init", "--database", database, "--project-name", "cli-project"])
    assert initialized.exit_code == 0, initialized.output
    project_id = re.search(r"Project ID: (\S+)", initialized.output).group(1)
    token = re.search(r"Administrator token \(store securely; shown once\): (\S+)", initialized.output).group(1)

    @contextmanager
    def api_client():
        with TestClient(create_app(database), headers={"Authorization": f"Bearer {token}"}) as client:
            class ResponseAdapter:
                def request(self, method, path, **kwargs):
                    response = client.request(method, path, **kwargs)
                    if (
                        response.status_code == 409
                        and path == "/claims"
                        and response.json().get("status") == "contested"
                    ):
                        return response.json()
                    if response.is_error:
                        raise LedgerClientError(response.text)
                    return response.json()

            yield ResponseAdapter()

    monkeypatch.setattr(cli_main, "_client", api_client)

    logged_in = runner.invoke(app, ["login"])
    assert logged_in.exit_code == 0, logged_in.output
    assert "Authenticated as Administrator" in logged_in.output

    registered_project = runner.invoke(
        app,
        ["project", "register", "--name", "cli-second-project"],
    )
    assert registered_project.exit_code == 0, registered_project.output
    assert "cli-second-project" in registered_project.output

    registered = runner.invoke(
        app,
        [
            "agent",
            "register",
            "--project-id",
            project_id,
            "--tool",
            "codex",
            "--label",
            "cli-agent",
        ],
    )
    assert registered.exit_code == 0, registered.output
    agent_id = re.search(r'"id":\s*"([^"]+)"', registered.output).group(1)

    claimed = runner.invoke(
        app,
        [
            "claim",
            "src/cli.py",
            "--project-id",
            project_id,
            "--agent-id",
            agent_id,
            "--intent",
            "Implement CLI",
        ],
    )
    assert claimed.exit_code == 0, claimed.output
    claim_id = re.search(r'"claim_id":\s*"([^"]+)"', claimed.output).group(1)

    second_agent = runner.invoke(
        app,
        [
            "agent",
            "register",
            "--project-id",
            project_id,
            "--tool",
            "claude_code",
            "--label",
            "second-agent",
        ],
    )
    assert second_agent.exit_code == 0, second_agent.output
    second_agent_id = re.search(r'"id":\s*"([^"]+)"', second_agent.output).group(1)
    contested = runner.invoke(
        app,
        [
            "claim",
            "src/cli.py",
            "--project-id",
            project_id,
            "--agent-id",
            second_agent_id,
            "--intent",
            "Conflicting task",
        ],
    )
    assert contested.exit_code == 1
    assert "contested" in contested.output
    assert agent_id in contested.output

    checked = runner.invoke(
        app,
        [
            "check",
            "src/cli.py",
            "--project-id",
            project_id,
            "--agent-id",
            agent_id,
        ],
    )
    assert checked.exit_code == 0, checked.output

    status = runner.invoke(app, ["status", "--project-id", project_id])
    assert status.exit_code == 0, status.output
    assert claim_id in status.output

    renewed = runner.invoke(
        app,
        ["heartbeat", claim_id, "--agent-id", agent_id, "--lease-seconds", "120"],
    )
    assert renewed.exit_code == 0, renewed.output
    assert '"status": "active"' in renewed.output

    released = runner.invoke(
        app,
        ["release", claim_id, "--agent-id", agent_id, "--summary", "CLI ready"],
    )
    assert released.exit_code == 0, released.output
    assert '"status": "done"' in released.output

    events = runner.invoke(app, ["events", "--project-id", project_id])
    assert events.exit_code == 0, events.output
    assert "claim.released" in events.output
