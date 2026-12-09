"""Typer command-line interface for the AgentVCS ledger."""

import json
import sqlite3
from pathlib import Path
from typing import Annotated

import pathspec
import typer

from cli.client import LedgerClient, LedgerClientError, LedgerUnavailableError
from cli.git_config import GitConfigError, load_git_settings
from cli.hooks import install_precommit, uninstall_precommit
from server.config import database_path
from server.models.schemas import AgentCreate, ClaimCheck, ClaimCreate, ProjectCreate
from server.services.core import AgentVCSError, CoreService
from server.services.paths import normalize_path
from server.integrations.git import GitError, GitRepository
from server.storage.sqlite_repo import SQLiteRepository
from cli.verification import verify_repository

app = typer.Typer(help="Coordinate AI coding agents through the AgentVCS ledger.")
agent_app = typer.Typer(help="Register and manage agent sessions.")
project_app = typer.Typer(help="Register projects in the shared ledger.")
git_app = typer.Typer(help="Inspect and reconcile Git changes with the AgentVCS ledger.")
hooks_app = typer.Typer(help="Install and remove AgentVCS Git hooks.")
app.add_typer(agent_app, name="agent")
app.add_typer(project_app, name="project")
app.add_typer(git_app, name="git")
app.add_typer(hooks_app, name="hooks")


def _client() -> LedgerClient:
    return LedgerClient()


def _fail(error: Exception, *, code: int = 1) -> None:
    typer.echo(f"avcs: {error}", err=True)
    raise typer.Exit(code=code)


def _expand_paths(paths: list[str]) -> list[str]:
    expanded: list[str] = []
    for path in paths:
        if not any(char in path for char in "*?["):
            expanded.append(normalize_path(path))
            continue
        spec = pathspec.PathSpec.from_lines("gitignore", [path])
        matches = sorted(normalize_path(match) for match in spec.match_tree_files(Path.cwd()))
        if not matches:
            raise ValueError(f"path pattern matched no files: {path}")
        expanded.extend(matches)
    return expanded


@app.command("init")
def init_ledger(
    project_name: Annotated[str, typer.Option(help="Name of the initial project")] = "local-project",
    human_name: Annotated[str, typer.Option(help="Name of the initial administrator")] = "Administrator",
    database: Annotated[str | None, typer.Option(help="SQLite path; defaults to AGENTVCS_DATABASE_URL")] = None,
) -> None:
    """Create the local database, initial administrator, and first project."""
    try:
        service = CoreService(SQLiteRepository(database or database_path()))
        human, token, project = service.initialize(project_name, human_name)
    except (AgentVCSError, sqlite3.Error, ValueError) as error:
        _fail(error)
    typer.echo(f"Initialized AgentVCS database at {database or database_path()}")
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


if __name__ == "__main__":
    app()
