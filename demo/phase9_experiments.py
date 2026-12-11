"""Reproducible Phase 9 experiments for conflict prevention, contract changes,
end-to-end Task Manager validation, and failure recovery / security boundaries.

All operations run against isolated temporary databases, repositories, and
ephemeral loopback servers so production data is never touched.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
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
TASK_MANAGER_ROOT = REPO_ROOT / "demo" / "phase9_task_manager"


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


def _copy_task_manager(target_dir: Path) -> None:
    def _ignore(_src: str, names: list[str]) -> set[str]:
        return {n for n in names if n in {"node_modules", "dist", "__pycache__", ".pytest_cache"}}

    shutil.copytree(TASK_MANAGER_ROOT, target_dir, ignore=_ignore)
    src_modules = TASK_MANAGER_ROOT / "frontend" / "node_modules"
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
    _git(target_dir, "init", "-b", "main")
    _git(target_dir, "config", "user.name", "Phase9 Experiment")
    _git(target_dir, "config", "user.email", "phase9-exp@example.invalid")
    (target_dir / ".gitignore").write_text(
        "node_modules/\ndist/\n__pycache__/\n.pytest_cache/\n*.db\n*.py[cod]\n",
        encoding="utf-8",
    )
    _git(target_dir, "add", ".")
    _git(target_dir, "commit", "-m", "Initial baseline")


class _MutableClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 11, 9, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now = self.now + timedelta(seconds=seconds)


def run_conflict_experiments() -> dict[str, Any]:
    """Run all Phase 9 conflict prevention scenarios on an isolated database."""
    from fastapi.testclient import TestClient
    from server.main import create_app
    from server.models.schemas import AgentCreate, ClaimCreate, ClaimResultStatus, ProjectCreate

    clock = _MutableClock()
    with tempfile.TemporaryDirectory(prefix="agentvcs_p9_conflict_") as tmp:
        db_path = Path(tmp) / "conflict.db"
        app = create_app(str(db_path))
        service = app.state.service
        service.clock = clock
        admin, admin_token = service.create_human("Admin", is_admin=True)
        h_backend, tok_backend = service.create_human("Backend")
        h_frontend, tok_frontend = service.create_human("Frontend")
        project = service.create_project(ProjectCreate(name="conflict-lab"), admin["id"])
        service.add_project_member(project.id, h_backend["id"], admin["id"])
        service.add_project_member(project.id, h_frontend["id"], admin["id"])

        a_backend = service.register_agent(
            AgentCreate(project_id=project.id, tool="codex", label="exp-backend"),
            h_backend["id"],
        )
        a_frontend = service.register_agent(
            AgentCreate(project_id=project.id, tool="codex", label="exp-frontend"),
            h_frontend["id"],
        )

        # 1. Same-file exclusive conflict
        c_file = service.claim(
            ClaimCreate(
                project_id=project.id,
                agent_id=a_backend.id,
                paths=["backend/routes.py"],
                intent="Modify task routes",
                lease_seconds=120,
            ),
            h_backend["id"],
        )
        assert c_file.status == ClaimResultStatus.GRANTED
        c_same_conflict = service.claim(
            ClaimCreate(
                project_id=project.id,
                agent_id=a_frontend.id,
                paths=["backend/routes.py"],
                intent="Attempt conflicting route edit",
            ),
            h_frontend["id"],
        )
        assert c_same_conflict.status == ClaimResultStatus.CONTESTED

        # 2. Child path attempts blocked by parent prefix claim and vice-versa
        c_parent = service.claim(
            ClaimCreate(
                project_id=project.id,
                agent_id=a_backend.id,
                paths=["backend/services/"],
                intent="Own backend services package",
                lease_seconds=120,
            ),
            h_backend["id"],
        )
        assert c_parent.status == ClaimResultStatus.GRANTED
        c_child_blocked = service.claim(
            ClaimCreate(
                project_id=project.id,
                agent_id=a_frontend.id,
                paths=["backend/services/auth.py"],
                intent="Edit child inside owned dir",
            ),
            h_frontend["id"],
        )
        assert c_child_blocked.status == ClaimResultStatus.CONTESTED

        c_parent_blocked = service.claim(
            ClaimCreate(
                project_id=project.id,
                agent_id=a_frontend.id,
                paths=["backend/"],
                intent="Attempt parent directory claim covering backend/routes.py",
            ),
            h_frontend["id"],
        )
        assert c_parent_blocked.status == ClaimResultStatus.CONTESTED

        c_bare_name_rule = service.claim(
            ClaimCreate(
                project_id=project.id,
                agent_id=a_frontend.id,
                paths=["backend"],
                intent="Parent directory path without trailing slash overlaps child claim backend/routes.py",
            ),
            h_frontend["id"],
        )
        assert c_bare_name_rule.status == ClaimResultStatus.CONTESTED

        c_sibling_dir = service.claim(
            ClaimCreate(
                project_id=project.id,
                agent_id=a_frontend.id,
                paths=["backend_v2/routes.py"],
                intent="Non-overlapping sibling directory does not collide with backend",
            ),
            h_frontend["id"],
        )
        assert c_sibling_dir.status == ClaimResultStatus.GRANTED
        if c_sibling_dir.claim_id:
            service.release(c_sibling_dir.claim_id, a_frontend.id, h_frontend["id"], summary="Sibling check cleanup")

        # 3. Heartbeat renewal extends lease cleanly
        hb = service.heartbeat(c_file.claim_id, a_backend.id, h_backend["id"], lease_seconds=300)
        assert hb.lease_expires_at > c_file.lease_expires_at

        # 4. Expired lease + takeover after simulated agent termination
        clock.advance(400)
        c_takeover = service.claim(
            ClaimCreate(
                project_id=project.id,
                agent_id=a_frontend.id,
                paths=["backend/routes.py"],
                intent="Recover expired backend/routes.py claim",
                lease_seconds=120,
            ),
            h_frontend["id"],
        )
        assert c_takeover.status == ClaimResultStatus.GRANTED

        # 5. Release and immediate re-claim
        released = service.release(c_takeover.claim_id, a_frontend.id, h_frontend["id"], summary="Done")
        assert released.status == "done"
        c_reclaimed = service.claim(
            ClaimCreate(
                project_id=project.id,
                agent_id=a_backend.id,
                paths=["backend/routes.py"],
                intent="Re-claim after explicit release",
            ),
            h_backend["id"],
        )
        assert c_reclaimed.status == ClaimResultStatus.GRANTED
        service.release(c_reclaimed.claim_id, a_backend.id, h_backend["id"], summary="Cleanup")

        # 6. Concurrent exclusive claim race via HTTP TestClient
        worker_tokens: list[tuple[str, str]] = []
        for idx in range(8):
            hu, htok = service.create_human(f"RaceWorker-{idx}")
            service.add_project_member(project.id, hu["id"], admin["id"])
            ag = service.register_agent(
                AgentCreate(project_id=project.id, tool="codex", label=f"race-{idx}"),
                hu["id"],
            )
            worker_tokens.append((ag.id, htok))

        with TestClient(app) as client:
            def _race_call(item: tuple[str, str]) -> int:
                ag_id, htok = item
                resp = client.post(
                    "/claims",
                    headers={"Authorization": f"Bearer {htok}"},
                    json={
                        "project_id": project.id,
                        "agent_id": ag_id,
                        "paths": ["backend/app.py"],
                        "intent": "concurrent race test",
                    },
                )
                return resp.status_code

            with ThreadPoolExecutor(max_workers=8) as pool:
                statuses = list(pool.map(_race_call, worker_tokens))

        granted_count = statuses.count(200)
        contested_count = statuses.count(409)
        assert granted_count == 1
        assert contested_count == 7

        return {
            "same_file_conflict_status": c_same_conflict.status.value,
            "child_blocked_by_parent_dir": c_child_blocked.status.value,
            "parent_dir_blocked_by_child_file": c_parent_blocked.status.value,
            "bare_dir_blocked_by_child_file": c_bare_name_rule.status.value,
            "sibling_dir_granted": c_sibling_dir.status.value,
            "heartbeat_extended": hb.lease_expires_at > c_file.lease_expires_at,
            "expired_lease_takeover_status": c_takeover.status.value,
            "explicit_release_reclaim_status": c_reclaimed.status.value,
            "concurrent_8_workers_granted": granted_count,
            "concurrent_8_workers_contested": contested_count,
        }


def run_contract_change_experiment() -> dict[str, Any]:
    """Verify contract change notification + Python AST dependency boundaries."""
    from server.analysis.service import AnalysisService
    from server.main import create_app
    from server.models.schemas import (
        AgentCreate,
        ClaimCreate,
        ContractCreate,
        ProjectCreate,
    )

    with tempfile.TemporaryDirectory(prefix="agentvcs_p9_contract_") as tmp:
        root = Path(tmp)
        repos_root = root / "repos"
        repos_root.mkdir(parents=True, exist_ok=True)
        prev_repos = os.environ.get("AGENTVCS_REPOSITORIES_ROOT")
        os.environ["AGENTVCS_REPOSITORIES_ROOT"] = str(repos_root)
        try:
            app = create_app(str(root / "contract.db"))
            service = app.state.service
            analysis = AnalysisService(service.repository, service.clock)
            admin, _ = service.create_human("Admin", is_admin=True)
            h_back, _ = service.create_human("Backend")
            h_front, _ = service.create_human("Frontend")
            project = service.create_project(ProjectCreate(name="contract-lab"), admin["id"])
            service.add_project_member(project.id, h_back["id"], admin["id"])
            service.add_project_member(project.id, h_front["id"], admin["id"])

            checkout = repos_root / project.id
            _copy_task_manager(checkout)

            a_back = service.register_agent(
                AgentCreate(project_id=project.id, tool="codex", label="contract-backend"),
                h_back["id"],
            )
            a_front = service.register_agent(
                AgentCreate(project_id=project.id, tool="codex", label="contract-frontend"),
                h_front["id"],
            )

            # Analyze repo before changes
            analyzed = analysis.analyze_project(project.id, h_back["id"], checkout)
            blast = analysis.calculate_blast_radius(
                project.id, h_back["id"], ["backend/schemas.py"], depth=5
            )
            affected_python = sorted(item["path"] for item in blast.get("affected_files", []))
            assert "backend/routes.py" in affected_python
            assert "backend/repository.py" in affected_python
            assert "frontend/src/api/client.js" not in affected_python

            c_back = service.claim(
                ClaimCreate(
                    project_id=project.id,
                    agent_id=a_back.id,
                    paths=["backend/schemas.py", "backend/routes.py"],
                    intent="Add priority field to GET /api/tasks",
                ),
                h_back["id"],
            )
            c_front = service.claim(
                ClaimCreate(
                    project_id=project.id,
                    agent_id=a_front.id,
                    paths=["frontend/src/api/client.js", "frontend/src/App.jsx"],
                    intent="Integrate updated task schema",
                ),
                h_front["id"],
            )
            assert c_back.claim_id and c_front.claim_id

            # Part 1: Target matching an analyzed Python file notifies Python dependents (e.g. QA holding backend tests),
            # and does NOT statically detect JS frontend files.
            h_qa, _ = service.create_human("QA")
            service.add_project_member(project.id, h_qa["id"], admin["id"])
            a_qa = service.register_agent(
                AgentCreate(project_id=project.id, tool="codex", label="contract-qa"),
                h_qa["id"],
            )
            c_qa = service.claim(
                ClaimCreate(
                    project_id=project.id,
                    agent_id=a_qa.id,
                    paths=["backend/tests/test_task_manager_api.py"],
                    intent="Run integration tests on backend contract",
                ),
                h_qa["id"],
            )
            assert c_qa.claim_id

            py_change = service.declare_interface_change(
                ContractCreate(
                    project_id=project.id,
                    agent_id=a_back.id,
                    claim_id=c_back.claim_id,
                    target="backend/schemas.py",
                    kind="schema",
                    before="TaskResponse omits priority",
                    after="TaskResponse adds priority field",
                    expected_impact="Backend routes and tests consuming schemas need update.",
                ),
                h_back["id"],
            )
            qa_inbox = service.list_inbox(project.id, a_qa.id, h_qa["id"], unread_only=True)
            front_inbox_after_py = service.list_inbox(project.id, a_front.id, h_front["id"], unread_only=True)
            assert len(qa_inbox) == 1
            assert len(front_inbox_after_py) == 0

            # Part 2: Declaring an HTTP route target ("GET /api/tasks") does not resolve to a single Python file,
            # so AgentVCS triggers its conservative project-wide active-claim notification fallback to frontend.
            route_change = service.declare_interface_change(
                ContractCreate(
                    project_id=project.id,
                    agent_id=a_back.id,
                    claim_id=c_back.claim_id,
                    target="GET /api/tasks",
                    kind="route",
                    before="GET /api/tasks returns TaskResponse without priority",
                    after="GET /api/tasks returns TaskResponse with priority and supports ?priority= filter",
                    expected_impact="Frontend client.js and task components must parse and display priority.",
                ),
                h_back["id"],
            )
            inbox_items = service.list_inbox(project.id, a_front.id, h_front["id"], unread_only=True)
            assert len(inbox_items) >= 1
            assert any("priority" in json.dumps(item.payload).lower() for item in inbox_items)

            return {
                "python_files_analyzed": analyzed["file_count"],
                "blast_radius_for_backend_schemas": affected_python,
                "cross_language_js_detected_by_ast": "frontend/src/api/client.js" in affected_python,
                "python_target_contract_id": py_change.id,
                "python_target_notified_agents": py_change.likely_impact.get("affected_agents", []),
                "frontend_notified_when_target_is_python_only": len(front_inbox_after_py) > 0,
                "route_target_contract_id": route_change.id,
                "route_target_analysis_complete": route_change.likely_impact.get("analysis_complete"),
                "route_target_notified_agents": route_change.likely_impact.get("affected_agents", []),
                "frontend_inbox_notices_on_route_change": len(inbox_items),
            }
        finally:
            if prev_repos is None:
                os.environ.pop("AGENTVCS_REPOSITORIES_ROOT", None)
            else:
                os.environ["AGENTVCS_REPOSITORIES_ROOT"] = prev_repos


def run_e2e_app_validation() -> dict[str, Any]:
    """Run live uvicorn FastAPI backend + real JS client CRUD + Vite build validation."""
    from demo.phase9_task_manager.backend.app import create_app as create_tm_app

    with tempfile.TemporaryDirectory(prefix="agentvcs_p9_e2e_") as tmp:
        tm_db = Path(tmp) / "task_manager_e2e.db"
        app = create_tm_app(tm_db)
        port = _free_port()
        server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=port, log_level="critical", access_log=False)
        )
        server.install_signal_handlers = lambda: None
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        base_url = f"http://127.0.0.1:{port}"
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            else:
                raise RuntimeError("Task Manager backend timed out starting")

            # Live JS client -> Live FastAPI HTTP + SQLite roundtrip using Node
            node_script = (
                "import { createApiClient, ApiError } from './src/api/client.js';\n"
                f"const api = createApiClient({{ baseUrl: '{base_url}' }});\n"
                "const health = await api.health();\n"
                "if (health.status !== 'ok') throw new Error('health failed');\n"
                "const reg = await api.register({ username: 'e2euser', password: 'Password123!', displayName: 'E2E User' });\n"
                "const created = await api.createTask(reg.token, { title: 'Verify integration', description: 'Live DB', status: 'todo' });\n"
                "const listed = await api.listTasks(reg.token);\n"
                "if (listed.total !== 1 || listed.tasks[0].id !== created.id) throw new Error('list mismatch');\n"
                "const updated = await api.updateTask(reg.token, created.id, { status: 'done' });\n"
                "if (updated.status !== 'done') throw new Error('update mismatch');\n"
                "await api.deleteTask(reg.token, created.id);\n"
                "let got404 = false;\n"
                "try { await api.updateTask(reg.token, created.id, { status: 'todo' }); } catch (e) { got404 = e instanceof ApiError && e.status === 404; }\n"
                "if (!got404) throw new Error('expected 404 on deleted task');\n"
                "await api.logout(reg.token);\n"
                "console.log(JSON.stringify({ live_crud_ok: true, task_id: created.id }));\n"
            )
            node_proc = subprocess.run(
                ["node", "--input-type=module", "-e", node_script],
                cwd=TASK_MANAGER_ROOT / "frontend",
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            crud_report = json.loads(node_proc.stdout.strip())

            # Run backend pytest + frontend node:test + vite build
            py_proc = subprocess.run(
                [sys.executable, "-m", "pytest", "demo/phase9_task_manager/backend/tests", "-q"],
                cwd=REPO_ROOT,
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            npm_cmd = "npm.cmd" if os.name == "nt" else "npm"
            fe_test = subprocess.run(
                [npm_cmd, "test"],
                cwd=TASK_MANAGER_ROOT / "frontend",
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            fe_build = subprocess.run(
                [npm_cmd, "run", "build"],
                cwd=TASK_MANAGER_ROOT / "frontend",
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            return {
                "live_js_client_to_fastapi_crud": crud_report["live_crud_ok"],
                "backend_pytest_passed": py_proc.returncode == 0,
                "frontend_unit_tests_passed": fe_test.returncode == 0,
                "frontend_vite_build_passed": fe_build.returncode == 0,
            }
        finally:
            server.should_exit = True
            thread.join(timeout=5)


def run_recovery_and_security_suite() -> dict[str, Any]:
    """Verify server/MCP restart, SQLite backup/restore, and security trust boundaries."""
    from fastapi.testclient import TestClient
    from server.main import create_app
    from server.models.schemas import AgentCreate, ClaimCreate, ProjectCreate
    from server.storage.backup import create_sqlite_backup, restore_sqlite_backup, verify_sqlite_backup

    with tempfile.TemporaryDirectory(prefix="agentvcs_p9_sec_") as tmp:
        root = Path(tmp)
        db_path = root / "prod_isolated.db"
        backup_path = root / "backup.db"
        restored_path = root / "restored.db"

        app1 = create_app(str(db_path))
        svc1 = app1.state.service
        admin, admin_tok = svc1.create_human("Admin", is_admin=True)
        h1, tok1 = svc1.create_human("Alice")
        h2, tok2 = svc1.create_human("Bob")
        proj1 = svc1.create_project(ProjectCreate(name="proj-one"), admin["id"])
        proj2 = svc1.create_project(ProjectCreate(name="proj-two"), admin["id"])
        svc1.add_project_member(proj1.id, h1["id"], admin["id"])
        svc1.add_project_member(proj2.id, h2["id"], admin["id"])
        a1 = svc1.register_agent(AgentCreate(project_id=proj1.id, tool="codex", label="alice-1"), h1["id"])
        a2 = svc1.register_agent(AgentCreate(project_id=proj2.id, tool="codex", label="bob-2"), h2["id"])

        claim = svc1.claim(
            ClaimCreate(project_id=proj1.id, agent_id=a1.id, paths=["backend/app.py"], intent="Edit app"),
            h1["id"],
        )

        # Simulate API server restart against the same DB
        app2 = create_app(str(db_path))
        with TestClient(app2) as client:
            ledger = client.get(
                "/ledger",
                params={"project_id": proj1.id, "agent_id": a1.id},
                headers={"Authorization": f"Bearer {tok1}"},
            )
            assert ledger.status_code == 200
            assert len(ledger.json()["claims"]) == 1

            # Cross-project authorization check
            cross_proj = client.get(
                "/ledger",
                params={"project_id": proj2.id, "agent_id": a2.id},
                headers={"Authorization": f"Bearer {tok1}"},
            )
            assert cross_proj.status_code == 403

            # Agent impersonation attempt check (Bob tries claiming/heartbeating as Alice's agent)
            impersonate = client.post(
                f"/claims/{claim.claim_id}/heartbeat",
                headers={"Authorization": f"Bearer {tok2}"},
                json={"agent_id": a1.id, "lease_seconds": 60},
            )
            assert impersonate.status_code in (403, 404)

            # Unauthenticated access rejected
            unauth = client.get("/ledger", params={"project_id": proj1.id, "agent_id": a1.id})
            assert unauth.status_code == 401

            # Verify brief untrusted data isolation preserves content_safety warning
            brief_resp = client.post(
                "/intelligence/brief",
                json={"project_id": proj1.id, "agent_id": a1.id, "task": "Inspect claims"},
                headers={"Authorization": f"Bearer {tok1}"},
            )
            assert brief_resp.status_code == 200
            assert brief_resp.json().get("content_safety") is not None

            # Verify plaintext tokens never leak in events
            events = client.get("/events", params={"project_id": proj1.id}, headers={"Authorization": f"Bearer {admin_tok}"}).json()
            serialized_events = json.dumps(events)
            assert tok1 not in serialized_events
            assert tok2 not in serialized_events
            assert admin_tok not in serialized_events

        # Safe online SQLite backup, integrity check, and non-destructive restore
        create_sqlite_backup(db_path, backup_path)
        verify_info = verify_sqlite_backup(backup_path)
        assert verify_info["integrity_check"] == "ok"
        restore_sqlite_backup(backup_path, restored_path, force=False)

        app_restored = create_app(str(restored_path))
        with TestClient(app_restored) as restored_client:
            restored_ledger = restored_client.get(
                "/ledger",
                params={"project_id": proj1.id, "agent_id": a1.id},
                headers={"Authorization": f"Bearer {tok1}"},
            )
            assert restored_ledger.status_code == 200
            assert restored_ledger.json()["claims"][0]["id"] == claim.claim_id
            assert a2.id  # ensure created cleanly

        return {
            "api_restart_claim_preserved": True,
            "cross_project_blocked_status": cross_proj.status_code,
            "impersonation_blocked_status": impersonate.status_code,
            "unauthenticated_blocked_status": unauth.status_code,
            "tokens_absent_from_events": True,
            "backup_integrity": verify_info["integrity_check"],
            "restored_db_claim_verified": True,
        }


def run_all() -> dict[str, Any]:
    return {
        "conflict_experiments": run_conflict_experiments(),
        "contract_change_experiment": run_contract_change_experiment(),
        "e2e_app_validation": run_e2e_app_validation(),
        "recovery_and_security": run_recovery_and_security_suite(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    results = run_all()
    payload = json.dumps(results, indent=2)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
