"""End-to-end MCP stdio tests against one shared FastAPI/SQLite ledger."""

import asyncio
from contextlib import AsyncExitStack
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time

import httpx
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from server.main import create_app
from server.models.schemas import ProjectCreate

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _git(root: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments],
        cwd=root,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ).stdout.strip()


def _start_api(database: Path) -> tuple[uvicorn.Server, threading.Thread, str]:
    application = create_app(str(database))
    server = uvicorn.Server(
        uvicorn.Config(
            application,
            host="127.0.0.1",
            port=_free_port(),
            log_level="critical",
            access_log=False,
        )
    )
    server.install_signal_handlers = lambda: None
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.config.port}"
    for _ in range(100):
        if server.started:
            return server, thread, base_url
        if not thread.is_alive():
            raise RuntimeError("FastAPI test server exited before starting")
        time.sleep(0.05)
    server.should_exit = True
    thread.join(timeout=5)
    raise RuntimeError("FastAPI test server did not start")


def _server_env(
    *,
    base_url: str,
    project_id: str,
    token: str,
    tool: str,
    label: str,
) -> dict[str, str]:
    inherited_keys = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE")
    env = {key: os.environ[key] for key in inherited_keys if key in os.environ}
    env.update(
        {
            "AGENTVCS_SERVER_URL": base_url,
            "AGENTVCS_PROJECT_ID": project_id,
            "AGENTVCS_TOKEN": token,
            "AGENTVCS_TOOL": tool,
            "AGENTVCS_AGENT_LABEL": label,
        }
    )
    return env


async def _connect_mcp(stack: AsyncExitStack, env: dict[str, str]) -> ClientSession:
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "agentvcs_mcp.server"],
        env=env,
        cwd=PROJECT_ROOT,
    )
    read_stream, write_stream = await stack.enter_async_context(stdio_client(parameters))
    session = ClientSession(read_stream, write_stream)
    await stack.enter_async_context(session)
    await session.initialize()
    return session


async def _call(session: ClientSession, name: str, arguments: dict | None = None) -> dict | str:
    response = await session.call_tool(name, arguments or {})
    assert not response.isError, f"{name} returned MCP error: {response.content!r}"
    structured = getattr(response, "structuredContent", None)
    if structured is not None:
        return structured
    for item in response.content:
        if getattr(item, "type", None) == "text":
            try:
                return json.loads(item.text)
            except json.JSONDecodeError:
                return item.text
    raise AssertionError(f"{name} returned no readable tool result")


def _run_cli_error(
    *,
    base_url: str,
    project_id: str,
    token: str | None,
    label: str,
) -> subprocess.CompletedProcess[str]:
    env = _server_env(
        base_url=base_url,
        project_id=project_id,
        token=token or "",
        tool="custom",
        label=label,
    )
    if token is None:
        env.pop("AGENTVCS_TOKEN", None)
    return subprocess.run(
        [sys.executable, "-m", "agentvcs_mcp.server"],
        cwd=PROJECT_ROOT,
        env=env,
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )


def test_mcp_two_agent_stdio_scenario_tools_auth_lease_and_shared_database(tmp_path, monkeypatch):
    database = tmp_path / "mcp-ledger.db"
    application = create_app(str(database))
    service = application.state.service
    _admin, admin_token = service.create_human("Admin", is_admin=True)
    _human_a, token_a = service.create_human("Agent A")
    _human_b, token_b = service.create_human("Agent B")
    project = service.create_project(ProjectCreate(name="mcp-demo"), _admin["id"])
    service.add_project_member(project.id, _human_a["id"], _admin["id"])
    service.add_project_member(project.id, _human_b["id"], _admin["id"])
    repository_root = tmp_path / "repositories"
    checkout = repository_root / project.id
    shutil.copytree(PROJECT_ROOT / "demo" / "sample_project" / "src", checkout / "src")
    _git(checkout, "init", "-b", "main")
    _git(checkout, "config", "user.email", "agentvcs-test@example.test")
    _git(checkout, "config", "user.name", "AgentVCS test")
    _git(checkout, "add", ".")
    _git(checkout, "commit", "-m", "Sample service baseline")
    _git(checkout, "checkout", "-b", "feature")
    auth_file = checkout / "src" / "auth.py"
    auth_file.write_text(
        auth_file.read_text(encoding="utf-8") + "\n# Feature branch authentication work.\n",
        encoding="utf-8",
    )
    _git(checkout, "add", "src/auth.py")
    _git(checkout, "commit", "-m", "Update authentication")
    _git(checkout, "checkout", "main")
    (checkout / "README.md").write_text("Sample service on main.\n", encoding="utf-8")
    _git(checkout, "add", "README.md")
    _git(checkout, "commit", "-m", "Update main documentation")
    monkeypatch.setenv("AGENTVCS_REPOSITORIES_ROOT", str(repository_root))
    server, thread, base_url = _start_api(database)
    try:
        with httpx.Client(base_url=base_url, timeout=5) as api:
            unauthorized = _run_cli_error(
                base_url=base_url,
                project_id=project.id,
                token=None,
                label="missing-token",
            )
            assert unauthorized.returncode == 2
            assert "AGENTVCS_TOKEN" in unauthorized.stderr

            invalid_token = _run_cli_error(
                base_url=base_url,
                project_id=project.id,
                token="not-a-valid-token",
                label="invalid-token",
            )
            assert invalid_token.returncode == 2
            assert "Invalid bearer token" in invalid_token.stderr
            assert "not-a-valid-token" not in invalid_token.stderr

            invalid_project = _run_cli_error(
                base_url=base_url,
                project_id="p_not-a-member",
                token=token_a,
                label="invalid-project",
            )
            assert invalid_project.returncode == 2
            assert "does not exist" in invalid_project.stderr

            async def scenario() -> None:
                async with AsyncExitStack() as stack:
                    agent_a = await _connect_mcp(
                        stack,
                        _server_env(
                            base_url=base_url,
                            project_id=project.id,
                            token=token_a,
                            tool="codex",
                            label="agent-a",
                        ),
                    )
                    agent_b = await _connect_mcp(
                        stack,
                        _server_env(
                            base_url=base_url,
                            project_id=project.id,
                            token=token_b,
                            tool="claude_code",
                            label="agent-b",
                        ),
                    )

                    tools = await agent_a.list_tools()
                    tool_names = {tool.name for tool in tools.tools}
                    assert tool_names == {
                        "get_ledger",
                        "claim",
                        "check",
                        "declare_interface_change",
                        "inbox",
                        "release",
                        "log_decision",
                        "get_brief",
                        "heartbeat",
                        "analyze_repository",
                        "get_dependencies",
                        "get_blast_radius",
                        "get_contract_changes",
                        "forecast_merge",
                        "get_agent_reliability",
                        "replay_events",
                        "get_situational_brief",
                        "get_coordination_risks",
                        "get_analysis_graph",
                        "get_api_consumers",
                        "get_contract_compatibility",
                        "get_pre_claim_context",
                        "create_execution_plan",
                        "get_execution_plan",
                        "preview_execution_plan",
                        "approve_execution_plan",
                        "pause_execution_plan",
                        "resume_execution_plan",
                        "cancel_execution_plan",
                        "get_ready_tasks",
                        "get_task_status",
                        "report_task_progress",
                        "submit_task_for_review",
                        "get_agent_capabilities",
                        "recommend_task_assignment",
                        "assign_task",
                        "get_orchestration_risks",
                        "get_recovery_recommendations",
                    }
                    claim_tool = next(tool for tool in tools.tools if tool.name == "claim")
                    assert "agent_id" not in claim_tool.inputSchema["properties"]
                    assert "project_id" not in claim_tool.inputSchema["properties"]
                    pre_claim_tool = next(
                        tool for tool in tools.tools if tool.name == "get_pre_claim_context"
                    )
                    assert "agent_id" not in pre_claim_tool.inputSchema["properties"]
                    assert "project_id" not in pre_claim_tool.inputSchema["properties"]
                    progress_tool = next(
                        tool for tool in tools.tools if tool.name == "report_task_progress"
                    )
                    assert "agent_id" not in progress_tool.inputSchema["properties"]
                    assert "project_id" not in progress_tool.inputSchema["properties"]

                    ledger_a = await _call(agent_a, "get_ledger")
                    ledger_b = await _call(agent_b, "get_ledger")
                    assert ledger_a["ok"] and ledger_b["ok"]
                    assert ledger_a["result"]["project_id"] == project.id
                    initial_reliability = await _call(agent_a, "get_agent_reliability")
                    assert initial_reliability["ok"]
                    assert initial_reliability["result"]["score"] is None
                    event_replay = await _call(agent_a, "replay_events", {"limit": 50})
                    assert event_replay["ok"]
                    assert event_replay["result"]["state"]["historical"] is True
                    situational = await _call(
                        agent_a,
                        "get_situational_brief",
                        {"task": "inspect auth", "paths": ["src/auth.py"], "detail_level": "compact"},
                    )
                    assert situational["ok"]
                    assert situational["result"]["agent_id"]
                    coordination = await _call(agent_a, "get_coordination_risks")
                    assert coordination["ok"]
                    forecast = await _call(
                        agent_a,
                        "forecast_merge",
                        {"source_branch": "missing-feature", "target_branch": "main"},
                    )
                    assert forecast["ok"]
                    assert forecast["result"]["status"] == "unknown"
                    agent_b_id = next(
                        agent["id"]
                        for agent in ledger_b["result"]["agents"]
                        if agent["label"] == "agent-b"
                    )

                    claimed_a = await _call(
                        agent_a,
                        "claim",
                        {
                            "paths": ["src/auth.py"],
                            "intent": "Implement authentication",
                            "lease_seconds": 30,
                        },
                    )
                    assert claimed_a["ok"]
                    claim_a = claimed_a["result"]
                    assert claim_a["status"] == "granted"
                    assert claim_a["paths"] == ["src/auth.py"]
                    assert claim_a["lease_expires_at"]

                    merge_forecast = await _call(
                        agent_a,
                        "forecast_merge",
                        {"source_branch": "feature", "target_branch": "main"},
                    )
                    assert merge_forecast["ok"]
                    assert merge_forecast["result"]["status"] == "complete"
                    verify_env = _server_env(
                        base_url=base_url,
                        project_id=project.id,
                        token=token_a,
                        tool="codex",
                        label="agent-a",
                    )
                    verified = subprocess.run(
                        [
                            sys.executable,
                            "-m",
                            "cli.main",
                            "verify",
                            "--repo",
                            str(checkout),
                            "--branch",
                            "feature",
                            "--base",
                            "main",
                            "--head",
                            "feature",
                            "--mode",
                            "all",
                        ],
                        cwd=PROJECT_ROOT,
                        env=verify_env,
                        text=True,
                        capture_output=True,
                        timeout=15,
                        check=False,
                    )
                    assert verified.returncode == 0, verified.stderr
                    assert json.loads(verified.stdout)["ok"] is True

                    rest_claims = api.get(
                        "/claims",
                        params={"project_id": project.id},
                        headers={"Authorization": f"Bearer {token_a}"},
                    ).json()["claims"]
                    assert any(claim["id"] == claim_a["claim_id"] for claim in rest_claims)

                    check_b = await _call(agent_b, "check", {"paths": ["src/auth.py"]})
                    assert check_b["ok"]
                    assert check_b["result"]["allowed"] is False
                    assert check_b["result"]["conflicts"][0]["held_by"]["agent"] != ""

                    claimed_b_elsewhere = await _call(
                        agent_b,
                        "claim",
                        {
                            "paths": ["src/api.py"],
                            "intent": "Update authentication caller",
                        },
                    )
                    assert claimed_b_elsewhere["ok"]
                    assert claimed_b_elsewhere["result"]["status"] == "granted"
                    claim_b = claimed_b_elsewhere["result"]["claim_id"]

                    baseline = await _call(agent_a, "analyze_repository")
                    assert baseline["ok"]
                    assert baseline["result"]["file_count"] >= 4
                    dependencies = await _call(
                        agent_b,
                        "get_dependencies",
                        {"path": "src/api.py"},
                    )
                    assert dependencies["ok"]
                    assert any(
                        dependency["target_path"] == "src/auth.py"
                        for dependency in dependencies["result"]["dependencies"]
                    )

                    bounded_graph = await _call(
                        agent_b,
                        "get_analysis_graph",
                        {"language": "python", "limit": 10, "offset": 0},
                    )
                    assert bounded_graph["ok"]
                    assert bounded_graph["result"]["languages"].get("python", 0) >= 1

                    api_consumers = await _call(agent_b, "get_api_consumers")
                    assert api_consumers["ok"]
                    assert "endpoints" in api_consumers["result"]

                    compat = await _call(agent_b, "get_contract_compatibility")
                    assert compat["ok"]
                    assert "summary" in compat["result"]

                    pre_ctx = await _call(
                        agent_b,
                        "get_pre_claim_context",
                        {"paths": ["src/auth.py"]},
                    )
                    assert pre_ctx["ok"]
                    assert pre_ctx["result"]["safe_to_claim"] is False
                    assert pre_ctx["result"]["hard_conflicts"]

                    orch_plan = await _call(
                        agent_a,
                        "create_execution_plan",
                        {"goal": "Build backend API endpoint and tests", "request_approval": True},
                    )
                    assert orch_plan["ok"]
                    plan_id = orch_plan["result"]["id"]
                    assert orch_plan["result"]["status"] == "pending_approval"
                    # Non-admin MCP session A cannot activate plan without admin approval
                    unapproved_activate = await _call(agent_a, "approve_execution_plan", {"plan_id": plan_id})
                    assert unapproved_activate["ok"] is False
                    caps = await _call(agent_a, "get_agent_capabilities")
                    assert caps["ok"] and len(caps["result"]) >= 2
                    orch_risks = await _call(agent_a, "get_orchestration_risks", {"plan_id": plan_id})
                    assert orch_risks["ok"] and "integration_risks" in orch_risks["result"]
                    recovery = await _call(agent_a, "get_recovery_recommendations")
                    assert recovery["ok"] and "alerts" in recovery["result"]

                    contract = await _call(
                        agent_a,
                        "declare_interface_change",
                        {
                            "target": "src/auth.py:get_current_user",
                            "kind": "signature",
                            "before": "get_current_user(token) -> User",
                            "after": "get_current_user(request) -> User | None",
                            "expected_impact": "Callers must handle a missing user.",
                            "claim_id": claim_a["claim_id"],
                        },
                    )
                    assert contract["ok"]
                    contract_id = contract["result"]["id"]

                    inbox_b = await _call(agent_b, "inbox", {"mark_read": False})
                    assert inbox_b["ok"]
                    assert any(
                        notice["kind"] == "contract_change"
                        and notice["payload"]["contract_id"] == contract_id
                        for notice in inbox_b["result"]["notices"]
                    )
                    assert any(
                        event["type"] == "notice.created"
                        and event["agent_id"] == agent_b_id
                        for event in inbox_b["result"]["coordination_events"]
                    )

                    decision = await _call(
                        agent_b,
                        "log_decision",
                        {
                            "title": "Handle optional user",
                            "description": "Check for None before using the current user.",
                            "reasoning": "The auth contract now permits missing users.",
                            "related_files": ["src/api.py"],
                        },
                    )
                    assert decision["ok"]
                    assert decision["result"]["agent_id"]
                    assert decision["result"]["created_at"]

                    brief = await _call(
                        agent_b,
                        "get_brief",
                        {"task": "Update the auth caller", "paths": ["src/auth.py"]},
                    )
                    assert brief["ok"]
                    assert "Path check: not available" in brief["result"]
                    assert "Recent interface changes" in brief["result"]
                    assert "Handle optional user" in brief["result"]

                    (checkout / "src" / "auth.py").write_text(
                        "def get_current_user(token: str, include_guest: bool) -> User:\n    return token\n",
                        encoding="utf-8",
                    )
                    updated_analysis = await _call(agent_a, "analyze_repository")
                    assert updated_analysis["ok"]
                    assert any(
                        change["breaking"]
                        for change in updated_analysis["result"]["contract_changes"]
                    )
                    dashboard = api.get(
                        "/dashboard/overview",
                        params={"project_id": project.id},
                        headers={"Authorization": f"Bearer {token_a}"},
                    )
                    assert dashboard.status_code == 200
                    assert dashboard.json()["project"]["id"] == project.id
                    blast = await _call(
                        agent_b,
                        "get_blast_radius",
                        {"changed_paths": ["src/auth.py"], "depth": 3},
                    )
                    assert blast["ok"]
                    assert any(
                        item["path"] == "src/api.py"
                        for item in blast["result"]["affected_files"]
                    )
                    changes = await _call(agent_b, "get_contract_changes")
                    assert changes["ok"]
                    assert any(change["breaking"] for change in changes["result"]["changes"])
                    analyzed_inbox = await _call(
                        agent_b,
                        "inbox",
                        {"mark_read": False, "unread_only": False},
                    )
                    assert any(
                        notice["kind"] == "interface_change_detected"
                        for notice in analyzed_inbox["result"]["notices"]
                    )
                    updated_brief = await _call(
                        agent_b,
                        "get_brief",
                        {"task": "Update auth caller", "paths": ["src/auth.py"]},
                    )
                    assert "Static dependency impact: src/api.py" in updated_brief["result"]

                    heartbeat = await _call(
                        agent_a,
                        "heartbeat",
                        {"claim_id": claim_a["claim_id"], "lease_seconds": 60},
                    )
                    assert heartbeat["ok"]
                    assert heartbeat["result"]["status"] == "active"

                    unauthorized_release = await _call(
                        agent_b,
                        "release",
                        {"claim_id": claim_a["claim_id"], "summary": "try another agent"},
                    )
                    assert unauthorized_release["ok"] is False
                    assert "403" in unauthorized_release["error"]

                    races = await asyncio.gather(
                        _call(
                            agent_a,
                            "claim",
                            {"paths": ["src/race.py"], "intent": "Concurrent A"},
                        ),
                        _call(
                            agent_b,
                            "claim",
                            {"paths": ["src/race.py"], "intent": "Concurrent B"},
                        ),
                    )
                    race_statuses = [race["result"]["status"] for race in races]
                    assert race_statuses.count("granted") == 1
                    assert race_statuses.count("contested") == 1
                    with service.repository.read() as connection:
                        active_race_claims = connection.execute(
                            """SELECT COUNT(DISTINCT claims.id)
                               FROM claims
                               JOIN claim_paths ON claim_paths.claim_id = claims.id
                               WHERE claims.project_id = ? AND claims.status = 'active'
                                 AND claim_paths.path = 'src/race.py'""",
                            (project.id,),
                        ).fetchone()[0]
                    assert active_race_claims == 1
                    winner_index = race_statuses.index("granted")
                    winner_session = (agent_a, agent_b)[winner_index]
                    winner_claim = races[winner_index]["result"]["claim_id"]
                    await _call(
                        winner_session,
                        "release",
                        {"claim_id": winner_claim, "summary": "Concurrent test cleanup"},
                    )

                    released_a = await _call(
                        agent_a,
                        "release",
                        {"claim_id": claim_a["claim_id"], "summary": "Authentication complete"},
                    )
                    assert released_a["ok"]
                    claimed_b_auth = await _call(
                        agent_b,
                        "claim",
                        {
                            "paths": ["src/auth.py"],
                            "intent": "Adapt to new authentication interface",
                        },
                    )
                    assert claimed_b_auth["ok"]
                    assert claimed_b_auth["result"]["status"] == "granted"
                    assert claim_b != claimed_b_auth["result"]["claim_id"]

                    released_b = await _call(
                        agent_b,
                        "release",
                        {
                            "claim_id": claimed_b_auth["result"]["claim_id"],
                            "summary": "Caller adapted",
                        },
                    )
                    assert released_b["ok"]
                    final_replay = await _call(agent_a, "replay_events", {"limit": 100})
                    assert final_replay["ok"]
                    assert any(
                        event["type"] == "decision.logged"
                        for event in final_replay["result"]["events"]
                    )
                    released_heartbeat = await _call(
                        agent_b,
                        "heartbeat",
                        {"claim_id": claimed_b_auth["result"]["claim_id"]},
                    )
                    assert released_heartbeat["ok"] is False

                    short_lease = await _call(
                        agent_b,
                        "claim",
                        {
                            "paths": ["src/short-lease.py"],
                            "intent": "Verify expiration",
                            "lease_seconds": 1,
                        },
                    )
                    assert short_lease["ok"]
                    await asyncio.sleep(1.1)
                    expired_contract = await _call(
                        agent_b,
                        "declare_interface_change",
                        {
                            "target": "src/short-lease.py",
                            "kind": "other",
                            "before": "old",
                            "after": "new",
                            "expected_impact": "Expired claims cannot authorize declarations.",
                            "claim_id": short_lease["result"]["claim_id"],
                        },
                    )
                    assert expired_contract["ok"] is False
                    expired_heartbeat = await _call(
                        agent_b,
                        "heartbeat",
                        {"claim_id": short_lease["result"]["claim_id"]},
                    )
                    assert expired_heartbeat["ok"] is False
                    check_after_expiry = await _call(
                        agent_a,
                        "check",
                        {"paths": ["src/short-lease.py"]},
                    )
                    assert check_after_expiry["ok"]
                    assert check_after_expiry["result"]["allowed"] is True

            asyncio.run(scenario())

            database_counts = service.repository.read()
            with database_counts as connection:
                assert connection.execute("SELECT COUNT(*) FROM contracts").fetchone()[0] == 1
                assert connection.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 1
                assert connection.execute("SELECT COUNT(*) FROM agents").fetchone()[0] == 2
                assert connection.execute("SELECT COUNT(*) FROM events").fetchone()[0] > 10
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        assert not thread.is_alive()
