import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time

import httpx
import pytest
import uvicorn

from cli.hooks import USER_BACKUP_NAME, install_precommit, uninstall_precommit
from server.integrations.git import GitError, GitRepository
from server.main import create_app
from server.models.schemas import AgentCreate, ClaimCreate, ProjectCreate
from server.services.core import CoreService
from server.storage.sqlite_repo import SQLiteRepository


def git(repository, *arguments, env=None, check=True):
    return subprocess.run(
        ["git", *arguments],
        cwd=repository,
        env=env,
        check=check,
        capture_output=True,
        text=True,
    )


def initialize_repository(path):
    path.mkdir()
    git(path, "init", "-b", "main")
    git(path, "config", "user.name", "AgentVCS Tests")
    git(path, "config", "user.email", "agentvcs-tests@example.invalid")
    return path


def test_hook_install_is_idempotent_and_restores_existing_hook(tmp_path):
    repository_path = initialize_repository(tmp_path / "repo with spaces")
    repository = GitRepository.discover(repository_path)
    hooks = repository.hooks_directory()
    hook_path = hooks / "pre-commit"
    original_hook = b"#!/bin/sh\nprintf 'existing hook ran\\n'\n"
    hook_path.write_bytes(original_hook)

    assert install_precommit(repository) is True
    assert (hooks / USER_BACKUP_NAME).read_bytes() == original_hook
    assert b"avcs verify --mode staged" in hook_path.read_bytes()
    assert install_precommit(repository) is False

    assert uninstall_precommit(repository) is True
    assert hook_path.read_bytes() == original_hook
    assert not (hooks / USER_BACKUP_NAME).exists()
    assert uninstall_precommit(repository) is False


def test_hook_uninstall_refuses_to_delete_a_modified_managed_hook(tmp_path):
    repository_path = initialize_repository(tmp_path / "repo")
    repository = GitRepository.discover(repository_path)
    hooks = repository.hooks_directory()
    install_precommit(repository)
    hook_path = hooks / "pre-commit"
    hook_path.write_bytes(hook_path.read_bytes() + b"\n# user modification\n")

    with pytest.raises(ValueError, match="unchanged AgentVCS-managed hook"):
        uninstall_precommit(repository)
    assert hook_path.exists()


def test_hook_install_refuses_external_custom_hooks_path(tmp_path):
    repository_path = initialize_repository(tmp_path / "repo")
    external_path = tmp_path / "external-hooks"
    git(repository_path, "config", "core.hooksPath", str(external_path))

    with pytest.raises(GitError, match="outside this repository"):
        install_precommit(GitRepository.discover(repository_path))
    assert not external_path.exists()


@pytest.fixture
def live_ledger(tmp_path):
    database = tmp_path / "ledger.db"
    repository = SQLiteRepository(database)
    service = CoreService(repository)
    admin, _admin_token = service.create_human("Admin", is_admin=True)
    owner, _owner_token = service.create_human("Claim owner")
    committer, committer_token = service.create_human("Committer")
    project = service.create_project(ProjectCreate(name="hook-project"), admin["id"])
    service.add_project_member(project.id, owner["id"], admin["id"])
    service.add_project_member(project.id, committer["id"], admin["id"])
    owner_agent = service.register_agent(
        AgentCreate(project_id=project.id, tool="codex", label="owner"),
        owner["id"],
    )
    committer_agent = service.register_agent(
        AgentCreate(project_id=project.id, tool="codex", label="hook-agent"),
        committer["id"],
    )

    app = create_app(str(database))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="critical",
            access_log=False,
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    server_url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if httpx.get(f"{server_url}/healthz", timeout=0.2).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.05)
    else:
        server.should_exit = True
        thread.join(timeout=3)
        pytest.fail("temporary AgentVCS API server failed to start")

    try:
        yield {
            "service": service,
            "owner": owner,
            "owner_agent": owner_agent,
            "committer": committer,
            "committer_token": committer_token,
            "committer_agent": committer_agent,
            "project": project,
            "server_url": server_url,
        }
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_precommit_blocks_other_owner_then_passes_after_transfer(tmp_path, live_ledger):
    repository_path = initialize_repository(tmp_path / "target repo")
    (repository_path / "src").mkdir()
    source = repository_path / "src" / "auth.py"
    source.write_text("value = 1\n", encoding="utf-8")
    git(repository_path, "add", "src/auth.py")
    git(repository_path, "commit", "-m", "initial")
    git(repository_path, "checkout", "-b", "agent-branch")

    held = live_ledger["service"].claim(
        ClaimCreate(
            project_id=live_ledger["project"].id,
            agent_id=live_ledger["owner_agent"].id,
            paths=["src/auth.py"],
            intent="Own authentication changes",
            branch="agent-branch",
        ),
        live_ledger["owner"]["id"],
    )
    assert held.status == "granted"

    config_directory = repository_path / ".avcs"
    config_directory.mkdir()
    (config_directory / "config.yml").write_text(
        f"project_id: {live_ledger['project'].id}\ntool: codex\nlabel: hook-agent\n",
        encoding="utf-8",
    )
    existing_hook_path = GitRepository.discover(repository_path).hooks_directory() / "pre-commit"
    existing_hook_path.write_text(
        "#!/bin/sh\nprintf 'original hook ran\\n' >> \"$AGENTVCS_TEST_HOOK_MARKER\"\n",
        encoding="utf-8",
    )
    existing_hook_path.chmod(0o755)
    install_precommit(GitRepository.discover(repository_path))
    source.write_text("value = 2\n", encoding="utf-8")
    (repository_path / "docs").mkdir()
    (repository_path / "docs" / "notes.md").write_text("unrelated note\n", encoding="utf-8")
    git(repository_path, "add", "src/auth.py", "docs/notes.md")

    environment = {
        **os.environ,
        "AGENTVCS_TOKEN": live_ledger["committer_token"],
        "AGENTVCS_SERVER_URL": live_ledger["server_url"],
        "AGENTVCS_TEST_HOOK_MARKER": str(tmp_path / "original-hook-runs.txt"),
        "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", ""),
    }
    blocked = git(repository_path, "commit", "-m", "unauthorized edit", env=environment, check=False)
    assert blocked.returncode != 0
    assert "held by Claim owner (codex/owner)" in blocked.stdout + blocked.stderr

    live_ledger["service"].release(
        held.claim_id,
        live_ledger["owner_agent"].id,
        live_ledger["owner"]["id"],
        "handoff",
    )
    new_claim = live_ledger["service"].claim(
        ClaimCreate(
            project_id=live_ledger["project"].id,
            agent_id=live_ledger["committer_agent"].id,
            paths=["src/auth.py"],
            intent="Continue authentication changes",
            branch="agent-branch",
        ),
        live_ledger["committer"]["id"],
    )
    assert new_claim.status == "granted"

    accepted = git(repository_path, "commit", "-m", "authorized edit", env=environment, check=False)
    assert accepted.returncode == 0, accepted.stdout + accepted.stderr
    assert (tmp_path / "original-hook-runs.txt").read_text(encoding="utf-8").splitlines() == [
        "original hook ran",
        "original hook ran",
    ]
