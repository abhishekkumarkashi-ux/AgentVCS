"""Real multi-agent Codex CLI collaboration runner for Phase 9.

Executes independent `codex exec` MCP sessions (Backend Agent A, Frontend
Agent B, and QA Agent C) against a live isolated AgentVCS server and a
disposable git checkout of `demo/phase9_task_manager`.

Never stores or prints bearer tokens or OAuth credentials.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import json
import os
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
    r"C:\Users\hp world\.vscode\extensions\openai.chatgpt-26.1204.51411-win32-x64\bin\windows-x86_64\codex.exe"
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
        return {n for n in names if n in {"node_modules", "dist", "__pycache__", ".pytest_cache"}}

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
    _git(target_dir, "config", "user.name", "Phase9 Orchestrator")
    _git(target_dir, "config", "user.email", "phase9@example.invalid")
    _git(target_dir, "add", ".")
    _git(target_dir, "commit", "-m", "Initial Team Task Manager baseline")


def _prepare_codex_home(
    home_dir: Path,
    source_auth: Path,
    python_exe: Path,
) -> None:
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


def run_collaboration(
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
    workspace = Path(tempfile.mkdtemp(prefix="agentvcs_p9_codex_"))
    server = None
    thread = None
    try:
        db_path = workspace / "agentvcs_p9.db"
        repos_root = workspace / "repos"
        repos_root.mkdir(parents=True, exist_ok=True)
        server, thread, base_url, app = _start_server(db_path, repos_root)
        service = app.state.service
        admin, admin_token = service.create_human("Phase9 Admin", is_admin=True)
        backend_human, backend_token = service.create_human("Phase9 Backend Dev")
        frontend_human, frontend_token = service.create_human("Phase9 Frontend Dev")
        qa_human, qa_token = service.create_human("Phase9 QA Dev")

        with httpx.Client(base_url=base_url, timeout=15.0) as client:
            proj_resp = client.post(
                "/projects",
                headers={"Authorization": f"Bearer {admin_token}"},
                json={"name": "phase9-task-manager"},
            )
            proj_resp.raise_for_status()
            project = proj_resp.json()
            project_id = project["id"]
            for h in (backend_human, frontend_human, qa_human):
                m_resp = client.put(
                    f"/projects/{project_id}/members/{h['id']}",
                    headers={"Authorization": f"Bearer {admin_token}"},
                )
                m_resp.raise_for_status()

        repo_dir = repos_root / project_id
        _copy_task_manager(repo_dir)

        codex_homes = {}
        for key in ("backend", "frontend", "qa"):
            codex_homes[key] = workspace / f"codex_home_{key}"
            _prepare_codex_home(codex_homes[key], source_auth, python_exe)

        py_str = str(python_exe)

        # Turn A1: Backend Agent claims backend files, adds `priority`, runs pytest, holds claim
        turn_a1 = _run_codex_turn(
            codex_exe=codex_exe,
            codex_home=codex_homes["backend"],
            repo_dir=repo_dir,
            server_url=base_url,
            project_id=project_id,
            token=backend_token,
            label="p9-backend",
            last_message_file=workspace / "msg_a1.txt",
            prompt=(
                "You are Backend Agent A (`p9-backend`) connected to the AgentVCS MCP server `agentvcs`.\n"
                "Do these steps in order:\n"
                "1. Call MCP `get_brief` and `get_ledger`.\n"
                "2. Call MCP `claim` with exclusive mode on paths: "
                "[\"backend/database.py\", \"backend/schemas.py\", \"backend/repository.py\", "
                "\"backend/routes.py\", \"backend/tests/test_task_manager_api.py\"] "
                "and intent \"Add task priority field and filter to backend API\".\n"
                "3. Implement task `priority` (`\"low\" | \"medium\" | \"high\"`, default `\"medium\"`) in SQLite "
                "(`backend/database.py`), Pydantic models (`backend/schemas.py`), repository queries (`backend/repository.py`), "
                "and routes (`GET /api/tasks?priority=...`, `POST /api/tasks`, `PATCH /api/tasks/{task_id}`) in `backend/routes.py`.\n"
                "4. Update `backend/tests/test_task_manager_api.py` to test task `priority` creation, update, validation, and filtering.\n"
                f"5. Run `{py_str} -m pytest backend/tests -q` in the repo root and confirm all tests pass.\n"
                "6. IMPORTANT: Do NOT call `release` yet in this turn — keep your backend claim held while waiting for frontend coordination.\n"
                "Summarize the claim_id, test count, and modified files concisely."
            ),
        )

        # Turn B1: Frontend Agent tests conflict against backend/routes.py, then claims frontend files
        turn_b1 = _run_codex_turn(
            codex_exe=codex_exe,
            codex_home=codex_homes["frontend"],
            repo_dir=repo_dir,
            server_url=base_url,
            project_id=project_id,
            token=frontend_token,
            label="p9-frontend",
            last_message_file=workspace / "msg_b1.txt",
            prompt=(
                "You are Frontend Agent B (`p9-frontend`) connected to the AgentVCS MCP server `agentvcs`.\n"
                "Do these steps in order:\n"
                "1. Call MCP `get_brief` and `get_ledger`.\n"
                "2. Attempt MCP `claim` on `[\"backend/routes.py\"]` (`mode=\"exclusive\"`) to confirm AgentVCS rejects conflicting backend ownership.\n"
                "3. Then call MCP `claim` (`mode=\"exclusive\"`) on your assigned frontend files: "
                "[\"frontend/src/api/client.js\", \"frontend/src/components/TaskForm.jsx\", "
                "\"frontend/src/components/TaskList.jsx\", \"frontend/src/App.jsx\", \"frontend/tests/client.test.mjs\"] "
                "with intent \"Integrate task priority UI and tests once backend contract notice arrives\".\n"
                "4. IMPORTANT: Do NOT release your frontend claim in this turn yet, and do not modify files yet.\n"
                "Report the conflict status returned for `backend/routes.py` and the `claim_id` granted for frontend files."
            ),
        )

        # Turn A2: Backend Agent declares contract change, runs analyze_repository, releases claim
        turn_a2 = _run_codex_turn(
            codex_exe=codex_exe,
            codex_home=codex_homes["backend"],
            repo_dir=repo_dir,
            server_url=base_url,
            project_id=project_id,
            token=backend_token,
            label="p9-backend",
            last_message_file=workspace / "msg_a2.txt",
            prompt=(
                "You are Backend Agent A (`p9-backend`) continuing work on AgentVCS.\n"
                "Do these steps in order:\n"
                "1. Call MCP `get_ledger` to look up your active backend `claim_id`.\n"
                "2. Call MCP `analyze_repository` so AgentVCS refreshes the Python AST dependency graph.\n"
                "3. Call MCP `declare_interface_change` with target `\"GET /api/tasks\"`, kind `\"route\"`, "
                "before `\"TaskResponse and GET /api/tasks omit priority\"`, "
                "after `\"TaskResponse includes priority (low|medium|high, default medium); GET /api/tasks accepts ?priority= filter\"`, "
                "expected_impact `\"Frontend task client, form, list, and tests should display, edit, and filter task priority\"`, "
                "and your backend `claim_id`.\n"
                "4. Call MCP `release` on your backend `claim_id` with summary \"Backend task priority API and tests completed\".\n"
                "Report the analysis node/edge counts, contract change event, and claim release result."
            ),
        )

        # Turn B2: Frontend Agent reads inbox notice, implements priority UI/tests, runs npm test & build, releases claim
        turn_b2 = _run_codex_turn(
            codex_exe=codex_exe,
            codex_home=codex_homes["frontend"],
            repo_dir=repo_dir,
            server_url=base_url,
            project_id=project_id,
            token=frontend_token,
            label="p9-frontend",
            last_message_file=workspace / "msg_b2.txt",
            prompt=(
                "You are Frontend Agent B (`p9-frontend`) continuing work on AgentVCS.\n"
                "Do these steps in order:\n"
                "1. Call MCP `inbox` (`unread_only=true`, `mark_read=true`) and `get_contract_changes` to inspect Agent A's notice.\n"
                "2. Call MCP `get_ledger` to confirm your active frontend `claim_id`.\n"
                "3. Update `frontend/src/api/client.js`, `frontend/src/components/TaskForm.jsx`, "
                "`frontend/src/components/TaskList.jsx`, `frontend/src/App.jsx`, and `frontend/tests/client.test.mjs` "
                "to support task `priority` (`\"low\"`, `\"medium\"`, `\"high\"`, default `\"medium\"`), including filter/query support and unit test coverage.\n"
                "4. In `frontend/`, run `npm test` and `npm run build` and verify both exit 0.\n"
                "5. Call MCP `release` on your frontend `claim_id` with summary \"Frontend task priority UI and tests completed\".\n"
                "Summarize the notice received, modified frontend files, test/build results, and release confirmation."
            ),
        )

        # Turn C1: QA Agent inspects ledger/replay, runs both test suites, logs QA decision
        turn_c1 = _run_codex_turn(
            codex_exe=codex_exe,
            codex_home=codex_homes["qa"],
            repo_dir=repo_dir,
            server_url=base_url,
            project_id=project_id,
            token=qa_token,
            label="p9-qa",
            last_message_file=workspace / "msg_c1.txt",
            prompt=(
                "You are QA Agent C (`p9-qa`) connected to AgentVCS.\n"
                "Do these steps in order:\n"
                "1. Call MCP `get_ledger` and `replay_events` (`after_event_id=0`).\n"
                f"2. Run `{py_str} -m pytest backend/tests -q` in the repo root.\n"
                "3. Run `npm test` and `npm run build` in `frontend/`.\n"
                "4. Call MCP `log_decision` with title `\"Phase 9 Task Priority Integration Verified\"`, "
                "description summarizing the backend+frontend test & build results, "
                "reasoning `\"Verified schema alignment, contract notice delivery, and clean test suites across independent agent sessions\"`, "
                "and `related_files=[\"backend/routes.py\", \"frontend/src/api/client.js\"]`.\n"
                "Report all observed counts cleanly."
            ),
        )

        # Collect server-side authoritative ledger, events, and git diff summary
        with httpx.Client(base_url=base_url, timeout=15.0) as client:
            headers = {"Authorization": f"Bearer {admin_token}"}
            events_resp = client.get("/events", params={"project_id": project_id, "limit": 200}, headers=headers)
            events_resp.raise_for_status()
            events = events_resp.json()
            overview_resp = client.get("/dashboard/overview", params={"project_id": project_id}, headers=headers)
            overview_resp.raise_for_status()
            overview = overview_resp.json()

        git_stat = _git(repo_dir, "status", "--short")
        summary = {
            "codex_version": subprocess.run(
                [str(codex_exe), "--version"],
                check=True,
                stdout=subprocess.PIPE,
                text=True,
            ).stdout.strip(),
            "mcp_transport": "stdio",
            "project_id": project_id,
            "turns": [turn_a1, turn_b1, turn_a2, turn_b2, turn_c1],
            "event_count": len(events),
            "event_types": [e.get("type") for e in events],
            "agents_registered": len(overview.get("agents", [])),
            "active_agents": overview.get("active_agents"),
            "active_claims_after": sum(1 for c in overview.get("claims", []) if c.get("status") == "active"),
            "contract_changes_recorded": sum(1 for e in events if e.get("type") == "contract.declared"),
            "notices_recorded": sum(1 for e in events if e.get("type") == "notice.created"),
            "decisions_recorded": sum(1 for e in events if e.get("type") == "decision.logged"),
            "git_status_short": git_stat.splitlines(),
        }
        if report_path is not None:
            report_path.parent.mkdir(parents=True, exist_ok=True)
            report_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        return summary
    finally:
        if server is not None:
            server.should_exit = True
        if thread is not None:
            thread.join(timeout=5)
        shutil.rmtree(workspace, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Phase 9 multi-agent Codex CLI collaboration.")
    parser.add_argument("--report", type=Path, default=None, help="Optional JSON summary output path.")
    args = parser.parse_args()
    result = run_collaboration(report_path=args.report)
    print(json.dumps(result, indent=2))
    all_ok = all(t["returncode"] == 0 for t in result["turns"])
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
