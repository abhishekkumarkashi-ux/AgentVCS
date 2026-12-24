"""Tests for one-step GitHub repository connection, safe shallow sync, and project switching."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess

from fastapi.testclient import TestClient
import pytest
from typer.testing import CliRunner

import cli.main as cli_main
from server.integrations.github_sync import (
    parse_github_repo_input,
    sync_project_checkout,
)
from server.main import create_app
from server.services.core import CoreService


def _git(args: list[str], cwd: Path) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test User",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test User",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True)


@pytest.mark.parametrize(
    ("raw", "expected_slug", "expected_url", "expected_branch"),
    [
        ("octocat/hello-world", "octocat/hello-world", "https://github.com/octocat/hello-world.git", None),
        ("github.com/OctoCat/Hello-World", "octocat/hello-world", "https://github.com/OctoCat/Hello-World.git", None),
        ("https://github.com/octocat/hello-world", "octocat/hello-world", "https://github.com/octocat/hello-world.git", None),
        ("https://github.com/octocat/hello-world.git", "octocat/hello-world", "https://github.com/octocat/hello-world.git", None),
        ("http://github.com/octocat/hello-world/", "octocat/hello-world", "https://github.com/octocat/hello-world.git", None),
        ("https://github.com/octocat/hello-world/tree/feat/ui", "octocat/hello-world", "https://github.com/octocat/hello-world.git", "feat/ui"),
    ],
)
def test_parse_github_repo_input_valid(raw, expected_slug, expected_url, expected_branch):
    ref = parse_github_repo_input(raw)
    assert ref.slug == expected_slug
    assert ref.canonical_url == expected_url
    assert ref.web_url == expected_url.removesuffix(".git")
    assert ref.branch_hint == expected_branch


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "-c protocol.ext.allow=always",
        "git@github.com:octocat/hello-world.git",
        "file:///etc/passwd",
        "ext::sh -c id",
        "https://user:pass@github.com/octocat/hello-world.git",
        "https://github.com/octocat/hello-world?token=secret",
        "https://github.com/octocat/hello-world#readme",
        "https://github.com:8443/octocat/hello-world",
        "https://evil.example.com/octocat/hello-world",
        "https://github.com/octocat/hello..world",
        "https://github.com/octocat/repo.lock",
        "https://github.com/octocat/hello-world/issues/1",
        "https://github.com/octocat/hello-world/tree/bad..branch",
    ],
)
def test_parse_github_repo_input_rejects_unsafe_inputs(raw):
    with pytest.raises(ValueError):
        parse_github_repo_input(raw)


def test_repository_slug_normalizes_tree_urls():
    assert CoreService._repository_slug("https://github.com/Octo/Repo/tree/main") == "octo/repo"
    assert CoreService._repository_slug("https://github.com/Octo/Repo/tree/feat/login") == "octo/repo"
    assert CoreService._repository_slug("https://github.com/Octo/Repo.git") == "octo/repo"


def test_sync_project_checkout_clone_update_branch_and_errors(tmp_path):
    origin = tmp_path / "origin_repo"
    origin.mkdir()
    _git(["init", "-b", "main"], origin)
    (origin / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(["add", "app.py"], origin)
    _git(["commit", "-m", "initial"], origin)

    _git(["checkout", "-b", "feature"], origin)
    (origin / "app.py").write_text("VALUE = 99\n", encoding="utf-8")
    _git(["add", "app.py"], origin)
    _git(["commit", "-m", "feature commit"], origin)
    _git(["checkout", "main"], origin)

    repos_root = tmp_path / "repos"
    res_clone = sync_project_checkout(
        "p_test1",
        origin.as_uri(),
        repositories_root=repos_root,
    )
    assert res_clone["ok"] is True
    assert res_clone["status"] == "cloned"
    assert res_clone["branch"] == "main"
    assert (repos_root / "p_test1" / "app.py").read_text(encoding="utf-8") == "VALUE = 1\n"

    # Update origin main and re-sync
    (origin / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    _git(["add", "app.py"], origin)
    _git(["commit", "-m", "second"], origin)
    res_update = sync_project_checkout(
        "p_test1",
        origin.as_uri(),
        repositories_root=repos_root,
    )
    assert res_update["ok"] is True
    assert res_update["status"] == "updated"
    assert res_update["branch"] == "main"
    assert (repos_root / "p_test1" / "app.py").read_text(encoding="utf-8") == "VALUE = 2\n"

    # Re-sync onto another branch from a single-branch shallow clone
    res_branch = sync_project_checkout(
        "p_test1",
        origin.as_uri(),
        default_branch="feature",
        repositories_root=repos_root,
    )
    assert res_branch["ok"] is True
    assert res_branch["status"] == "updated"
    assert res_branch["branch"] == "feature"
    assert (repos_root / "p_test1" / "app.py").read_text(encoding="utf-8") == "VALUE = 99\n"

    # Bad remote returns structured failure without leaking repos_root path
    bad_dir = tmp_path / "does_not_exist"
    res_bad = sync_project_checkout(
        "p_missing",
        bad_dir.as_uri(),
        repositories_root=repos_root,
    )
    assert res_bad["ok"] is False
    assert res_bad["status"] == "failed"
    assert str(repos_root) not in (res_bad["error"] or "")

    # Invalid project ID rejected
    with pytest.raises(ValueError):
        sync_project_checkout("../escape", origin.as_uri(), repositories_root=repos_root)


def test_projects_list_connect_sync_and_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTVCS_REPOSITORIES_ROOT", str(tmp_path / "repos"))
    app = create_app(str(tmp_path / "connect.db"))
    service = app.state.service
    admin, admin_token = service.create_human("Admin", is_admin=True)
    member, member_token = service.create_human("Member")
    outsider, outsider_token = service.create_human("Outsider")
    client = TestClient(app)

    def fake_sync(project_id, repo_url, *, default_branch=None, repositories_root=None, **_kwargs):
        checkout = Path(repositories_root) / project_id
        checkout.mkdir(parents=True, exist_ok=True)
        (checkout / "mod.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
        return {
            "ok": True,
            "status": "cloned",
            "branch": default_branch or "develop",
            "error": None,
        }

    monkeypatch.setattr("server.api.routes.sync_project_checkout", fake_sync)

    # Non-admin cannot connect a brand-new repository
    denied_new = client.post(
        "/projects/connect",
        headers={"Authorization": f"Bearer {member_token}"},
        json={"repo_url": "acme/widget"},
    )
    assert denied_new.status_code == 403

    # Admin connects with shorthand owner/repo; branch updates from sync result and auto-analysis runs
    connected = client.post(
        "/projects/connect",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"repo_url": "acme/widget", "sync": True, "auto_analyze": True},
    )
    assert connected.status_code == 200
    body = connected.json()
    assert body["created"] is True
    assert body["repo_slug"] == "acme/widget"
    assert body["web_url"] == "https://github.com/acme/widget"
    assert body["project"]["default_branch"] == "develop"
    assert body["sync"]["ok"] is True
    assert body["analysis"]["snapshot_id"]
    assert body["analysis"]["file_count"] == 1
    project_id = body["project"]["id"]

    # Reconnecting with full GitHub /tree URL reuses the same project
    reconnected = client.post(
        "/projects/connect",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"repo_url": "https://github.com/ACME/Widget/tree/main", "sync": False, "auto_analyze": False},
    )
    assert reconnected.status_code == 200
    assert reconnected.json()["created"] is False
    assert reconnected.json()["project"]["id"] == project_id
    assert reconnected.json()["sync"]["status"] == "skipped"

    # Member isolation: grant member access, keep outsider out
    assert client.put(
        f"/projects/{project_id}/members/{member['id']}",
        headers={"Authorization": f"Bearer {admin_token}"},
    ).status_code == 200

    assert [p["id"] for p in client.get("/projects", headers={"Authorization": f"Bearer {member_token}"}).json()] == [project_id]
    assert client.get("/projects", headers={"Authorization": f"Bearer {outsider_token}"}).json() == []
    assert client.get(f"/projects/{project_id}", headers={"Authorization": f"Bearer {member_token}"}).status_code == 200
    assert client.get(f"/projects/{project_id}", headers={"Authorization": f"Bearer {outsider_token}"}).status_code == 403
    assert client.post(
        "/projects/connect",
        headers={"Authorization": f"Bearer {outsider_token}"},
        json={"repo_url": "https://github.com/acme/widget", "sync": False},
    ).status_code == 403
    assert client.post(
        "/projects/connect",
        headers={"Authorization": f"Bearer {member_token}"},
        json={"repo_url": "https://github.com/acme/widget", "sync": False},
    ).status_code == 200

    # Sync endpoint succeeds for member
    synced = client.post(
        f"/projects/{project_id}/sync",
        headers={"Authorization": f"Bearer {member_token}"},
        json={"auto_analyze": False},
    )
    assert synced.status_code == 200
    assert synced.json()["sync"]["ok"] is True

    # Project without repo_url cannot be synced
    no_repo_proj = client.post(
        "/projects",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"name": "local-only"},
    ).json()
    assert client.post(
        f"/projects/{no_repo_proj['id']}/sync",
        headers={"Authorization": f"Bearer {admin_token}"},
    ).status_code == 400


def test_connect_handles_sync_failure_and_oserror_without_leaking_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTVCS_REPOSITORIES_ROOT", str(tmp_path / "secret_repos"))
    app = create_app(str(tmp_path / "connect-err.db"))
    service = app.state.service
    _admin, admin_token = service.create_human("Admin", is_admin=True)
    client = TestClient(app)

    def raise_oserror(*_args, **_kwargs):
        raise OSError(f"Permission denied: {tmp_path / 'secret_repos'}")

    monkeypatch.setattr("server.api.routes.sync_project_checkout", raise_oserror)

    resp = client.post(
        "/projects/connect",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"repo_url": "https://github.com/acme/private-fail", "sync": True, "auto_analyze": True},
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["sync"]["ok"] is False
    assert payload["sync"]["error"] == "repository directory could not be accessed"
    assert "secret_repos" not in json.dumps(payload)


def test_cli_connect_and_project_list_sync(monkeypatch):
    calls: list[tuple[str, str, dict]] = []

    class DummyClient:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def request(self, method, path, **kwargs):
            calls.append((method, path, kwargs))
            return {"ok": True, "path": path}

    monkeypatch.setattr(cli_main, "_client", lambda: DummyClient())
    runner = CliRunner()

    res_connect = runner.invoke(cli_main.app, ["connect", "octocat/hello-world", "--branch", "dev", "--no-analyze"])
    assert res_connect.exit_code == 0, res_connect.output
    assert calls[0][0] == "POST"
    assert calls[0][1] == "/projects/connect"
    assert calls[0][2]["json"] == {
        "repo_url": "octocat/hello-world",
        "sync": True,
        "auto_analyze": False,
        "default_branch": "dev",
    }

    res_list = runner.invoke(cli_main.app, ["project", "list"])
    assert res_list.exit_code == 0, res_list.output
    assert calls[1][:2] == ("GET", "/projects")

    res_sync = runner.invoke(cli_main.app, ["project", "sync", "--project-id", "p_123"])
    assert res_sync.exit_code == 0, res_sync.output
    assert calls[2][:2] == ("POST", "/projects/p_123/sync")
    assert calls[2][2]["json"] == {"auto_analyze": True}


def test_dashboard_simple_github_connect_and_csp(tmp_path):
    app = create_app(str(tmp_path / "dash-connect.db"))
    client = TestClient(app)

    resp = client.get("/dashboard")
    assert resp.status_code == 200
    csp = resp.headers["content-security-policy"]
    assert "script-src 'self'" in csp
    html = resp.text
    for marker in (
        'id="repo-url"',
        'id="project-select"',
        'id="sign-out-button"',
        'id="sync-repo-button"',
        'id="quick-connect"',
        'id="toggle-quick-connect"',
        'id="browse-projects-button"',
        'id="switch-repo-button"',
    ):
        assert marker in html
    assert "<script>" not in html

    js = client.get("/static/dashboard.js").text
    assert "/projects/connect" in js
    assert "/projects" in js
    assert "/sync" in js
    assert "localStorage" not in js
    assert "sessionStorage" not in js
    assert "tokenInput.required = true" in js
