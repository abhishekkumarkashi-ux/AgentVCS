"""Typer command-line interface for the AgentVCS ledger."""

import json
import sqlite3
from pathlib import Path
from typing import Annotated

import pathspec
import typer

from cli.client import LedgerClient, LedgerClientError
from server.config import database_path
from server.models.schemas import AgentCreate, ClaimCheck, ClaimCreate, ProjectCreate
from server.services.core import AgentVCSError, CoreService
from server.services.paths import normalize_path
from server.storage.sqlite_repo import SQLiteRepository

app = typer.Typer(help="Coordinate AI coding agents through the AgentVCS ledger.")
agent_app = typer.Typer(help="Register and manage agent sessions.")
project_app = typer.Typer(help="Register projects in the shared ledger.")
app.add_typer(agent_app, name="agent")
app.add_typer(project_app, name="project")


def _client() -> LedgerClient:
    return LedgerClient()


def _fail(error: Exception) -> None:
    typer.echo(f"avcs: {error}", err=True)
    raise typer.Exit(code=1)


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
