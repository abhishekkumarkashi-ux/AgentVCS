"""Reproducible scripted two-session MCP backend/frontend demonstration.

Note: This script uses two independent official MCP SDK stdio client processes
driven by deterministic scripted steps (not autonomous LLM reasoning).
"""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any

import uvicorn
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from server.main import create_app
from server.models.schemas import ProjectCreate
from server.services.core import CoreService

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ).stdout.strip()


def _start_server(database: Path) -> tuple[uvicorn.Server, threading.Thread, str]:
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
    url = f"http://127.0.0.1:{server.config.port}"
    for _ in range(100):
        if server.started:
            return server, thread, url
        if not thread.is_alive():
            raise RuntimeError("AgentVCS demo server exited before starting")
        time.sleep(0.05)
    server.should_exit = True
    thread.join(timeout=5)
    raise RuntimeError("AgentVCS demo server timed out starting")


def _mcp_env(base_url: str, project_id: str, token: str, tool: str, label: str) -> dict[str, str]:
    keep = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE", "HOME")
    env = {k: os.environ[k] for k in keep if k in os.environ}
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


async def _call_tool(session: ClientSession, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    res = await session.call_tool(name, args or {})
    if res.isError:
        raise RuntimeError(f"MCP tool {name} failed: {res.content!r}")
    structured = getattr(res, "structuredContent", None)
    if structured is not None:
        return structured
    for item in res.content:
        if getattr(item, "type", None) == "text":
            return json.loads(item.text)
    raise RuntimeError(f"MCP tool {name} returned no JSON content")


def _seed_sample_fullstack_repo(checkout: Path) -> None:
    (checkout / "src").mkdir(parents=True)
    (checkout / "tests").mkdir(parents=True)
    (checkout / "src" / "__init__.py").write_text("", encoding="utf-8")
    (checkout / "src" / "models.py").write_text(
        "from dataclasses import dataclass\n\n\n"
        "@dataclass(frozen=True)\n"
        "class UserProfile:\n"
        "    id: str\n"
        "    name: str\n",
        encoding="utf-8",
    )
    (checkout / "src" / "api.py").write_text(
        "from src.models import UserProfile\n\n\n"
        "def get_user_profile(user_id: str) -> dict[str, str]:\n"
        "    user = UserProfile(id=user_id, name='Asha')\n"
        "    return {'id': user.id, 'name': user.name}\n",
        encoding="utf-8",
    )
    (checkout / "src" / "frontend.py").write_text(
        "from src.api import get_user_profile\n\n\n"
        "def render_user_badge(user_id: str) -> str:\n"
        "    profile = get_user_profile(user_id)\n"
        "    return f\"{profile['name']} ({profile['id']})\"\n",
        encoding="utf-8",
    )
    (checkout / "tests" / "test_integration.py").write_text(
        "from src.frontend import render_user_badge\n\n\n"
        "def test_render_user_badge():\n"
        "    assert render_user_badge('u1') == 'Asha (u1)'\n",
        encoding="utf-8",
    )
    _git(checkout, "init", "-b", "main")
    _git(checkout, "config", "user.email", "demo@example.test")
    _git(checkout, "config", "user.name", "AgentVCS Demo")
    _git(checkout, "add", ".")
    _git(checkout, "commit", "-m", "Initial backend + frontend baseline")


async def _run_mcp_workflow(
    base_url: str,
    project_id: str,
    token_a: str,
    token_b: str,
    checkout: Path,
) -> dict[str, Any]:
    async with AsyncExitStack() as stack:
        params_a = StdioServerParameters(
            command=sys.executable,
            args=["-m", "agentvcs_mcp.server"],
            env=_mcp_env(base_url, project_id, token_a, "codex", "backend-agent"),
            cwd=PROJECT_ROOT,
        )
        params_b = StdioServerParameters(
            command=sys.executable,
            args=["-m", "agentvcs_mcp.server"],
            env=_mcp_env(base_url, project_id, token_b, "claude_code", "frontend-agent"),
            cwd=PROJECT_ROOT,
        )
        ra, wa = await stack.enter_async_context(stdio_client(params_a))
        session_a = await stack.enter_async_context(ClientSession(ra, wa))
        await session_a.initialize()

        rb, wb = await stack.enter_async_context(stdio_client(params_b))
        session_b = await stack.enter_async_context(ClientSession(rb, wb))
        await session_b.initialize()

        # 1. Both retrieve shared situational briefs
        brief_a = await _call_tool(
            session_a,
            "get_situational_brief",
            {"task": "Add role field to user profile API", "paths": ["src/api.py", "src/models.py"]},
        )
        brief_b = await _call_tool(
            session_b,
            "get_situational_brief",
            {"task": "Render user role in frontend badge", "paths": ["src/frontend.py"]},
        )
        assert brief_a["ok"] and brief_b["ok"]

        # 2. Agent A claims backend files; Agent B claims frontend file
        claim_a = await _call_tool(
            session_a,
            "claim",
            {
                "paths": ["src/models.py", "src/api.py"],
                "intent": "Add role attribute to UserProfile and get_user_profile",
                "branch": "feature/backend-role",
            },
        )
        assert claim_a["ok"] and claim_a["result"]["status"] == "granted"
        claim_a_id = claim_a["result"]["claim_id"]

        claim_b = await _call_tool(
            session_b,
            "claim",
            {
                "paths": ["src/frontend.py", "tests/test_integration.py"],
                "intent": "Render user role in frontend badge",
                "branch": "feature/frontend-role",
            },
        )
        assert claim_b["ok"] and claim_b["result"]["status"] == "granted"
        claim_b_id = claim_b["result"]["claim_id"]

        # 2a. Both independent agents renew their own time-bounded leases.
        heartbeat_a = await _call_tool(
            session_a,
            "heartbeat",
            {"claim_id": claim_a_id, "lease_seconds": 1800},
        )
        heartbeat_b = await _call_tool(
            session_b,
            "heartbeat",
            {"claim_id": claim_b_id, "lease_seconds": 1800},
        )
        assert heartbeat_a["ok"] and heartbeat_a["result"]["status"] == "active"
        assert heartbeat_b["ok"] and heartbeat_b["result"]["status"] == "active"
        assert heartbeat_a["result"]["lease_expires_at"]
        assert heartbeat_b["result"]["lease_expires_at"]

        # 3. Conflicting claim by Agent B on src/api.py is rejected
        conflict_b = await _call_tool(
            session_b,
            "claim",
            {"paths": ["src/api.py"], "intent": "Attempt uncoordinated edit on backend API"},
        )
        assert conflict_b["ok"] and conflict_b["result"]["status"] == "contested"

        # 4. Run AST dependency analysis & blast radius
        analysis = await _call_tool(session_a, "analyze_repository")
        assert analysis["ok"] and analysis["result"]["file_count"] >= 4
        blast = await _call_tool(
            session_b,
            "get_blast_radius",
            {"changed_paths": ["src/api.py"], "depth": 3},
        )
        assert blast["ok"]
        affected_paths = [item["path"] for item in blast["result"]["affected_files"]]
        assert "src/frontend.py" in affected_paths

        # 5. Backend Agent A declares the API contract change
        contract = await _call_tool(
            session_a,
            "declare_interface_change",
            {
                "target": "src/api.py::get_user_profile",
                "kind": "signature",
                "before": "get_user_profile(user_id) -> {'id', 'name'}",
                "after": "get_user_profile(user_id) -> {'id', 'name', 'role'}",
                "expected_impact": "Frontend render_user_badge can display profile['role']",
                "claim_id": claim_a_id,
            },
        )
        assert contract["ok"]
        contract_id = contract["result"]["id"]

        # 6. Frontend Agent B reads its inbox and receives the contract notice
        inbox_b = await _call_tool(session_b, "inbox", {"mark_read": True})
        assert inbox_b["ok"]
        notices = inbox_b["result"]["notices"]
        assert any(
            n["kind"] == "contract_change" and n["payload"]["contract_id"] == contract_id
            for n in notices
        )

        # 7. Backend Agent A implements backend change on feature/backend-role
        _git(checkout, "checkout", "-b", "feature/backend-role")
        (checkout / "src" / "models.py").write_text(
            "from dataclasses import dataclass\n\n\n"
            "@dataclass(frozen=True)\n"
            "class UserProfile:\n"
            "    id: str\n"
            "    name: str\n"
            "    role: str = 'member'\n",
            encoding="utf-8",
        )
        (checkout / "src" / "api.py").write_text(
            "from src.models import UserProfile\n\n\n"
            "def get_user_profile(user_id: str) -> dict[str, str]:\n"
            "    user = UserProfile(id=user_id, name='Asha', role='maintainer')\n"
            "    return {'id': user.id, 'name': user.name, 'role': user.role}\n",
            encoding="utf-8",
        )
        _git(checkout, "add", "src/models.py", "src/api.py")
        _git(checkout, "commit", "-m", "Backend: expose role in get_user_profile")

        # 8. Frontend Agent B implements frontend adaptation on feature/frontend-role (from backend branch)
        _git(checkout, "checkout", "-b", "feature/frontend-role")
        (checkout / "src" / "frontend.py").write_text(
            "from src.api import get_user_profile\n\n\n"
            "def render_user_badge(user_id: str) -> str:\n"
            "    profile = get_user_profile(user_id)\n"
            "    return f\"{profile['name']} [{profile['role']}] ({profile['id']})\"\n",
            encoding="utf-8",
        )
        (checkout / "tests" / "test_integration.py").write_text(
            "from src.frontend import render_user_badge\n\n\n"
            "def test_render_user_badge():\n"
            "    assert render_user_badge('u1') == 'Asha [maintainer] (u1)'\n",
            encoding="utf-8",
        )
        _git(checkout, "add", "src/frontend.py", "tests/test_integration.py")
        _git(checkout, "commit", "-m", "Frontend: display role from agreed contract")

        # 9. Merge forecast between branches
        forecast = await _call_tool(
            session_a,
            "forecast_merge",
            {"source_branch": "feature/frontend-role", "target_branch": "main"},
        )
        assert forecast["ok"] and forecast["result"]["status"] == "complete"

        # 10. Both agents release their claims
        rel_a = await _call_tool(
            session_a,
            "release",
            {"claim_id": claim_a_id, "summary": "Backend role field implemented"},
        )
        rel_b = await _call_tool(
            session_b,
            "release",
            {"claim_id": claim_b_id, "summary": "Frontend badge updated for role contract"},
        )
        assert rel_a["ok"] and rel_a["result"]["status"] == "done"
        assert rel_b["ok"] and rel_b["result"]["status"] == "done"

        ledger_after = await _call_tool(session_a, "get_ledger")
        assert ledger_after["ok"] and ledger_after["result"]["claims"] == []
        recent_events = ledger_after["result"]["recent_events"]
        assert recent_events

        return {
            "simulation_mode": "scripted_mcp_stdio_sessions",
            "project_id": project_id,
            "backend_claim_id": claim_a_id,
            "frontend_claim_id": claim_b_id,
            "contested_detected": True,
            "contract_id": contract_id,
            "notice_received_by_frontend": True,
            "blast_radius_affected_files": affected_paths,
            "merge_forecast_status": forecast["result"]["status"],
            "merge_forecast_risk": forecast["result"]["risk_level"],
            "active_claims_after_release": len(ledger_after["result"]["claims"]),
            "recent_event_count_after_release": len(recent_events),
            "leases_renewed": bool(heartbeat_a["ok"] and heartbeat_b["ok"]),
        }


def run_multi_agent_demo() -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="agentvcs-multi-demo-") as tmp:
        root = Path(tmp)
        database = root / "demo.db"
        repos_root = root / "repositories"
        repos_root.mkdir()

        core = CoreService(create_app(str(database)).state.repository)
        admin, _admin_token, project = core.initialize("multi-agent-demo", "DemoAdmin")
        human_a, token_a = core.create_human("Backend Engineer", created_by=admin["id"])
        human_b, token_b = core.create_human("Frontend Engineer", created_by=admin["id"])
        core.add_project_member(project.id, human_a["id"], admin["id"])
        core.add_project_member(project.id, human_b["id"], admin["id"])

        checkout = repos_root / project.id
        _seed_sample_fullstack_repo(checkout)

        prev_repos_root = os.environ.get("AGENTVCS_REPOSITORIES_ROOT")
        os.environ["AGENTVCS_REPOSITORIES_ROOT"] = str(repos_root)
        server, thread, base_url = _start_server(database)
        try:
            summary = asyncio.run(
                _run_mcp_workflow(base_url, project.id, token_a, token_b, checkout)
            )
            test_run = subprocess.run(
                [sys.executable, "-m", "pytest", "-q"],
                cwd=checkout,
                env={**os.environ, "PYTHONPATH": str(checkout)},
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if test_run.returncode != 0:
                raise RuntimeError(f"Final demo project tests failed:\n{test_run.stdout}\n{test_run.stderr}")
            summary["final_project_tests_passed"] = True
            return summary
        finally:
            server.should_exit = True
            thread.join(timeout=5)
            if prev_repos_root is None:
                os.environ.pop("AGENTVCS_REPOSITORIES_ROOT", None)
            else:
                os.environ["AGENTVCS_REPOSITORIES_ROOT"] = prev_repos_root


def main() -> int:
    result = run_multi_agent_demo()
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
