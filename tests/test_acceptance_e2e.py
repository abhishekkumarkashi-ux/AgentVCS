"""Reproducible Phase 7 end-to-end acceptance test using an isolated copy of demo/sample_project."""

import asyncio
from contextlib import AsyncExitStack
import json
from pathlib import Path
import shutil
import subprocess
import sys

import httpx
import pytest

from tests.test_mcp_stdio import (
    PROJECT_ROOT,
    _call,
    _connect_mcp,
    _git,
    _server_env,
    _start_api,
)


def test_phase7_full_end_to_end_acceptance_workflow(tmp_path, monkeypatch):
    database = tmp_path / "acceptance.db"
    server, thread, base_url = _start_api(database)

    # 1. Application starts and responds on /healthz and /readyz
    with httpx.Client(base_url=base_url, timeout=10.0) as client:
        assert client.get("/healthz").json() == {"status": "ok"}
        assert client.get("/readyz").json() == {"status": "ready", "database": "ok"}

    # Initialize admin and project via CoreService on the same SQLite DB
    from server.services.core import CoreService
    from server.storage.sqlite_repo import SQLiteRepository

    core = CoreService(SQLiteRepository(database))
    admin, admin_token, project = core.initialize("sample-acceptance", "AcceptanceAdmin")
    human_a, token_a = core.create_human("Agent A Owner", created_by=admin["id"])
    human_b, token_b = core.create_human("Agent B Owner", created_by=admin["id"])
    core.add_project_member(project.id, human_a["id"], admin["id"])
    core.add_project_member(project.id, human_b["id"], admin["id"])

    # Prepare an isolated copy of demo/sample_project as the operator-managed checkout
    repositories_root = tmp_path / "repositories"
    checkout = repositories_root / project.id
    shutil.copytree(PROJECT_ROOT / "demo" / "sample_project", checkout)
    _git(checkout, "init", "-b", "main")
    _git(checkout, "config", "user.email", "acceptance@example.test")
    _git(checkout, "config", "user.name", "Acceptance Test")
    _git(checkout, "add", ".")
    _git(checkout, "commit", "-m", "Baseline sample project")
    _git(checkout, "checkout", "-b", "feature/auth-change")
    auth_path = checkout / "src" / "auth.py"
    auth_path.write_text(
        auth_path.read_text(encoding="utf-8") + "\n# Acceptance branch edit\n",
        encoding="utf-8",
    )
    _git(checkout, "add", "src/auth.py")
    _git(checkout, "commit", "-m", "Modify auth module on feature branch")
    _git(checkout, "checkout", "main")
    monkeypatch.setenv("AGENTVCS_REPOSITORIES_ROOT", str(repositories_root))

    # Restart server so AGENTVCS_REPOSITORIES_ROOT is active if read dynamically (it is!)
    # Check Step 2: Admin authentication works
    with httpx.Client(base_url=base_url, timeout=10.0) as api:
        me = api.get("/auth/me", headers={"Authorization": f"Bearer {admin_token}"})
        assert me.status_code == 200
        assert me.json()["is_admin"] is True

    try:
        async def run_acceptance() -> tuple[str, str]:
            async with AsyncExitStack() as stack:
                # 3 & 4. Two agents register and connect through real MCP stdio
                agent_a = await _connect_mcp(
                    stack,
                    _server_env(
                        base_url=base_url,
                        project_id=project.id,
                        token=token_a,
                        tool="codex",
                        label="acceptance-a",
                    ),
                )
                agent_b = await _connect_mcp(
                    stack,
                    _server_env(
                        base_url=base_url,
                        project_id=project.id,
                        token=token_b,
                        tool="claude_code",
                        label="acceptance-b",
                    ),
                )

                # 5. Agent A claims src/auth.py
                claim_a_res = await _call(
                    agent_a,
                    "claim",
                    {
                        "paths": ["src/auth.py"],
                        "intent": "Refactor auth token helper",
                        "branch": "feature/auth-change",
                    },
                )
                assert claim_a_res["ok"]
                assert claim_a_res["result"]["status"] == "granted"
                claim_a_id = claim_a_res["result"]["claim_id"]

                # 6. Agent B attempts to claim src/auth.py -> receives conflict
                contested_b = await _call(
                    agent_b,
                    "claim",
                    {"paths": ["src/auth.py"], "intent": "Compete for auth"},
                )
                assert contested_b["ok"]
                assert contested_b["result"]["status"] == "contested"
                assert contested_b["result"]["conflicts"][0]["path"] == "src/auth.py"

                # Agent B claims non-overlapping src/api.py so it is an active dependent
                claim_b_api = await _call(
                    agent_b,
                    "claim",
                    {"paths": ["src/api.py"], "intent": "Update API caller"},
                )
                assert claim_b_api["ok"]
                assert claim_b_api["result"]["status"] == "granted"

                # 9. Dependency analysis identifies affected files
                analysis_res = await _call(agent_a, "analyze_repository")
                assert analysis_res["ok"]
                assert analysis_res["result"]["file_count"] >= 5
                blast_res = await _call(
                    agent_a,
                    "get_blast_radius",
                    {"changed_paths": ["src/auth.py"], "depth": 5},
                )
                assert blast_res["ok"]
                affected_paths = {item["path"] for item in blast_res["result"]["affected_files"]}
                assert "src/api.py" in affected_paths

                # 7. Agent A declares an interface change
                contract_res = await _call(
                    agent_a,
                    "declare_interface_change",
                    {
                        "target": "src/auth.py",
                        "kind": "signature",
                        "before": "authenticate(token)",
                        "after": "authenticate(token, strict=True)",
                        "expected_impact": "Callers in src/api.py may need strict flag",
                        "claim_id": claim_a_id,
                    },
                )
                assert contract_res["ok"]
                contract_id = contract_res["result"]["id"]

                # 8. Agent B receives notice in inbox
                inbox_b = await _call(agent_b, "inbox", {"mark_read": False})
                assert inbox_b["ok"]
                assert any(
                    notice["kind"] == "contract_change"
                    and notice["payload"]["contract_id"] == contract_id
                    for notice in inbox_b["result"]["notices"]
                )

                # 10. Git verification enforces ownership
                # Agent B editing src/auth.py is blocked (exit code 1)
                blocked_verify = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "cli.main",
                        "verify",
                        "--repo",
                        str(checkout),
                        "--branch",
                        "feature/auth-change",
                        "--base",
                        "main",
                        "--head",
                        "feature/auth-change",
                    ],
                    cwd=PROJECT_ROOT,
                    env=_server_env(
                        base_url=base_url,
                        project_id=project.id,
                        token=token_b,
                        tool="claude_code",
                        label="acceptance-b",
                    ),
                    text=True,
                    capture_output=True,
                    timeout=20,
                    check=False,
                )
                assert blocked_verify.returncode == 1
                assert json.loads(blocked_verify.stdout)["ok"] is False

                # Agent A verifying its own claimed branch passes (exit code 0)
                allowed_verify = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "cli.main",
                        "verify",
                        "--repo",
                        str(checkout),
                        "--branch",
                        "feature/auth-change",
                        "--base",
                        "main",
                        "--head",
                        "feature/auth-change",
                    ],
                    cwd=PROJECT_ROOT,
                    env=_server_env(
                        base_url=base_url,
                        project_id=project.id,
                        token=token_a,
                        tool="codex",
                        label="acceptance-a",
                    ),
                    text=True,
                    capture_output=True,
                    timeout=20,
                    check=False,
                )
                assert allowed_verify.returncode == 0, allowed_verify.stderr
                assert json.loads(allowed_verify.stdout)["ok"] is True

                # 11. Merge forecast returns a result
                forecast_res = await _call(
                    agent_a,
                    "forecast_merge",
                    {"source_branch": "feature/auth-change", "target_branch": "main"},
                )
                assert forecast_res["ok"]
                assert forecast_res["result"]["status"] == "complete"

                # 12. Event replay reconstructs historical state
                replay_res = await _call(agent_a, "replay_events", {"limit": 200})
                assert replay_res["ok"]
                assert replay_res["result"]["state"]["historical"] is True
                assert replay_res["result"]["state"]["project"]["project_id"] == project.id

                # 13. Dashboard HTML + overview + SSE stream display current project state
                with httpx.Client(base_url=base_url, timeout=10.0) as api:
                    dash_html = api.get("/dashboard")
                    assert dash_html.status_code == 200
                    overview = api.get(
                        "/dashboard/overview",
                        params={"project_id": project.id},
                        headers={"Authorization": f"Bearer {admin_token}"},
                    )
                    assert overview.status_code == 200
                    ov_json = overview.json()
                    assert ov_json["project"]["id"] == project.id
                    assert len(ov_json["claims"]) == 2
                    assert ov_json["analysis"]["file_count"] >= 5

                    with api.stream(
                        "GET",
                        "/stream",
                        params={"project_id": project.id, "since": 0},
                        headers={"Authorization": f"Bearer {admin_token}"},
                    ) as sse:
                        assert sse.status_code == 200
                        lines = []
                        for line in sse.iter_lines():
                            lines.append(line)
                            if line.startswith("data: "):
                                break
                        assert any(line.startswith("event: ") for line in lines)

                # 14. Agent A releases the claim
                release_res = await _call(
                    agent_a,
                    "release",
                    {"claim_id": claim_a_id, "summary": "Auth change complete"},
                )
                assert release_res["ok"]
                assert release_res["result"]["status"] == "done"

                # 15. Agent B obtains the claim on src/auth.py
                claim_b_auth = await _call(
                    agent_b,
                    "claim",
                    {"paths": ["src/auth.py"], "intent": "Take over auth follow-up"},
                )
                assert claim_b_auth["ok"]
                assert claim_b_auth["result"]["status"] == "granted"
                return claim_a_id, claim_b_auth["result"]["claim_id"]

        claim_a_id, claim_b_id = asyncio.run(run_acceptance())
    finally:
        server.should_exit = True
        thread.join(timeout=5)

    # 16. Database data survives server restart
    server2, thread2, base_url2 = _start_api(database)
    try:
        with httpx.Client(base_url=base_url2, timeout=10.0) as api2:
            assert api2.get("/readyz").json() == {"status": "ready", "database": "ok"}
            claims_after = api2.get(
                "/claims",
                params={"project_id": project.id},
                headers={"Authorization": f"Bearer {admin_token}"},
            ).json()["claims"]
            assert any(claim["id"] == claim_b_id for claim in claims_after)
            events_after = api2.get(
                "/events",
                params={"project_id": project.id, "since": 0},
                headers={"Authorization": f"Bearer {admin_token}"},
            ).json()
            assert any(ev["claim_id"] == claim_a_id and ev["type"] == "claim.released" for ev in events_after)
    finally:
        server2.should_exit = True
        thread2.join(timeout=5)
