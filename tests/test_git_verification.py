import subprocess

import pytest
from typer.testing import CliRunner

from cli.git_config import GitConfigError, GitSettings, load_git_settings
from cli.verification import verify_repository
from cli.client import LedgerUnavailableError
import cli.main as cli_main
from cli.main import app
from server.integrations.git import GitRepository


class FakeLedger:
    def __init__(self, claims=(), protected_paths=()):
        self.claims = claims
        self.protected_paths = list(protected_paths)
        self.calls = []

    def request(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs))
        if path == "/agents/session":
            return {
                "id": "agent-current",
                "tool": "codex",
                "label": "test-agent",
            }
        if path == "/ledger":
            return {
                "claims": self.claims,
                "agents": [
                    {"id": "agent-current", "human": "Current", "tool": "codex", "label": "test-agent"},
                    {"id": "agent-other", "human": "Other", "tool": "claude_code", "label": "worker"},
                ],
            }
        if path.endswith("/protected-paths"):
            return {"protected_paths": self.protected_paths}
        if path == "/intelligence/verification":
            return {"event_id": 1, "event_type": "verify.passed"}
        raise AssertionError(f"unexpected API call: {method} {path}")


def _claim(agent_id, paths, *, branch="main", mode="exclusive"):
    return {
        "agent_id": agent_id,
        "branch": branch,
        "status": "active",
        "paths": [{"path": path, "mode": mode} for path in paths],
    }


def _repository(tmp_path, name="repo"):
    path = tmp_path / name
    path.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=path, check=True)
    (path / "src").mkdir()
    (path / "src" / "auth.py").write_text("value = 1\n", encoding="utf-8")
    return GitRepository.discover(path), path


def _settings(*, require_claim=False):
    return GitSettings(
        project_id="project-test",
        server_url="http://127.0.0.1:8000",
        tool="codex",
        label="test-agent",
        require_claim=require_claim,
        base_branch="main",
    )


def test_verification_allows_current_agent_claim_and_reports_conflict_owner(tmp_path):
    repository, _path = _repository(tmp_path)
    fake = FakeLedger(
        [
            _claim("agent-current", ["src/"]),
            _claim("agent-other", ["src/auth.py"], branch="feature"),
        ]
    )

    report = verify_repository(repository, _settings(), fake, mode="worktree")

    assert report["ok"] is False
    assert report["agent"]["id"] == "agent-current"
    assert report["violations"][0]["path"] == "src/auth.py"
    assert "Other (claude_code/worker)" in report["violations"][0]["reason"]
    assert [call[1] for call in fake.calls] == [
        "/agents/session",
        "/ledger",
        "/projects/project-test/protected-paths",
        "/intelligence/verification",
    ]


def test_unclaimed_and_protected_paths_follow_policy(tmp_path):
    repository, path = _repository(tmp_path)
    (path / "unclaimed.py").write_text("value = 2\n", encoding="utf-8")
    report = verify_repository(
        repository,
        _settings(require_claim=True),
        FakeLedger([], protected_paths=["src/"]),
        mode="worktree",
    )

    assert report["ok"] is False
    outcomes = {check["path"]: check["result"] for file in report["changed_files"] for check in file["checks"]}
    assert outcomes == {
        "src/auth.py": "violation",
        "unclaimed.py": "violation",
    }

    warning_report = verify_repository(
        repository,
        _settings(),
        FakeLedger(),
        mode="worktree",
    )
    assert warning_report["ok"] is True
    assert len(warning_report["warnings"]) == 2


def test_own_claim_on_another_branch_does_not_authorize_changes(tmp_path):
    repository, _path = _repository(tmp_path)
    report = verify_repository(
        repository,
        _settings(require_claim=True),
        FakeLedger([_claim("agent-current", ["src/auth.py"], branch="other")]),
        mode="worktree",
    )
    assert report["ok"] is False
    assert report["violations"][0]["reason"] == "no active claim covers this path"


def test_git_config_loads_project_context_and_rejects_bad_values(tmp_path):
    config = tmp_path / ".avcs" / "config.yml"
    config.parent.mkdir()
    config.write_text(
        "project_id: project-from-file\nserver_url: https://ledger.example\n"
        "tool: codex\nlabel: backend\nrequire_claim: true\nbase_branch: trunk\n",
        encoding="utf-8",
    )

    settings = load_git_settings(tmp_path)
    assert settings.project_id == "project-from-file"
    assert settings.server_url == "https://ledger.example"
    assert settings.require_claim is True
    assert settings.base_branch == "trunk"
    assert load_git_settings(
        tmp_path,
        environ={"AGENTVCS_PROJECT_ID": "project-env", "AGENTVCS_REQUIRE_CLAIM": "false"},
    ).project_id == "project-env"
    assert load_git_settings(
        tmp_path,
        environ={"AGENTVCS_PROJECT_ID": "project-env", "AGENTVCS_REQUIRE_CLAIM": "false"},
    ).require_claim is False

    config.write_text("project_id: project\nrequire_claim: maybe\n", encoding="utf-8")
    with pytest.raises(GitConfigError, match="YAML boolean"):
        load_git_settings(tmp_path)
    config.unlink()
    with pytest.raises(GitConfigError, match="project_id is required"):
        load_git_settings(tmp_path, environ={})


def test_verify_uses_distinct_exit_code_when_ledger_is_unavailable(tmp_path, monkeypatch):
    repository_path = tmp_path / "offline-repo"
    repository_path.mkdir()
    subprocess.run(
        ["git", "init", "-b", "main"],
        cwd=repository_path,
        check=True,
        capture_output=True,
    )
    config_directory = repository_path / ".avcs"
    config_directory.mkdir()
    (config_directory / "config.yml").write_text("project_id: project-test\n", encoding="utf-8")

    class UnavailableClient:
        def __init__(self, base_url):
            self.base_url = base_url

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def request(self, *_args, **_kwargs):
            raise LedgerUnavailableError("ledger is offline")

    monkeypatch.setattr(cli_main, "LedgerClient", UnavailableClient)
    result = CliRunner().invoke(app, ["verify", "--repo", str(repository_path)])

    assert result.exit_code == 3
    assert "ledger is offline" in result.output
