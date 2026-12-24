"""Typer command-line interface for the AgentVCS ledger."""

import json
import os
import platform
import sqlite3
import subprocess
from pathlib import Path
from typing import Annotated

import httpx
import pathspec
import typer

from cli.client import LedgerClient, LedgerClientError, LedgerUnavailableError
from cli.git_config import GitConfigError, load_git_settings
from cli.hooks import install_precommit, uninstall_precommit
from agentvcs_mcp.config import MCPConfigError, load_config
from agentvcs_mcp.server import diagnose_mcp
from server.config import database_diagnostics, database_target, sanitize_url
from server.models.schemas import AgentCreate, ClaimCheck, ClaimCreate, ProjectCreate
from server.services.core import AgentVCSError, CoreService
from server.services.paths import normalize_path
from server.integrations.git import GitError, GitRepository
from server.storage.backup import (
    create_sqlite_backup,
    restore_sqlite_backup,
    verify_sqlite_backup,
)
from server.storage.factory import create_repository
from server.storage.sqlite_repo import SQLiteRepository
from server.version import __version__
from cli.verification import verify_repository

app = typer.Typer(help="Coordinate AI coding agents through the AgentVCS ledger.")
agent_app = typer.Typer(help="Register and manage agent sessions.")
project_app = typer.Typer(help="Register projects in the shared ledger.")
human_app = typer.Typer(help="Create and list human accounts (administrator).")
token_app = typer.Typer(help="Create, rotate, revoke, and audit human bearer tokens (administrator).")
admin_app = typer.Typer(help="Trusted local administrative operations.")
db_app = typer.Typer(help="Inspect, back up, and restore the SQLite database.")
mcp_app = typer.Typer(help="Diagnose MCP server configuration and connectivity.")
git_app = typer.Typer(help="Inspect and reconcile Git changes with the AgentVCS ledger.")
hooks_app = typer.Typer(help="Install and remove AgentVCS Git hooks.")
app.add_typer(agent_app, name="agent")
app.add_typer(project_app, name="project")
app.add_typer(human_app, name="human")
app.add_typer(token_app, name="token")
app.add_typer(admin_app, name="admin")
app.add_typer(db_app, name="db")
app.add_typer(mcp_app, name="mcp")
app.add_typer(git_app, name="git")
app.add_typer(hooks_app, name="hooks")


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"avcs {__version__}")
        raise typer.Exit()


@app.callback()
def main_callback(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            callback=_version_callback,
            is_eager=True,
            help="Show the AgentVCS version and exit.",
        ),
    ] = False,
) -> None:
    """AgentVCS command-line interface."""


def _client() -> LedgerClient:
    return LedgerClient()


def _fail(error: Exception, *, code: int = 1) -> None:
    typer.echo(f"avcs: {error}", err=True)
    raise typer.Exit(code=code)


def _expand_paths(paths: list[str]) -> list[str]:
    expanded: list[str] = []
    cwd = Path.cwd()
    for path in paths:
        if not any(char in path for char in "*?["):
            expanded.append(normalize_path(path, root=cwd))
            continue
        spec = pathspec.PathSpec.from_lines("gitignore", [path])
        matches = sorted(normalize_path(match, root=cwd) for match in spec.match_tree_files(cwd))
        if not matches:
            raise ValueError(f"path pattern matched no files: {path}")
        expanded.extend(matches)
    return expanded


@app.command("init")
def init_ledger(
    project_name: Annotated[str, typer.Option(help="Name of the initial project")] = "local-project",
    human_name: Annotated[str, typer.Option(help="Name of the initial administrator")] = "Administrator",
    database: Annotated[str | None, typer.Option(help="SQLite path; defaults to AGENTVCS_DATABASE_PATH/URL")] = None,
) -> None:
    """Create the local database, initial administrator, and first project."""
    try:
        backend, resolved_database = database_target(database)
        service = CoreService(create_repository(resolved_database))
        human, token, project = service.initialize(project_name, human_name)
    except (AgentVCSError, sqlite3.Error, ValueError, RuntimeError) as error:
        _fail(error)
    display_target = sanitize_url(resolved_database) if backend == "postgresql" else resolved_database
    typer.echo(f"Initialized AgentVCS database at {display_target}")
    typer.echo(f"Project ID: {project.id}")
    typer.echo(f"Administrator ID: {human['id']}")
    typer.echo(f"Administrator token (store securely; shown once): {token}")


@app.command("login")
def login() -> None:
    """Validate the bearer token configured in AGENTVCS_TOKEN."""
    try:
        with _client() as client:
            identity = client.request("GET", "/auth/me")
    except LedgerClientError as error:
        _fail(error)
    role = "administrator" if identity["is_admin"] else "human"
    typer.echo(f"Authenticated as {identity['name']} ({role}, {identity['id']})")


@app.command("connect")
def connect_repo_cmd(
    repo_url: Annotated[str, typer.Argument(help="GitHub repository URL or owner/repo")],
    name: Annotated[str | None, typer.Option(help="Optional display name override")] = None,
    branch: Annotated[str | None, typer.Option(help="Optional default branch override")] = None,
    no_sync: Annotated[bool, typer.Option("--no-sync", help="Register/open project without cloning/fetching")] = False,
    no_analyze: Annotated[bool, typer.Option("--no-analyze", help="Skip automatic static analysis after sync")] = False,
) -> None:
    """Connect a GitHub repository in one step (create/open project, sync, and analyze)."""
    payload: dict[str, object] = {
        "repo_url": repo_url,
        "sync": not no_sync,
        "auto_analyze": not no_analyze,
    }
    if name:
        payload["name"] = name
    if branch:
        payload["default_branch"] = branch
    try:
        with _client() as client:
            result = client.request("POST", "/projects/connect", json=payload, timeout=180.0)
    except LedgerClientError as error:
        _fail(error)
    typer.echo(json.dumps(result, indent=2))


@project_app.command("list")
def list_projects_cmd() -> None:
    """List projects accessible to the authenticated human."""
    try:
        with _client() as client:
            result = client.request("GET", "/projects")
    except LedgerClientError as error:
        _fail(error)
    typer.echo(json.dumps(result, indent=2))


@project_app.command("sync")
def sync_project_cmd(
    project_id: Annotated[str, typer.Option(help="Project ID to sync from GitHub")],
    no_analyze: Annotated[bool, typer.Option("--no-analyze", help="Skip automatic analysis after sync")] = False,
) -> None:
    """Fetch the project's GitHub repository and optionally run static analysis."""
    try:
        with _client() as client:
            result = client.request(
                "POST",
                f"/projects/{project_id}/sync",
                json={"auto_analyze": not no_analyze},
                timeout=180.0,
            )
    except LedgerClientError as error:
        _fail(error)
    typer.echo(json.dumps(result, indent=2))


@project_app.command("register")
def register_project(
    name: Annotated[str, typer.Option()],
    repo_url: Annotated[str | None, typer.Option()] = None,
    default_branch: Annotated[str, typer.Option()] = "main",
) -> None:
    """Register a project on the configured ledger server."""
    try:
        body = ProjectCreate(name=name, repo_url=repo_url, default_branch=default_branch)
        with _client() as client:
            result = client.request("POST", "/projects", json=body.model_dump(mode="json"))
    except (LedgerClientError, ValueError) as error:
        _fail(error)
    typer.echo(json.dumps(result, indent=2))


@project_app.command("members")
def list_project_members_cmd(
    project_id: Annotated[str, typer.Option(help="Project ID to inspect")],
) -> None:
    """List humans granted membership in a project (administrator)."""
    try:
        with _client() as client:
            result = client.request("GET", f"/projects/{project_id}/members")
    except LedgerClientError as error:
        _fail(error)
    typer.echo(json.dumps(result, indent=2))


@project_app.command("add-member")
def add_project_member_cmd(
    project_id: Annotated[str, typer.Option(help="Target project ID")],
    human_id: Annotated[str, typer.Option(help="Human ID to grant project access")],
) -> None:
    """Grant a human account access to a project (administrator)."""
    try:
        with _client() as client:
            result = client.request("PUT", f"/projects/{project_id}/members/{human_id}")
    except LedgerClientError as error:
        _fail(error)
    typer.echo(json.dumps(result, indent=2))


@project_app.command("remove-member")
def remove_project_member_cmd(
    project_id: Annotated[str, typer.Option(help="Target project ID")],
    human_id: Annotated[str, typer.Option(help="Human ID whose access will be revoked")],
) -> None:
    """Revoke a human account's access to a project and mark active claims stale (administrator)."""
    try:
        with _client() as client:
            client.request("DELETE", f"/projects/{project_id}/members/{human_id}")
    except LedgerClientError as error:
        _fail(error)
    typer.echo(f"Revoked membership for {human_id} in {project_id}")


@agent_app.command("register")
def register_agent(
    project_id: Annotated[str, typer.Option()],
    tool: Annotated[str, typer.Option(help="Agent tool, e.g. codex or claude_code")],
    label: Annotated[str, typer.Option()] = "default",
) -> None:
    """Register or refresh an agent session for the authenticated human."""
    try:
        body = AgentCreate(project_id=project_id, tool=tool, label=label)
        with _client() as client:
            result = client.request("POST", "/agents/session", json=body.model_dump(mode="json"))
    except (LedgerClientError, ValueError) as error:
        _fail(error)
    typer.echo(json.dumps(result, indent=2))


@app.command("claim")
def claim(
    paths: Annotated[list[str], typer.Argument(help="File paths or pathspec patterns")],
    project_id: Annotated[str, typer.Option()],
    agent_id: Annotated[str, typer.Option()],
    intent: Annotated[str, typer.Option()],
    mode: Annotated[str, typer.Option()] = "exclusive",
    task: Annotated[str, typer.Option()] = "",
    branch: Annotated[str | None, typer.Option()] = None,
    base_sha: Annotated[str | None, typer.Option()] = None,
    lease_seconds: Annotated[int, typer.Option(min=1, max=604800)] = 1800,
) -> None:
    """Claim files or directory prefixes before editing."""
    try:
        body = ClaimCreate(
            project_id=project_id,
            agent_id=agent_id,
            paths=_expand_paths(paths),
            mode=mode,
            intent=intent,
            task=task,
            branch=branch,
            base_sha=base_sha,
            lease_seconds=lease_seconds,
        )
        with _client() as client:
            result = client.request("POST", "/claims", json=body.model_dump(mode="json"))
    except (LedgerClientError, ValueError) as error:
        _fail(error)
    typer.echo(json.dumps(result, indent=2))
    if result["status"] in ("contested", "needs_approval"):
        raise typer.Exit(code=1)


@app.command("check")
def check(
    paths: Annotated[list[str], typer.Argument(help="Paths to check")],
    project_id: Annotated[str, typer.Option()],
    agent_id: Annotated[str | None, typer.Option()] = None,
    mode: Annotated[str, typer.Option()] = "exclusive",
) -> None:
    """Check current claim availability without creating a claim."""
    try:
        body = ClaimCheck(
            project_id=project_id,
            paths=_expand_paths(paths),
            mode=mode,
            agent_id=agent_id,
        )
        with _client() as client:
            result = client.request("POST", "/claims/check", json=body.model_dump(mode="json"))
    except (LedgerClientError, ValueError) as error:
        _fail(error)
    typer.echo(json.dumps(result, indent=2))
    if not result["allowed"]:
        raise typer.Exit(code=1)


@app.command("status")
def status(
    project_id: Annotated[str, typer.Option()],
    all_statuses: Annotated[bool, typer.Option(help="Include stale and completed claims")] = False,
) -> None:
    """Show claims for a project."""
    params: list[tuple[str, str]] = [("project_id", project_id)]
    if all_statuses:
        params.extend(
            ("status", value)
            for value in ("active", "stale", "done", "abandoned", "pending_approval")
        )
    try:
        with _client() as client:
            result = client.request("GET", "/claims", params=params)
    except LedgerClientError as error:
        _fail(error)
    typer.echo(json.dumps(result, indent=2))


@app.command("heartbeat")
def heartbeat(
    claim_id: Annotated[str, typer.Argument()],
    agent_id: Annotated[str, typer.Option()],
    lease_seconds: Annotated[int, typer.Option(min=1, max=604800)] = 1800,
) -> None:
    """Renew an active claim lease."""
    try:
        with _client() as client:
            result = client.request(
                "POST",
                f"/claims/{claim_id}/heartbeat",
                json={"agent_id": agent_id, "lease_seconds": lease_seconds},
            )
    except LedgerClientError as error:
        _fail(error)
    typer.echo(json.dumps(result, indent=2))


@app.command("release")
def release(
    claim_id: Annotated[str, typer.Argument()],
    agent_id: Annotated[str, typer.Option()],
    summary: Annotated[str, typer.Option()] = "",
) -> None:
    """Release an active claim with a handoff summary."""
    try:
        with _client() as client:
            result = client.request(
                "POST",
                f"/claims/{claim_id}/release",
                json={"agent_id": agent_id, "summary": summary},
            )
    except LedgerClientError as error:
        _fail(error)
    typer.echo(json.dumps(result, indent=2))


@app.command("events")
def events(
    project_id: Annotated[str, typer.Option()],
    since: Annotated[int, typer.Option(min=0)] = 0,
    limit: Annotated[int, typer.Option(min=1, max=2000)] = 500,
) -> None:
    """Replay project events in sequence order."""
    try:
        with _client() as client:
            result = client.request(
                "GET",
                "/events",
                params={"project_id": project_id, "since": since, "limit": limit},
            )
    except LedgerClientError as error:
        _fail(error)
    typer.echo(json.dumps(result, indent=2))


@app.command("verify")
def verify(
    mode: Annotated[
        str,
        typer.Option(help="Changes to check: staged, worktree, or all"),
    ] = "all",
    repository_path: Annotated[
        Path | None,
        typer.Option("--repo", help="Repository directory; defaults to the current directory"),
    ] = None,
    config_path: Annotated[
        Path | None,
        typer.Option("--config", help="AgentVCS YAML configuration path"),
    ] = None,
    base: Annotated[str | None, typer.Option(help="Base Git revision for range verification")] = None,
    head: Annotated[str | None, typer.Option(help="Head Git revision for range verification")] = None,
    branch: Annotated[
        str | None,
        typer.Option(help="Claim branch; defaults to the checked-out branch"),
    ] = None,
) -> None:
    """Verify repository changes against authenticated claims and protected paths."""
    try:
        repository = GitRepository.discover(repository_path)
        if branch is not None:
            repository.validate_branch(branch)
        settings = load_git_settings(repository.root, config_path)
        with LedgerClient(base_url=settings.server_url) as client:
            report = verify_repository(
                repository,
                settings,
                client,
                mode=mode,
                base=base,
                head=head,
                claim_branch=branch,
            )
    except LedgerUnavailableError as error:
        _fail(error, code=3)
    except (GitConfigError, GitError, LedgerClientError, ValueError) as error:
        _fail(error, code=2)
    typer.echo(json.dumps(report, indent=2, ensure_ascii=True))
    if not report["ok"]:
        raise typer.Exit(code=1)


@git_app.command("status")
def git_status(
    repository_path: Annotated[
        Path | None,
        typer.Option("--repo", help="Repository directory; defaults to the current directory"),
    ] = None,
) -> None:
    """Show the current branch and staged, unstaged, and untracked changes."""
    try:
        repository = GitRepository.discover(repository_path)
        report = {
            "repository": str(repository.root),
            "branch": repository.branch,
            "head": repository.head,
            "changed_files": [
                {"status": change.status, "path": change.path, "previous_path": change.previous_path}
                for change in repository.changed_files("all")
            ],
        }
    except GitError as error:
        _fail(error, code=2)
    typer.echo(json.dumps(report, indent=2, ensure_ascii=True))


@git_app.command("diff")
def git_diff(
    mode: Annotated[
        str,
        typer.Option(help="Changes to show: staged, worktree, or all"),
    ] = "all",
    base: Annotated[str | None, typer.Option(help="Base Git revision")] = None,
    head: Annotated[str | None, typer.Option(help="Head Git revision")] = None,
    repository_path: Annotated[
        Path | None,
        typer.Option("--repo", help="Repository directory; defaults to the current directory"),
    ] = None,
) -> None:
    """List changed paths using Git's NUL-delimited name-status output."""
    try:
        repository = GitRepository.discover(repository_path)
        changes = repository.changed_files(mode, base=base, head=head)
        report = {
            "repository": str(repository.root),
            "mode": "revision-range" if base is not None else mode,
            "changed_files": [
                {"status": change.status, "path": change.path, "previous_path": change.previous_path}
                for change in changes
            ],
        }
    except GitError as error:
        _fail(error, code=2)
    typer.echo(json.dumps(report, indent=2, ensure_ascii=True))


@git_app.command("reconcile")
def git_reconcile(
    base_branch: Annotated[
        str | None,
        typer.Option("--base", help="Base branch or revision; defaults to configured base_branch"),
    ] = None,
    branch: Annotated[
        str | None,
        typer.Option(help="Claim branch; defaults to the checked-out branch"),
    ] = None,
    repository_path: Annotated[
        Path | None,
        typer.Option("--repo", help="Repository directory; defaults to the current directory"),
    ] = None,
    config_path: Annotated[
        Path | None,
        typer.Option("--config", help="AgentVCS YAML configuration path"),
    ] = None,
) -> None:
    """Compare the current branch with its base and report claim/merge conflicts."""
    try:
        repository = GitRepository.discover(repository_path)
        settings = load_git_settings(repository.root, config_path)
        claim_branch = branch or repository.branch
        if claim_branch is not None:
            repository.validate_branch(claim_branch)
        base = base_branch or settings.base_branch
        analysis = repository.reconcile(base)
        with LedgerClient(base_url=settings.server_url) as client:
            verification = verify_repository(
                repository,
                settings,
                client,
                base=analysis.merge_base,
                head=analysis.head,
                claim_branch=claim_branch,
            )
        report = {
            "ok": verification["ok"] and analysis.conflict_state != "conflicts",
            "repository": str(repository.root),
            "branch": claim_branch,
            "base_branch": base,
            "merge_base": analysis.merge_base,
            "merge_conflict_state": analysis.conflict_state,
            "merge_conflicts": list(analysis.conflicts),
            "verification": verification,
        }
    except LedgerUnavailableError as error:
        _fail(error, code=3)
    except (GitConfigError, GitError, LedgerClientError, ValueError) as error:
        _fail(error, code=2)
    typer.echo(json.dumps(report, indent=2, ensure_ascii=True))
    if not report["ok"]:
        raise typer.Exit(code=1)


@hooks_app.command("install")
def install_hooks(
    repository_path: Annotated[
        Path | None,
        typer.Option("--repo", help="Repository directory; defaults to the current directory"),
    ] = None,
) -> None:
    """Install the AgentVCS pre-commit hook without discarding an existing hook."""
    try:
        repository = GitRepository.discover(repository_path)
        changed = install_precommit(repository)
    except (GitError, OSError, ValueError) as error:
        _fail(error, code=2)
    if changed:
        typer.echo(f"Installed AgentVCS pre-commit hook in {repository.hooks_directory()}")
        if (repository.hooks_directory() / "pre-commit.agentvcs-user").exists():
            typer.echo("Preserved the previous hook as pre-commit.agentvcs-user")
    else:
        typer.echo("AgentVCS pre-commit hook is already installed")


@hooks_app.command("uninstall")
def uninstall_hooks(
    repository_path: Annotated[
        Path | None,
        typer.Option("--repo", help="Repository directory; defaults to the current directory"),
    ] = None,
) -> None:
    """Remove only the unchanged AgentVCS pre-commit hook and restore any prior hook."""
    try:
        repository = GitRepository.discover(repository_path)
        changed = uninstall_precommit(repository)
    except (GitError, OSError, ValueError) as error:
        _fail(error, code=2)
    typer.echo(
        "Removed AgentVCS pre-commit hook"
        if changed
        else "AgentVCS pre-commit hook is not installed"
    )


@human_app.command("create")
def create_human_cmd(
    name: Annotated[str, typer.Option(help="Display name for the human account")],
) -> None:
    """Create a non-administrator human account and print its initial token once."""
    try:
        with _client() as client:
            result = client.request("POST", "/humans", json={"name": name})
    except LedgerClientError as error:
        _fail(error)
    typer.echo(f"Human ID: {result['id']}")
    typer.echo(f"Name: {result['name']}")
    typer.echo(f"Bearer token (store securely; shown once): {result['token']}")


@human_app.command("list")
def list_humans_cmd() -> None:
    """List registered human accounts without exposing token material."""
    try:
        with _client() as client:
            result = client.request("GET", "/humans")
    except LedgerClientError as error:
        _fail(error)
    typer.echo(json.dumps(result, indent=2))


@token_app.command("list")
def list_tokens_cmd(
    human_id: Annotated[str, typer.Option(help="Human ID whose token metadata to list")],
) -> None:
    """List token metadata (never plaintext tokens) for a human account."""
    try:
        with _client() as client:
            result = client.request("GET", f"/humans/{human_id}/tokens")
    except LedgerClientError as error:
        _fail(error)
    typer.echo(json.dumps(result, indent=2))


@token_app.command("create")
def create_token_cmd(
    human_id: Annotated[str, typer.Option(help="Human ID to issue an additional token for")],
    label: Annotated[str, typer.Option(help="Descriptive label for this token")] = "additional",
) -> None:
    """Issue an additional active bearer token for a human and print it once."""
    try:
        with _client() as client:
            result = client.request(
                "POST",
                f"/humans/{human_id}/tokens",
                json={"label": label},
            )
    except LedgerClientError as error:
        _fail(error)
    typer.echo(f"Token ID: {result['id']}")
    typer.echo(f"Human ID: {result['human_id']}")
    typer.echo(f"Label: {result['label']}")
    typer.echo(f"Bearer token (store securely; shown once): {result['token']}")


@token_app.command("rotate")
def rotate_token_cmd(
    human_id: Annotated[str, typer.Option(help="Human ID whose active tokens will be rotated")],
    label: Annotated[str, typer.Option(help="Label for the replacement token")] = "rotated",
    reason: Annotated[str, typer.Option(help="Audit reason for rotation")] = "rotated",
) -> None:
    """Atomically revoke all active tokens for a human and issue one replacement token."""
    try:
        with _client() as client:
            result = client.request(
                "POST",
                f"/humans/{human_id}/tokens/rotate",
                json={"label": label, "reason": reason},
            )
    except LedgerClientError as error:
        _fail(error)
    record = result["token_record"]
    typer.echo(f"Token ID: {record['id']}")
    typer.echo(f"Revoked token IDs: {', '.join(result['revoked_token_ids']) or 'none'}")
    typer.echo(f"Replacement token (store securely; shown once): {result['token']}")


@token_app.command("revoke")
def revoke_token_cmd(
    token_id: Annotated[str, typer.Argument(help="Token ID to revoke")],
    reason: Annotated[str, typer.Option(help="Audit reason for revocation")] = "revoked",
    allow_current: Annotated[
        bool,
        typer.Option("--allow-current", help="Allow revoking the token used for this request"),
    ] = False,
) -> None:
    """Revoke a compromised or unused human bearer token."""
    try:
        with _client() as client:
            result = client.request(
                "POST",
                f"/tokens/{token_id}/revoke",
                json={"reason": reason, "allow_current": allow_current},
            )
    except LedgerClientError as error:
        _fail(error)
    typer.echo(json.dumps(result, indent=2))


@token_app.command("audit")
def token_audit_cmd(
    limit: Annotated[int, typer.Option(min=1, max=500)] = 100,
) -> None:
    """Show recorded authentication and token lifecycle audit events."""
    try:
        with _client() as client:
            result = client.request("GET", "/auth/audit", params={"limit": limit})
    except LedgerClientError as error:
        _fail(error)
    typer.echo(json.dumps(result, indent=2))


@admin_app.command("recover-token")
def recover_admin_token_cmd(
    human_id: Annotated[
        str | None,
        typer.Option(help="Administrator human ID (optional if only one administrator exists)"),
    ] = None,
    database: Annotated[
        str | None,
        typer.Option(help="SQLite database path; defaults to AGENTVCS_DATABASE_PATH/URL"),
    ] = None,
    label: Annotated[str, typer.Option(help="Label for the recovered token")] = "recovery",
    keep_existing: Annotated[
        bool,
        typer.Option("--keep-existing", help="Keep prior tokens active instead of revoking them"),
    ] = False,
    confirm: Annotated[
        bool,
        typer.Option(
            "--confirm",
            help="Confirm recovery without a prompt (requires an explicit --database target)",
        ),
    ] = False,
) -> None:
    """Trusted local recovery: issue a new administrator token directly against SQLite or PostgreSQL."""
    backend, target_database = database_target(database)
    is_pg = backend == "postgresql"
    display_target = sanitize_url(target_database) if is_pg else target_database
    if confirm and database is None:
        _fail(
            ValueError(
                "--confirm requires an explicit --database target; without it, recovery may target "
                "a local database selected from environment defaults"
            )
        )
    if not is_pg and target_database != ":memory:" and not Path(target_database).expanduser().exists():
        _fail(
            ValueError(
                f"database does not exist at {target_database}; "
                "refusing to create an empty database during recovery"
            )
        )
    if not confirm:
        typer.confirm(
            f"Issue a new administrator token in {display_target}?",
            abort=True,
        )
    try:
        service = CoreService(create_repository(target_database))
        admin, token_record, token, revoked_ids = service.recover_admin_token(
            human_id=human_id,
            label=label,
            revoke_existing=not keep_existing,
        )
    except (AgentVCSError, sqlite3.Error, ValueError, RuntimeError) as error:
        _fail(error)
    typer.echo(f"Recovered administrator: {admin['name']} ({admin['id']})")
    typer.echo(f"Token ID: {token_record['id']}")
    typer.echo(f"Revoked token IDs: {', '.join(revoked_ids) or 'none'}")
    typer.echo(f"Administrator token (store securely; shown once): {token}")


@db_app.command("info")
def db_info_cmd(
    database: Annotated[
        str | None,
        typer.Option(help="Optional SQLite database path override to inspect"),
    ] = None,
) -> None:
    """Report the resolved database location and schema state without exposing secrets."""
    try:
        info = database_diagnostics(database)
    except ValueError as error:
        _fail(error)
    typer.echo(json.dumps(info, indent=2))


@db_app.command("backup")
def db_backup_cmd(
    output: Annotated[
        Path | None,
        typer.Option(help="Backup file or directory path; defaults to <db-dir>/backups/agentvcs-backup-<utc>.db"),
    ] = None,
    database: Annotated[
        str | None,
        typer.Option(help="Source SQLite database path; defaults to AGENTVCS_DATABASE_PATH/URL"),
    ] = None,
    keep: Annotated[
        int | None,
        typer.Option(min=1, help="Optional number of newest timestamped backups to retain (>= 1)"),
    ] = None,
) -> None:
    """Create and verify a consistent SQLite online backup."""
    try:
        backend, source = database_target(database)
        if backend == "postgresql":
            raise ValueError(
                "SQLite online backup is only supported for SQLite databases; use pg_dump for PostgreSQL"
            )
        report = create_sqlite_backup(source, output, keep=keep)
    except (FileExistsError, FileNotFoundError, sqlite3.Error, ValueError, OSError) as error:
        _fail(error)
    typer.echo(json.dumps(report, indent=2))


@db_app.command("verify-backup")
def db_verify_backup_cmd(
    backup_path: Annotated[Path, typer.Argument(help="Path to a SQLite backup file")],
) -> None:
    """Verify integrity, foreign keys, and schema migrations of a backup file."""
    try:
        report = verify_sqlite_backup(backup_path)
    except (FileNotFoundError, sqlite3.Error, ValueError) as error:
        _fail(error)
    typer.echo(json.dumps(report, indent=2))


@db_app.command("restore")
def db_restore_cmd(
    backup_path: Annotated[Path, typer.Argument(help="Verified SQLite backup file to restore")],
    database: Annotated[
        str | None,
        typer.Option(help="Target SQLite database path; defaults to AGENTVCS_DATABASE_PATH/URL"),
    ] = None,
    force: Annotated[
        bool,
        typer.Option("--force", help="Allow replacing an existing target database file"),
    ] = False,
    confirm: Annotated[
        bool,
        typer.Option("--confirm", help="Confirm restore operation without interactive prompt"),
    ] = False,
) -> None:
    """Restore a verified SQLite backup into a target database path."""
    backend, target = database_target(database)
    if backend == "postgresql":
        _fail(
            ValueError(
                "SQLite restore is only supported for SQLite databases; use pg_restore for PostgreSQL"
            )
        )
    if Path(target).expanduser().exists() and not force:
        _fail(
            FileExistsError(
                f"target database already exists at {target}; pass --force to replace it"
            )
        )
    if not confirm:
        typer.confirm(
            f"Restore backup {backup_path} to {target}?",
            abort=True,
        )
    try:
        report = restore_sqlite_backup(backup_path, target, force=force)
    except (FileExistsError, FileNotFoundError, sqlite3.Error, ValueError, OSError) as error:
        _fail(error)
    typer.echo(json.dumps(report, indent=2))


@mcp_app.command("doctor")
def mcp_doctor_cmd() -> None:
    """Validate MCP configuration, server readiness, authentication, and agent binding."""
    try:
        report = diagnose_mcp()
    except (LedgerClientError, ValueError) as error:
        _fail(error, code=2)
    typer.echo(json.dumps(report, indent=2))


@app.command("doctor")
def doctor_cmd(
    database: Annotated[
        str | None,
        typer.Option(help="Optional SQLite database path override"),
    ] = None,
    strict: Annotated[
        bool,
        typer.Option("--strict", help="Exit non-zero if API is unreachable or token/MCP is unconfigured"),
    ] = False,
) -> None:
    """Run safe local, database, API, auth, and MCP diagnostics without exposing secrets."""
    issues: list[str] = []
    git_version: str | None = None
    try:
        git_proc = subprocess.run(
            ["git", "--version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if git_proc.returncode == 0:
            git_version = git_proc.stdout.strip()
        else:
            issues.append("git executable returned non-zero status")
    except OSError:
        issues.append("git executable not found on PATH")

    try:
        db_info = database_diagnostics(database)
        if db_info["configuration_conflict"]:
            issues.append("database configuration conflict between AGENTVCS_DATABASE_PATH and AGENTVCS_DATABASE_URL")
        if db_info.get("backend") == "postgresql":
            if db_info.get("postgres_driver_available") is False:
                issues.append("PostgreSQL backend configured but psycopg driver is not installed")
            elif strict and db_info.get("postgres_reachable") is False:
                issues.append("configured PostgreSQL database is unreachable")
    except ValueError as error:
        db_info = {"error": str(error)}
        issues.append(f"invalid database configuration: {error}")

    server_url = sanitize_url(os.environ.get("AGENTVCS_SERVER_URL", "http://127.0.0.1:8000"))
    api_info: dict[str, object] = {"server_url": server_url, "reachable": False}
    if server_url:
        try:
            with httpx.Client(base_url=server_url, timeout=3.0) as http:
                health_resp = http.get("/healthz")
                ready_resp = http.get("/readyz")
                api_info["reachable"] = True
                api_info["healthz_status"] = health_resp.status_code
                api_info["readyz_status"] = ready_resp.status_code
                try:
                    api_info["readyz"] = ready_resp.json()
                except ValueError:
                    api_info["readyz"] = None
                if ready_resp.status_code != 200:
                    issues.append(f"API /readyz returned HTTP {ready_resp.status_code}")
        except httpx.HTTPError as error:
            api_info["error"] = str(error)
            if strict:
                issues.append(f"API server unreachable at {server_url}")
    else:
        issues.append("AGENTVCS_SERVER_URL is not a valid HTTP(S) URL")

    token_set = bool(os.environ.get("AGENTVCS_TOKEN"))
    auth_info: dict[str, object] = {"token_configured": token_set}
    if token_set and api_info.get("reachable"):
        try:
            with _client() as client:
                identity = client.request("GET", "/auth/me")
            auth_info["authenticated"] = True
            auth_info["human_id"] = identity["id"]
            auth_info["is_admin"] = bool(identity["is_admin"])
        except LedgerClientError as error:
            auth_info["authenticated"] = False
            auth_info["error"] = str(error)
            issues.append(f"authentication check failed: {error}")
    elif strict and not token_set:
        issues.append("AGENTVCS_TOKEN is not set")

    mcp_info: dict[str, object] = {"status": "skipped"}
    try:
        mcp_settings = load_config()
    except MCPConfigError as error:
        mcp_info["reason"] = str(error)
        if strict:
            issues.append(f"MCP configuration incomplete: {error}")
    else:
        if api_info.get("reachable"):
            try:
                mcp_report = diagnose_mcp(mcp_settings)
                mcp_info = {"status": "ok", "agent_session_id": mcp_report["agent_session_id"], "project_id": mcp_report["project_id"]}
            except (LedgerClientError, ValueError) as error:
                mcp_info = {"status": "error", "error": str(error)}
                issues.append(f"MCP diagnostic failed: {error}")
        else:
            mcp_info = {"status": "deferred", "reason": "API server not reachable"}

    report = {
        "ok": not issues,
        "runtime": {
            "avcs_version": __version__,
            "python_version": platform.python_version(),
            "git": git_version,
        },
        "database": db_info,
        "api": api_info,
        "auth": auth_info,
        "mcp": mcp_info,
        "issues": issues,
    }
    typer.echo(json.dumps(report, indent=2))
    if issues:
        raise typer.Exit(code=1)


if __name__ == "__main__":
    app()
