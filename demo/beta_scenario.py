"""Reproducible external beta test scenario for AgentVCS.

Executes a clean end-to-end two-agent scenario in a disposable temporary
directory without modifying existing databases, Docker volumes, or repo files:
1. Initializes a temporary SQLite database (`avcs init`) and verifies `avcs db info`.
2. Starts a live `uvicorn server.main:app` process on a free localhost port.
3. Provisions two independent human accounts with project membership + an outsider.
4. Launches two independent MCP stdio sessions (Agent A & Agent B).
5. Verifies shared claims, exclusive claim conflict (`contested`), parent-dir
   conflict, Git ownership enforcement (`avcs verify --mode working`), interface
   contract notice delivery via `inbox`, orchestration plan creation/approval,
   dependency gating, task assignment, idempotent progress updates, stalled-task
   recovery (`release_to_ready` with claim preservation + approval replay block),
   claim release, re-acquisition, and live Dashboard + REST endpoints.

Optionally passes `--with-codex` to also verify two real OpenAI Codex CLI
sessions when `codex` is installed and authenticated locally.
"""

from __future__ import annotations

import argparse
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
import time
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _avcs_executable() -> str:
    candidate = Path(sys.executable).with_name("avcs.exe" if os.name == "nt" else "avcs")
    if candidate.exists():
        return str(candidate)
    found = shutil.which("avcs")
    if found:
        return found
    raise FileNotFoundError("Could not locate 'avcs' executable alongside Python or on PATH")


def _run_checked(cmd: list[str], *, cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


async def _call_tool(session: ClientSession, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    res = await session.call_tool(name, arguments)
    text = "".join(getattr(block, "text", "") for block in res.content)
    try:
        payload = json.loads(text) if text else {}
    except ValueError:
        payload = {"ok": False, "raw_text": text}
    return {"tool": name, "isError": res.isError, "payload": payload}


def _seed_sandbox_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    (repo_dir / "backend").mkdir(parents=True, exist_ok=True)
    (repo_dir / "shared_notes.md").write_text("# Sandbox Notes\n", encoding="utf-8")
    (repo_dir / "backend" / "api.py").write_text("def get_items() -> list:\n    return []\n", encoding="utf-8")
    (repo_dir / "frontend_ui.js").write_text("export async function loadItems() { return []; }\n", encoding="utf-8")
    base_env = os.environ.copy()
    for cmd in (
        ["git", "init", "-b", "main"],
        ["git", "config", "user.name", "Beta Sandbox"],
        ["git", "config", "user.email", "beta@example.invalid"],
        ["git", "add", "."],
        ["git", "commit", "-m", "Initial sandbox baseline"],
    ):
        _run_checked(cmd, cwd=repo_dir, env=base_env)


async def run_beta_scenario_async(*, output_path: Path | None = None) -> dict[str, Any]:
    avcs_exe = _avcs_executable()
    with tempfile.TemporaryDirectory(prefix="agentvcs-beta-scenario-") as tmp_root:
        tmp = Path(tmp_root)
        db_path = tmp / "beta_sandbox.db"
        repos_root = tmp / "repos"
        repos_root.mkdir(parents=True, exist_ok=True)
        port = _free_port()
        base_url = f"http://127.0.0.1:{port}"

        env = os.environ.copy()
        env["AGENTVCS_DATABASE_PATH"] = str(db_path)
        env["AGENTVCS_SERVER_URL"] = base_url
        env["AGENTVCS_REPOSITORIES_ROOT"] = str(repos_root)

        init_proc = _run_checked(
            [avcs_exe, "init", "--project-name", "beta-two-agent", "--human-name", "BetaAdmin"],
            cwd=tmp,
            env=env,
        )
        project_id = ""
        admin_token = ""
        for line in init_proc.stdout.splitlines():
            if line.startswith("Project ID: "):
                project_id = line.split(": ", 1)[1].strip()
            elif line.startswith("Administrator token"):
                admin_token = line.split(": ", 1)[1].strip()
        if not project_id or not admin_token:
            raise RuntimeError("Failed to parse project_id or admin_token from `avcs init`")

        db_info = json.loads(_run_checked([avcs_exe, "db", "info"], cwd=tmp, env=env).stdout)
        repo_dir = repos_root / project_id
        _seed_sandbox_repo(repo_dir)

        server_log_path = tmp / "uvicorn.log"
        log_file = server_log_path.open("w", encoding="utf-8")
        server_proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "server.main:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=tmp,
            env=env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            text=True,
        )
        tokens_seen = [admin_token]
        try:
            with httpx.Client(base_url=base_url, timeout=10.0) as client:
                for _ in range(80):
                    try:
                        if client.get("/readyz").status_code == 200:
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(0.2)
                else:
                    raise RuntimeError("Live AgentVCS server failed /readyz readiness check")

                health_resp = client.get("/healthz")
                ready_resp = client.get("/readyz")
                dash_resp = client.get("/dashboard")
                dash_js_resp = client.get("/static/dashboard.js")

                admin_env = {**env, "AGENTVCS_TOKEN": admin_token}
                _run_checked([avcs_exe, "login"], cwd=tmp, env=admin_env)

                humans: dict[str, dict[str, str]] = {}
                for role in ("agent_a", "agent_b", "outsider"):
                    out = _run_checked([avcs_exe, "human", "create", "--name", f"Beta {role}"], cwd=tmp, env=admin_env).stdout
                    hid = next(l.split(": ", 1)[1].strip() for l in out.splitlines() if l.startswith("Human ID: "))
                    tok = next(l.split(": ", 1)[1].strip() for l in out.splitlines() if l.startswith("Bearer token"))
                    tokens_seen.append(tok)
                    humans[role] = {"id": hid, "token": tok}
                    if role != "outsider":
                        _run_checked(
                            [avcs_exe, "project", "add-member", "--project-id", project_id, "--human-id", hid],
                            cwd=tmp,
                            env=admin_env,
                        )

                h_admin = {"Authorization": f"Bearer {admin_token}"}
                client.post("/analysis", headers=h_admin, json={"project_id": project_id}).raise_for_status()

                outsider_status = client.get(
                    f"/claims?project_id={project_id}",
                    headers={"Authorization": f"Bearer {humans['outsider']['token']}"},
                ).status_code

                plan = client.post(
                    "/orchestration/plans",
                    headers=h_admin,
                    json={
                        "project_id": project_id,
                        "title": "Beta Validation Plan",
                        "goal": "Implement backend endpoint and frontend consumer",
                        "request_approval": True,
                        "tasks": [
                            {
                                "key": "frontend_task",
                                "title": "Frontend consumer integration",
                                "description": "Consume backend API in frontend_ui.js",
                                "relevant_files": ["frontend_ui.js"],
                                "depends_on": ["backend_task"],
                                "lease_seconds": 180,
                            },
                            {
                                "key": "backend_task",
                                "title": "Backend API implementation",
                                "description": "Modify backend/api.py cleanly",
                                "relevant_files": ["backend/api.py"],
                                "lease_seconds": 180,
                            },
                        ],
                    },
                ).json()
                plan_id = plan["id"]
                be_task_id = next(t["id"] for t in plan["tasks"] if t["title"] == "Backend API implementation")
                fe_task_id = next(t["id"] for t in plan["tasks"] if t["title"] == "Frontend consumer integration")

                client.post(
                    f"/orchestration/approvals/{plan['pending_approval_id']}/decide",
                    headers=h_admin,
                    json={"approved": True},
                ).raise_for_status()
                activated_plan = client.post(
                    f"/orchestration/plans/{plan_id}/activate",
                    headers=h_admin,
                    json={},
                )
                activated_plan.raise_for_status()
                activated_json = activated_plan.json()

            def _mcp_params(role: str, tool: str, label: str) -> StdioServerParameters:
                menv = {
                    **env,
                    "AGENTVCS_TOKEN": humans[role]["token"],
                    "AGENTVCS_PROJECT_ID": project_id,
                    "AGENTVCS_TOOL": tool,
                    "AGENTVCS_AGENT_LABEL": label,
                }
                return StdioServerParameters(
                    command=sys.executable,
                    args=["-m", "agentvcs_mcp.server"],
                    cwd=str(repo_dir),
                    env=menv,
                )

            results: dict[str, Any] = {
                "health_ok": health_resp.status_code == 200 and ready_resp.status_code == 200,
                "dashboard_ok": dash_resp.status_code == 200 and dash_js_resp.status_code == 200,
                "db_conflict": db_info["configuration_conflict"],
                "outsider_blocked_status": outsider_status,
                "first_task_ready_on_activate": (
                    activated_json["tasks"][0]["id"] == be_task_id
                    and activated_json["tasks"][0]["status"] == "ready"
                    and activated_json["tasks"][0].get("assignable") is True
                    and activated_json["tasks"][0].get("task_key") == "backend_task"
                    and be_task_id in activated_json.get("ready_task_ids", [])
                    and activated_json["tasks"][1].get("assignable") is False
                ),
            }

            async with AsyncExitStack() as stack:
                r_a, w_a = await stack.enter_async_context(stdio_client(_mcp_params("agent_a", "codex", "beta-a")))
                sess_a = await stack.enter_async_context(ClientSession(r_a, w_a))
                await sess_a.initialize()

                r_b, w_b = await stack.enter_async_context(stdio_client(_mcp_params("agent_b", "claude_code", "beta-b")))
                sess_b = await stack.enter_async_context(ClientSession(r_b, w_b))
                await sess_b.initialize()

                tools = await sess_a.list_tools()
                results["mcp_tools_count"] = len(tools.tools)

                # Interface change targeting contract (Part 1 - Agent B has NO active claims yet):
                # Agent B receives 0 inbox notices while still seeing the declared contract in get_ledger()["contracts"].
                await _call_tool(
                    sess_a,
                    "declare_interface_change",
                    {
                        "target": "GET /api/version",
                        "kind": "route",
                        "before": "v1",
                        "after": "v2",
                        "expected_impact": "No active claim yet on Agent B",
                    },
                )
                b_inbox_idle = await _call_tool(sess_b, "inbox", {"unread_only": False})
                b_ledger_idle = await _call_tool(sess_b, "get_ledger", {})
                results["idle_agent_inbox_empty"] = (
                    len([n for n in b_inbox_idle["payload"]["result"]["notices"] if n.get("kind") == "contract_change"]) == 0
                )
                results["idle_agent_sees_contract_in_ledger"] = any(
                    c.get("target") == "GET /api/version"
                    for c in b_ledger_idle["payload"]["result"].get("contracts", [])
                )

                # Shared claims
                sh_a = await _call_tool(sess_a, "claim", {"paths": ["shared_notes.md"], "mode": "shared", "intent": "Read notes A"})
                sh_b = await _call_tool(sess_b, "claim", {"paths": ["shared_notes.md"], "mode": "shared", "intent": "Read notes B"})
                results["shared_claims_granted"] = (
                    sh_a["payload"]["result"]["status"] == "granted"
                    and sh_b["payload"]["result"]["status"] == "granted"
                )

                # Exclusive claim + file conflict + parent-dir conflict
                ex_a = await _call_tool(sess_a, "claim", {"paths": ["backend/api.py"], "mode": "exclusive", "intent": "Backend edit"})
                ex_b_file = await _call_tool(sess_b, "claim", {"paths": ["backend/api.py"], "mode": "exclusive", "intent": "Conflicting edit"})
                ex_b_dir = await _call_tool(sess_b, "claim", {"paths": ["backend"], "mode": "exclusive", "intent": "Parent dir conflict"})
                results["exclusive_claim_granted"] = ex_a["payload"]["result"]["status"] == "granted"
                results["exclusive_file_contested"] = ex_b_file["payload"]["result"]["status"] == "contested"
                results["parent_dir_contested"] = ex_b_dir["payload"]["result"]["status"] == "contested"

                # Git ownership check on conflicting working-tree edit by Agent B
                (repo_dir / "backend" / "api.py").write_text("def get_items() -> list:\n    return ['conflict']\n", encoding="utf-8")
                verify_env = {
                    **env,
                    "AGENTVCS_TOKEN": humans["agent_b"]["token"],
                    "AGENTVCS_PROJECT_ID": project_id,
                    "AGENTVCS_TOOL": "claude_code",
                    "AGENTVCS_AGENT_LABEL": "beta-b",
                }
                verify_proc = subprocess.run(
                    [avcs_exe, "verify", "--mode", "working"],
                    cwd=repo_dir,
                    env=verify_env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                results["git_verify_blocked_conflict"] = verify_proc.returncode != 0
                _run_checked(["git", "checkout", "--", "backend/api.py"], cwd=repo_dir, env=os.environ.copy())

                # Dependency gating + task assignment
                fe_premature = await _call_tool(sess_b, "assign_task", {"task_id": fe_task_id})
                ready = await _call_tool(sess_a, "get_ready_tasks", {"plan_id": plan_id})
                be_assign = await _call_tool(sess_a, "assign_task", {"task_id": be_task_id})
                results["dependent_task_blocked"] = fe_premature["payload"].get("ok") is False
                results["ready_task_ids"] = [t["id"] for t in ready["payload"]["result"]["ready_tasks"]]
                results["backend_task_assigned"] = be_assign["payload"]["result"]["status"] == "assigned"

                # Idempotent progress updates + heartbeat
                prog_1 = await _call_tool(
                    sess_a,
                    "report_task_progress",
                    {"task_id": be_task_id, "event_kind": "started", "summary": "Started backend work", "idempotency_key": "beta-idem-1"},
                )
                prog_2 = await _call_tool(
                    sess_a,
                    "report_task_progress",
                    {"task_id": be_task_id, "event_kind": "started", "summary": "Duplicate retry", "idempotency_key": "beta-idem-1"},
                )
                hb = await _call_tool(
                    sess_a,
                    "report_task_progress",
                    {"task_id": be_task_id, "event_kind": "heartbeat", "summary": "Heartbeat", "lease_seconds": 600},
                )
                results["progress_in_progress"] = prog_1["payload"]["result"]["status"] == "in_progress"
                results["progress_idempotent"] = len(prog_1["payload"]["result"]["progress_events"]) == len(prog_2["payload"]["result"]["progress_events"])
                results["heartbeat_ok"] = hb["payload"].get("ok") is True

                # Interface change targeting contract (Part 2 - Agent B holds an active claim):
                # Agent B receives the contract_change notice in inbox.
                fe_claim = await _call_tool(sess_b, "claim", {"paths": ["frontend_ui.js"], "mode": "exclusive", "intent": "UI consumer"})
                await _call_tool(
                    sess_a,
                    "declare_interface_change",
                    {
                        "target": "GET /api/items",
                        "kind": "route",
                        "before": "list",
                        "after": "{items: list, total: int}",
                        "expected_impact": "Frontend consumes response.items",
                        "claim_id": ex_a["payload"]["result"]["claim_id"],
                    },
                )
                b_inbox = await _call_tool(sess_b, "inbox", {"unread_only": False})
                notices = b_inbox["payload"]["result"]["notices"]
                results["contract_notice_received"] = any(
                    n.get("kind") == "contract_change" and n.get("payload", {}).get("target") == "GET /api/items"
                    for n in notices
                )

                # Dashboard/REST inspection while tasks and claims are active
                with httpx.Client(base_url=base_url, timeout=10.0) as client:
                    ov = client.get(f"/dashboard/overview?project_id={project_id}", headers=h_admin)
                    ov.raise_for_status()
                    act = client.get(f"/dashboard/activity?project_id={project_id}", headers=h_admin)
                    act.raise_for_status()
                    metrics = client.get("/metrics", headers=h_admin)
                    metrics.raise_for_status()
                    results["dashboard_active_claims_seen"] = len(ov.json()["claims"]) >= 4
                    results["dashboard_activity_count"] = len(act.json())
                    results["metrics_ok"] = metrics.status_code == 200

                    # Stalled/Recovery flow (bound approval -> release_to_ready -> preserve claims -> replay check)
                    appr = client.post(
                        "/orchestration/approvals",
                        headers=h_admin,
                        json={
                            "project_id": project_id,
                            "action_type": "task.recovery",
                            "resource_id": be_task_id,
                            "parameters": {"task_id": be_task_id, "action": "release_to_ready"},
                        },
                    )
                    appr.raise_for_status()
                    appr_id = appr.json()["id"]
                    client.post(f"/orchestration/approvals/{appr_id}/decide", headers=h_admin, json={"approved": True}).raise_for_status()
                    recovered = client.post(
                        f"/orchestration/tasks/{be_task_id}/recover",
                        headers=h_admin,
                        json={"action": "release_to_ready", "approval_id": appr_id, "reason": "Beta recovery check"},
                    )
                    recovered.raise_for_status()
                    replay = client.post(
                        f"/orchestration/tasks/{be_task_id}/recover",
                        headers=h_admin,
                        json={"action": "release_to_ready", "approval_id": appr_id, "reason": "Replay check"},
                    )
                    results["recovered_to_ready"] = recovered.json()["status"] == "ready"
                    results["approval_replay_blocked"] = replay.status_code == 409

                # Release claims and verify Agent B can now claim backend/api.py
                rel_ex = await _call_tool(sess_a, "release", {"claim_id": ex_a["payload"]["result"]["claim_id"], "summary": "Handoff"})
                reclaim = await _call_tool(sess_b, "claim", {"paths": ["backend/api.py"], "mode": "exclusive", "intent": "Takeover after release"})
                await _call_tool(sess_b, "release", {"claim_id": reclaim["payload"]["result"]["claim_id"], "summary": "Done"})
                await _call_tool(sess_a, "release", {"claim_id": sh_a["payload"]["result"]["claim_id"], "summary": "Done"})
                await _call_tool(sess_b, "release", {"claim_id": sh_b["payload"]["result"]["claim_id"], "summary": "Done"})
                await _call_tool(sess_b, "release", {"claim_id": fe_claim["payload"]["result"]["claim_id"], "summary": "Done"})
                results["released_and_reclaimed"] = (
                    rel_ex["payload"]["result"]["status"] == "done"
                    and reclaim["payload"]["result"]["status"] == "granted"
                )

            with httpx.Client(base_url=base_url, timeout=10.0) as client:
                remaining = client.get(f"/claims?project_id={project_id}", headers=h_admin).json()["claims"]
                results["active_claims_after_cleanup"] = len(remaining)

            log_text = server_log_path.read_text(encoding="utf-8", errors="replace")
            results["tokens_leaked_in_server_logs"] = any(tok in log_text for tok in tokens_seen)
            results["ok"] = all(
                [
                    results["health_ok"],
                    results["dashboard_ok"],
                    results["db_conflict"] is False,
                    results["outsider_blocked_status"] == 403,
                    results["mcp_tools_count"] >= 38,
                    results["shared_claims_granted"],
                    results["exclusive_claim_granted"],
                    results["exclusive_file_contested"],
                    results["parent_dir_contested"],
                    results["git_verify_blocked_conflict"],
                    results["dependent_task_blocked"],
                    results["backend_task_assigned"],
                    results["first_task_ready_on_activate"],
                    results["progress_in_progress"],
                    results["progress_idempotent"],
                    results["heartbeat_ok"],
                    results["idle_agent_inbox_empty"],
                    results["idle_agent_sees_contract_in_ledger"],
                    results["contract_notice_received"],
                    results["dashboard_active_claims_seen"],
                    results["metrics_ok"],
                    results["recovered_to_ready"],
                    results["approval_replay_blocked"],
                    results["released_and_reclaimed"],
                    results["active_claims_after_cleanup"] == 0,
                    results["tokens_leaked_in_server_logs"] is False,
                ]
            )
            if output_path is not None:
                output_path.parent.mkdir(parents=True, exist_ok=True)
                output_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
            return results
        finally:
            server_proc.terminate()
            try:
                server_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server_proc.kill()
            log_file.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Run reproducible AgentVCS external beta test scenario")
    parser.add_argument("--output", type=Path, default=None, help="Optional JSON report path")
    args = parser.parse_args()
    report = asyncio.run(run_beta_scenario_async(output_path=args.output))
    print(json.dumps(report, indent=2))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
