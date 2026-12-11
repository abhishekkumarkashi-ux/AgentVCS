"""Real 3-Agent Independent Codex CLI Orchestration Validation for Phase 12.

Executes three independent Codex CLI sessions (Backend Agent A, Frontend Agent B,
QA Agent C), each with its own human identity, bearer token, `CODEX_HOME`, and
AgentVCS MCP stdio session, against an isolated AgentVCS HTTP orchestration server
and a disposable Git copy of `demo/phase9_task_manager`.

Never touches production databases or the original `demo/phase9_task_manager/` files.
Never logs or stores bearer tokens or OpenAI auth credentials.
"""

from __future__ import annotations

import argparse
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

import httpx
import uvicorn

REPO_ROOT = Path(__file__).resolve().parents[1]
TASK_MANAGER_SRC = REPO_ROOT / "demo" / "phase9_task_manager"
DEFAULT_CODEX_EXE = Path(
    r"C:\Users\hp world\.vscode\extensions\openai.chatgpt-26.1209.21055-win32-x64\bin\windows-x86_64\codex.exe"
)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _start_server(database: Path, repos_root: Path) -> tuple[uvicorn.Server, threading.Thread, str, Any]:
    previous_root = os.environ.get("AGENTVCS_REPOSITORIES_ROOT")
    os.environ["AGENTVCS_REPOSITORIES_ROOT"] = str(repos_root)
    from server.main import create_app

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
            return server, thread, url, application
        if not thread.is_alive():
            if previous_root is None:
                os.environ.pop("AGENTVCS_REPOSITORIES_ROOT", None)
            else:
                os.environ["AGENTVCS_REPOSITORIES_ROOT"] = previous_root
            raise RuntimeError("AgentVCS server exited prematurely")
        time.sleep(0.05)
    server.should_exit = True
    thread.join(timeout=5)
    raise RuntimeError("AgentVCS server startup timed out")


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ).stdout.strip()


def _copy_task_manager(target_dir: Path) -> None:
    def _ignore(_src: str, names: list[str]) -> set[str]:
        return {
            n
            for n in names
            if n in {"node_modules", "dist", "__pycache__", ".pytest_cache"} or n.endswith(".db")
        }

    shutil.copytree(TASK_MANAGER_SRC, target_dir, ignore=_ignore)
    src_modules = TASK_MANAGER_SRC / "frontend" / "node_modules"
    dst_modules = target_dir / "frontend" / "node_modules"
    if src_modules.exists() and not dst_modules.exists():
        if os.name == "nt":
            subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(dst_modules), str(src_modules)],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        else:
            os.symlink(src_modules, dst_modules, target_is_directory=True)
    (target_dir / ".gitignore").write_text(
        "node_modules/\ndist/\n__pycache__/\n.pytest_cache/\n*.db\n*.py[cod]\n",
        encoding="utf-8",
    )
    _git(target_dir, "init", "-b", "main")
    _git(target_dir, "config", "user.name", "Phase12 Validation")
    _git(target_dir, "config", "user.email", "phase12@example.invalid")
    _git(target_dir, "add", ".")
    _git(target_dir, "commit", "-m", "Initial isolated Task Manager baseline")


def _prepare_codex_home(home_dir: Path, source_auth: Path, python_exe: Path) -> None:
    home_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source_auth, home_dir / "auth.json")
    escaped_python = str(python_exe).replace("\\", "\\\\")
    config = "\n".join(
        [
            'approval_policy = "never"',
            "",
            "[mcp_servers.agentvcs]",
            f'command = "{escaped_python}"',
            'args = ["-m", "agentvcs_mcp.server"]',
            "env_vars = [",
            '  "AGENTVCS_TOKEN",',
            '  "AGENTVCS_SERVER_URL",',
            '  "AGENTVCS_PROJECT_ID",',
            '  "AGENTVCS_TOOL",',
            '  "AGENTVCS_AGENT_LABEL",',
            "]",
            'default_tools_approval_mode = "approve"',
            "",
        ]
    )
    (home_dir / "config.toml").write_text(config, encoding="utf-8")


def _run_codex_turn(
    *,
    codex_exe: Path,
    codex_home: Path,
    repo_dir: Path,
    server_url: str,
    project_id: str,
    token: str,
    label: str,
    prompt: str,
    last_message_file: Path,
    timeout: int = 240,
) -> dict[str, Any]:
    env = os.environ.copy()
    env.update(
        {
            "CODEX_HOME": str(codex_home),
            "AGENTVCS_SERVER_URL": server_url,
            "AGENTVCS_PROJECT_ID": project_id,
            "AGENTVCS_TOKEN": token,
            "AGENTVCS_TOOL": "codex",
            "AGENTVCS_AGENT_LABEL": label,
            "PYTHONPATH": str(REPO_ROOT),
        }
    )
    started = time.perf_counter()
    proc = subprocess.run(
        [
            str(codex_exe),
            "exec",
            "--ephemeral",
            "--skip-git-repo-check",
            "-s",
            "danger-full-access",
            "-C",
            str(repo_dir),
            "-o",
            str(last_message_file),
            "-",
        ],
        input=prompt,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    elapsed = round(time.perf_counter() - started, 3)
    last_msg = (
        last_message_file.read_text(encoding="utf-8", errors="replace").strip()
        if last_message_file.exists()
        else ""
    )
    return {
        "label": label,
        "returncode": proc.returncode,
        "duration_s": elapsed,
        "last_message": last_msg,
        "stderr_tail": proc.stderr[-800:] if proc.stderr else "",
    }


def _find_task_id(plan: dict[str, Any], keyword: str) -> str:
    for t in plan.get("tasks", []):
        if keyword in t["title"].lower():
            return t["id"]
    raise KeyError(f"Task matching {keyword!r} not found in plan")


def run_phase12_codex_collaboration(
    *,
    codex_exe: Path = DEFAULT_CODEX_EXE,
    report_path: Path | None = None,
) -> dict[str, Any]:
    if not codex_exe.exists():
        raise FileNotFoundError(f"Codex executable not found: {codex_exe}")
    source_auth = Path.home() / ".codex" / "auth.json"
    if not source_auth.exists():
        raise FileNotFoundError(f"Codex auth file not found: {source_auth}")

    python_exe = Path(sys.executable).resolve()
    workspace = Path(tempfile.mkdtemp(prefix="agentvcs_p12_codex_"))
    server = None
    thread = None
    previous_root = os.environ.get("AGENTVCS_REPOSITORIES_ROOT")
    try:
        db_path = workspace / "agentvcs_p12.db"
        repos_root = workspace / "repos"
        repos_root.mkdir(parents=True, exist_ok=True)
        server, thread, base_url, app = _start_server(db_path, repos_root)
        service = app.state.service

        admin, admin_token = service.create_human("Phase12 Lead", is_admin=True)
        be_human, be_token = service.create_human("Phase12 Backend Dev")
        fe_human, fe_token = service.create_human("Phase12 Frontend Dev")
        qa_human, qa_token = service.create_human("Phase12 QA Dev")

        with httpx.Client(base_url=base_url, timeout=20.0) as client:
            h_admin = {"Authorization": f"Bearer {admin_token}"}
            proj_resp = client.post(
                "/projects",
                headers=h_admin,
                json={"name": "phase12-task-manager"},
            )
            proj_resp.raise_for_status()
            project_id = proj_resp.json()["id"]

            for h in (be_human, fe_human, qa_human):
                client.put(f"/projects/{project_id}/members/{h['id']}", headers=h_admin).raise_for_status()

            repo_dir = repos_root / project_id
            _copy_task_manager(repo_dir)

            # Pre-register exact persistent agent identities and set capability profiles
            be_agent = client.post(
                "/agents/session",
                headers={"Authorization": f"Bearer {be_token}"},
                json={"project_id": project_id, "tool": "codex", "label": "p12-backend"},
            )
            be_agent.raise_for_status()
            be_agent_id = be_agent.json()["id"]

            fe_agent = client.post(
                "/agents/session",
                headers={"Authorization": f"Bearer {fe_token}"},
                json={"project_id": project_id, "tool": "codex", "label": "p12-frontend"},
            )
            fe_agent.raise_for_status()
            fe_agent_id = fe_agent.json()["id"]

            qa_agent = client.post(
                "/agents/session",
                headers={"Authorization": f"Bearer {qa_token}"},
                json={"project_id": project_id, "tool": "codex", "label": "p12-qa"},
            )
            qa_agent.raise_for_status()
            qa_agent_id = qa_agent.json()["id"]

            client.put(
                f"/orchestration/agents/{be_agent_id}/capabilities",
                headers={"Authorization": f"Bearer {be_token}"},
                json={"project_id": project_id, "declared_skills": ["python_backend", "database"], "max_concurrent_tasks": 2},
            ).raise_for_status()
            client.put(
                f"/orchestration/agents/{fe_agent_id}/capabilities",
                headers={"Authorization": f"Bearer {fe_token}"},
                json={"project_id": project_id, "declared_skills": ["react_frontend", "js_ts"], "max_concurrent_tasks": 2},
            ).raise_for_status()
            client.put(
                f"/orchestration/agents/{qa_agent_id}/capabilities",
                headers={"Authorization": f"Bearer {qa_token}"},
                json={"project_id": project_id, "declared_skills": ["testing_qa"], "max_concurrent_tasks": 2},
            ).raise_for_status()

            # Initial cross-language static analysis
            client.post("/analysis", headers=h_admin, json={"project_id": project_id}).raise_for_status()

            # Submit goal & decompose into DAG, inspect preview, approve & activate
            known_files = [
                "backend/database.py",
                "backend/schemas.py",
                "backend/repository.py",
                "backend/routes.py",
                "frontend/src/types/task.ts",
                "frontend/src/api/client.js",
                "frontend/src/components/TaskForm.jsx",
                "frontend/src/components/TaskList.jsx",
                "frontend/src/App.jsx",
                "frontend/tests/client.test.mjs",
            ]
            plan_resp = client.post(
                "/orchestration/plans",
                headers=h_admin,
                json={
                    "project_id": project_id,
                    "title": "Priority Task Management Collaboration",
                    "goal": "Build priority-based task management across database models, backend API, frontend UI, and integration tests.",
                    "request_approval": True,
                    "config": {"known_files": known_files},
                },
            )
            plan_resp.raise_for_status()
            plan = plan_resp.json()
            plan_id = plan["id"]

            preview_resp = client.get(f"/orchestration/plans/{plan_id}/preview", headers=h_admin)
            preview_resp.raise_for_status()
            preview = preview_resp.json()

            client.post(
                f"/orchestration/approvals/{plan['pending_approval_id']}/decide",
                headers=h_admin,
                json={"approved": True, "note": "Lead approved Phase 12 validation plan"},
            ).raise_for_status()
            client.post(f"/orchestration/plans/{plan_id}/activate", headers=h_admin, json={}).raise_for_status()

            data_task_id = _find_task_id(plan, "data models")
            fe_types_task_id = _find_task_id(plan, "typescript types")
            be_task_id = _find_task_id(plan, "implement backend api")
            fe_task_id = _find_task_id(plan, "build frontend ui")
            qa_task_id = _find_task_id(plan, "test")

            ready_initial = client.get(
                f"/orchestration/tasks/ready?project_id={project_id}&plan_id={plan_id}",
                headers=h_admin,
            ).json()

        codex_homes = {}
        for key in ("backend", "frontend", "qa"):
            codex_homes[key] = workspace / f"codex_home_{key}"
            _prepare_codex_home(codex_homes[key], source_auth, python_exe)

        py_str = str(python_exe)

        # Turn A1: Backend Agent A claims backend files, verifies readiness, updates database & schemas, submits Wave 1 data_models
        turn_a1 = _run_codex_turn(
            codex_exe=codex_exe,
            codex_home=codex_homes["backend"],
            repo_dir=repo_dir,
            server_url=base_url,
            project_id=project_id,
            token=be_token,
            label="p12-backend",
            last_message_file=workspace / "msg_a1.txt",
            prompt=(
                "You are Backend Agent A (`p12-backend`) connected to AgentVCS MCP server `agentvcs`.\n"
                "Execute these steps strictly:\n"
                f"1. Call MCP `get_brief`, `get_execution_plan(plan_id='{plan_id}')`, and `get_ready_tasks(plan_id='{plan_id}')`.\n"
                f"2. Call MCP `recommend_task_assignment(task_id='{data_task_id}')`, then `assign_task(task_id='{data_task_id}')`.\n"
                "3. Call MCP `claim` (`mode='exclusive'`) on: "
                "[\"backend/database.py\", \"backend/schemas.py\", \"backend/repository.py\", \"backend/routes.py\", \"backend/tests/test_task_manager_api.py\"] "
                "with intent 'Add task priority schema and persistence'.\n"
                f"4. Call MCP `report_task_progress(task_id='{data_task_id}', event_kind='started', summary='Updating SQLite schema and Pydantic models for priority', idempotency_key='p12-be-data-1').\n"
                "5. Update `backend/database.py` (ensure `tasks` table has `priority TEXT NOT NULL DEFAULT 'medium'` and migration column check) and `backend/schemas.py` (`TaskPriority` low|medium|high, default 'medium' on `TaskCreate`, optional on `TaskUpdate`, required on `TaskResponse`).\n"
                f"6. Call MCP `report_task_progress(task_id='{data_task_id}', event_kind='heartbeat', summary='Data models updated').\n"
                f"7. Call MCP `submit_task_for_review(task_id='{data_task_id}', summary='Priority DB & schemas complete', validation_commands=['compileall']).\n"
                "8. IMPORTANT: Do NOT call `release` yet so your exclusive claim stays held on `backend/routes.py` for the upcoming conflict check.\n"
                "Report task_id, claim_id, and modified files cleanly."
            ),
        )

        # Turn B1: Frontend Agent B tests claim conflict against backend/routes.py AND completes Wave 1 frontend_types in parallel
        turn_b1 = _run_codex_turn(
            codex_exe=codex_exe,
            codex_home=codex_homes["frontend"],
            repo_dir=repo_dir,
            server_url=base_url,
            project_id=project_id,
            token=fe_token,
            label="p12-frontend",
            last_message_file=workspace / "msg_b1.txt",
            prompt=(
                "You are Frontend Agent B (`p12-frontend`) connected to AgentVCS MCP server `agentvcs`.\n"
                "Execute these steps strictly:\n"
                f"1. Call MCP `get_brief` and `get_ready_tasks(plan_id='{plan_id}')` (verify frontend UI is still gated behind backend dependencies).\n"
                "2. Deliberately attempt MCP `claim(paths=['backend/routes.py'], mode='exclusive', intent='Verify conflict protection')` and verify AgentVCS rejects/contests it.\n"
                f"3. Work in parallel on Wave 1 task `frontend_types`: call MCP `assign_task(task_id='{fe_types_task_id}')`, "
                "claim `['frontend/src/types/task.ts']` (`mode='exclusive'`), report `started` progress, ensure `frontend/src/types/task.ts` defines `priority: 'low' | 'medium' | 'high'`, submit `submit_task_for_review(task_id='{fe_types_task_id}', summary='Priority TS types ready', validation_commands=['compileall'])`, and release the `task.ts` claim.\n"
                "Report the backend claim conflict outcome and Wave 1 TS completion cleanly."
            ),
        )

        with httpx.Client(base_url=base_url, timeout=20.0) as client:
            h_admin = {"Authorization": f"Bearer {admin_token}"}
            client.post(f"/orchestration/tasks/{data_task_id}/review", headers=h_admin, json={"approved": True, "note": "DB models approved"}).raise_for_status()
            client.post(f"/orchestration/tasks/{fe_types_task_id}/review", headers=h_admin, json={"approved": True, "note": "TS shapes approved"}).raise_for_status()
            ready_wave2 = client.get(
                f"/orchestration/tasks/ready?project_id={project_id}&plan_id={plan_id}",
                headers=h_admin,
            ).json()

        # Turn A2: Backend Agent A implements Wave 2 backend_api, runs backend tests, declares interface change, releases backend claims
        turn_a2 = _run_codex_turn(
            codex_exe=codex_exe,
            codex_home=codex_homes["backend"],
            repo_dir=repo_dir,
            server_url=base_url,
            project_id=project_id,
            token=be_token,
            label="p12-backend",
            last_message_file=workspace / "msg_a2.txt",
            prompt=(
                "You are Backend Agent A (`p12-backend`) continuing orchestration in Wave 2.\n"
                "Execute these steps strictly:\n"
                f"1. Call MCP `get_ready_tasks(plan_id='{plan_id}')`, `assign_task(task_id='{be_task_id}')`, and `report_task_progress(task_id='{be_task_id}', event_kind='started', summary='Implementing priority routes & repository queries').\n"
                "2. Update `backend/repository.py`, `backend/routes.py` (`GET /api/tasks?priority=...`, `POST /api/tasks`, `PATCH /api/tasks/{task_id}`), and `backend/tests/test_task_manager_api.py` to support & test `priority` (low|medium|high, default medium).\n"
                f"3. Run `{py_str} -m pytest backend/tests -q` in repo root and verify all backend tests pass.\n"
                "4. Call MCP `get_ledger` to find your active backend `claim_id`, call MCP `analyze_repository`, and call MCP `declare_interface_change` on `target='GET /api/tasks'`, `kind='route'`, "
                "`before='Tasks omit priority field and ?priority filter'`, `after='Tasks include priority (low|medium|high) and GET /api/tasks supports ?priority='`, `expected_impact='Frontend API client, form, list, and tests should integrate priority'`, with your `claim_id`.\n"
                f"5. Call MCP `submit_task_for_review(task_id='{be_task_id}', summary='Backend priority API verified', validation_commands=['task_manager_backend_tests'])`.\n"
                "6. Call MCP `release` on your backend `claim_id` with summary 'Backend priority implementation done'.\n"
                "Report test count, notice declared, and claim release result."
            ),
        )

        with httpx.Client(base_url=base_url, timeout=20.0) as client:
            h_admin = {"Authorization": f"Bearer {admin_token}"}
            client.post(f"/orchestration/tasks/{be_task_id}/review", headers=h_admin, json={"approved": True, "note": "Backend API approved"}).raise_for_status()
            ready_wave3 = client.get(
                f"/orchestration/tasks/ready?project_id={project_id}&plan_id={plan_id}",
                headers=h_admin,
            ).json()

        # Turn B2: Frontend Agent B reads notice & risks, claims frontend files, integrates UI & tests, validates via sandbox, releases claim
        turn_b2 = _run_codex_turn(
            codex_exe=codex_exe,
            codex_home=codex_homes["frontend"],
            repo_dir=repo_dir,
            server_url=base_url,
            project_id=project_id,
            token=fe_token,
            label="p12-frontend",
            last_message_file=workspace / "msg_b2.txt",
            prompt=(
                "You are Frontend Agent B (`p12-frontend`) continuing orchestration in Wave 3.\n"
                "Execute these steps strictly:\n"
                f"1. Call MCP `inbox(unread_only=True, mark_read=True)`, `get_contract_changes()`, and `get_orchestration_risks(plan_id='{plan_id}')`.\n"
                f"2. Call MCP `assign_task(task_id='{fe_task_id}')`, claim `['frontend/src/api/client.js', 'frontend/src/components/TaskForm.jsx', 'frontend/src/components/TaskList.jsx', 'frontend/src/App.jsx', 'frontend/tests/client.test.mjs']` (`mode='exclusive'`), and report `started` progress on `task_id='{fe_task_id}'`.\n"
                "3. Update those frontend files and `frontend/tests/client.test.mjs` to create, display, update, and filter tasks by `priority` (low|medium|high, default medium), preserving existing behavior.\n"
                "4. In `frontend/`, run `npm test` and `npm run build` and verify exit code 0.\n"
                f"5. Call MCP `report_task_progress(task_id='{fe_task_id}', event_kind='heartbeat', summary='Frontend build & tests passing')`, then call MCP `submit_task_for_review(task_id='{fe_task_id}', summary='Frontend priority UI ready', validation_commands=['frontend_test', 'frontend_build'])`, and call MCP `release` on your frontend `claim_id`.\n"
                "Summarize inbox notice, frontend changes, build/test output, and release."
            ),
        )

        with httpx.Client(base_url=base_url, timeout=20.0) as client:
            h_admin = {"Authorization": f"Bearer {admin_token}"}
            client.post(f"/orchestration/tasks/{fe_task_id}/review", headers=h_admin, json={"approved": True, "note": "Frontend UI approved"}).raise_for_status()
            ready_wave4 = client.get(
                f"/orchestration/tasks/ready?project_id={project_id}&plan_id={plan_id}",
                headers=h_admin,
            ).json()

        # Turn C1: QA Agent C inspects ledger/replay/risks, runs full backend + frontend verification without modifying backend/frontend files, submits QA review
        turn_c1 = _run_codex_turn(
            codex_exe=codex_exe,
            codex_home=codex_homes["qa"],
            repo_dir=repo_dir,
            server_url=base_url,
            project_id=project_id,
            token=qa_token,
            label="p12-qa",
            last_message_file=workspace / "msg_c1.txt",
            prompt=(
                "You are QA Agent C (`p12-qa`) running final Wave 4 integration verification.\n"
                "Execute these steps strictly:\n"
                f"1. Call MCP `get_execution_plan(plan_id='{plan_id}')`, `get_ready_tasks(plan_id='{plan_id}')`, `get_ledger()`, `get_orchestration_risks(plan_id='{plan_id}')`, and `replay_events(after_event_id=0)`.\n"
                f"2. Call MCP `assign_task(task_id='{qa_task_id}')` and `report_task_progress(task_id='{qa_task_id}', event_kind='started', summary='Verifying backend + frontend integration').\n"
                f"3. Run `{py_str} -m pytest backend/tests -q` in repo root and `npm test` + `npm run build` in `frontend/`. Do NOT edit any backend or frontend implementation files.\n"
                "4. Call MCP `log_decision` with title 'Phase 12 Real Multi-Agent Integration Verified' summarizing backend+frontend test results.\n"
                f"5. Call MCP `submit_task_for_review(task_id='{qa_task_id}', summary='Full integration tests passed', validation_commands=['task_manager_backend_tests', 'frontend_test', 'frontend_build'])`.\n"
                "Report exact test results and ledger observation counts."
            ),
        )

        # Finalize plan and collect authoritative server state + dashboard view + git diff
        with httpx.Client(base_url=base_url, timeout=20.0) as client:
            h_admin = {"Authorization": f"Bearer {admin_token}"}
            client.post(f"/orchestration/tasks/{qa_task_id}/review", headers=h_admin, json={"approved": True, "note": "QA verification approved"}).raise_for_status()
            final_plan = client.get(f"/orchestration/plans/{plan_id}", headers=h_admin).json()
            events = client.get(f"/events?project_id={project_id}&limit=200", headers=h_admin).json()
            overview = client.get(f"/dashboard/overview?project_id={project_id}", headers=h_admin).json()
            capabilities = client.get(f"/orchestration/capabilities?project_id={project_id}", headers=h_admin).json()
            risks = client.get(f"/orchestration/risks?project_id={project_id}&plan_id={plan_id}", headers=h_admin).json()

        git_status_lines = _git(repo_dir, "status", "--short").splitlines()
        git_diff_stat = _git(repo_dir, "diff", "--stat").splitlines()

        summary = {
            "codex_version": subprocess.run(
                [str(codex_exe), "--version"],
                check=True,
                stdout=subprocess.PIPE,
                text=True,
            ).stdout.strip(),
            "execution_mode": "real_independent_codex_cli_sessions",
            "mcp_transport": "stdio",
            "project_id": project_id,
            "plan_id": plan_id,
            "final_plan_status": final_plan["status"],
            "waves_planned": len(preview["parallel_waves"]),
            "ready_wave1_titles": [t["title"] for t in ready_initial.get("ready_tasks", [])],
            "ready_wave2_titles": [t["title"] for t in ready_wave2.get("ready_tasks", [])],
            "ready_wave3_titles": [t["title"] for t in ready_wave3.get("ready_tasks", [])],
            "ready_wave4_titles": [t["title"] for t in ready_wave4.get("ready_tasks", [])],
            "task_statuses": {t["title"]: t["status"] for t in final_plan["tasks"]},
            "turns": [turn_a1, turn_b1, turn_a2, turn_b2, turn_c1],
            "server_telemetry": {
                "event_count": len(events),
                "agents_registered": len(overview.get("agents", [])),
                "active_claims_after": sum(1 for c in overview.get("claims", []) if c.get("status") == "active"),
                "contract_changes_recorded": sum(1 for e in events if e.get("type") == "contract.declared"),
                "notices_recorded": sum(1 for e in events if e.get("type") == "notice.created"),
                "decisions_recorded": sum(1 for e in events if e.get("type") == "decision.logged"),
                "completed_tasks_by_agent": {
                    c["label"]: c["measured_metrics"]["historical_completed_tasks"]
                    for c in capabilities
                },
                "integration_checkpoints_count": len(risks.get("integration_checkpoints", [])),
            },
            "git_status_short": git_status_lines,
            "git_diff_stat": git_diff_stat,
        }
        if report_path is not None:
            report_path.parent.mkdir(parents=True, exist_ok=True)
            report_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        return summary
    finally:
        if previous_root is None:
            os.environ.pop("AGENTVCS_REPOSITORIES_ROOT", None)
        else:
            os.environ["AGENTVCS_REPOSITORIES_ROOT"] = previous_root
        if server is not None:
            server.should_exit = True
        if thread is not None:
            thread.join(timeout=5)
        shutil.rmtree(workspace, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Phase 12 real 3-agent Codex CLI orchestration validation.")
    parser.add_argument("--report", type=Path, default=None, help="Optional JSON summary output path.")
    args = parser.parse_args()
    result = run_phase12_codex_collaboration(report_path=args.report)
    print(json.dumps(result, indent=2))
    all_ok = (
        all(t["returncode"] == 0 for t in result["turns"])
        and result["final_plan_status"] == "completed"
    )
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
