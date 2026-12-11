"""Reproducible Phase 11 autonomous orchestration benchmark suite.

Measures across 2, 4, 8, 16, and 32 agents:
- task decomposition overhead
- assignment recommendation latency
- scheduler ready-task query latency
- dependency graph scheduling throughput
- concurrent progress updates
- heartbeat processing
- stalled task detection
- recovery recommendation latency
- approval processing
- dashboard orchestration queries
- multi-agent task completion throughput

Includes an apples-to-apples Phase 10 SQLite claim baseline on the same machine and
peak memory tracking via tracemalloc.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import platform
import statistics
import sys
import tempfile
import time
import tracemalloc
from typing import Any

from fastapi.testclient import TestClient

from server.main import create_app
from server.models.schemas import AgentCreate, ClaimCreate, ClaimMode
from server.orchestration.planner import decompose_goal
from server.orchestration.schemas import (
    AgentCapabilityUpsert,
    ApprovalCreateRequest,
    ApprovalDecisionRequest,
    AssignmentMode,
    ExecutionPlanCreate,
    TaskAssignRequest,
    TaskDraftSpec,
    TaskProgressCreate,
    TaskReviewDecisionRequest,
    TaskReviewSubmitRequest,
)
from server.orchestration.service import OrchestrationService
from server.services.core import CoreService
from server.storage.sqlite_repo import SQLiteRepository


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[max(0, (95 * len(ordered) + 99) // 100 - 1)]


def _stats(latencies_ms: list[float], elapsed_s: float, *, errors: int = 0) -> dict[str, Any]:
    if not latencies_ms:
        return {
            "count": 0,
            "avg_ms": 0.0,
            "median_ms": 0.0,
            "p95_ms": 0.0,
            "throughput_ops_s": 0.0,
            "error_rate": 0.0,
        }
    return {
        "count": len(latencies_ms),
        "avg_ms": round(statistics.mean(latencies_ms), 4),
        "median_ms": round(statistics.median(latencies_ms), 4),
        "p95_ms": round(_p95(latencies_ms), 4),
        "throughput_ops_s": round(len(latencies_ms) / max(elapsed_s, 1e-6), 2),
        "error_rate": round(errors / max(len(latencies_ms), 1), 4),
    }


def _benchmark_tier(worker_count: int) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix=f"avcs-p11-bench-{worker_count}-") as tmp:
        tmp_path = Path(tmp)
        db_path = str(tmp_path / "bench.db")
        app = create_app(db_path)
        core: CoreService = app.state.service
        orch: OrchestrationService = app.state.orchestration_service
        admin, admin_token, proj = core.initialize(f"bench-{worker_count}", "Bench Admin")
        agents = [
            core.register_agent(AgentCreate(project_id=proj.id, tool="codex", label=f"agent-{i}"), admin["id"])
            for i in range(worker_count)
        ]
        for idx, agent in enumerate(agents):
            skills = ["python_backend", "testing_qa"] if idx % 2 == 0 else ["react_frontend", "js_ts"]
            orch.upsert_agent_capabilities(
                agent.id,
                AgentCapabilityUpsert(project_id=proj.id, declared_skills=skills, max_concurrent_tasks=4),
                admin["id"],
            )

        # 1. Task decomposition overhead
        decomp_latencies: list[float] = []
        t0 = time.perf_counter()
        for _ in range(10):
            s = time.perf_counter()
            decompose_goal(
                "Build a complete authentication system with backend APIs, frontend login pages, database models and tests."
            )
            decomp_latencies.append((time.perf_counter() - s) * 1000.0)
        decomp_elapsed = time.perf_counter() - t0

        # 2. Plan creation + approval processing
        approval_latencies: list[float] = []
        task_specs = [
            TaskDraftSpec(
                key=f"work_{i}",
                title=f"Parallel Module {i}",
                description="Backend or frontend slice",
                required_capabilities=["python_backend"] if i % 2 == 0 else ["react_frontend"],
                relevant_files=[f"src/mod_{i}.py"],
            )
            for i in range(worker_count)
        ]
        t_app0 = time.perf_counter()
        plan = orch.create_execution_plan(
            ExecutionPlanCreate(
                project_id=proj.id,
                goal=f"Parallel {worker_count}-agent sprint",
                tasks=task_specs,
                request_approval=True,
            ),
            admin["id"],
        )
        t_dec = time.perf_counter()
        orch.decide_approval(plan["pending_approval_id"], ApprovalDecisionRequest(approved=True), admin["id"])
        approval_latencies.append((time.perf_counter() - t_dec) * 1000.0)
        orch.activate_execution_plan(plan["id"], admin["id"])
        approval_elapsed = time.perf_counter() - t_app0

        tasks = plan["tasks"]

        # 3. Assignment recommendation + scheduler ready-task queries + dependency graph scheduling
        rec_latencies: list[float] = []
        t_rec0 = time.perf_counter()
        for t in tasks:
            s = time.perf_counter()
            orch.recommend_task_assignment(t["id"], admin["id"])
            rec_latencies.append((time.perf_counter() - s) * 1000.0)
        rec_elapsed = time.perf_counter() - t_rec0

        sched_latencies: list[float] = []
        t_sched0 = time.perf_counter()
        for i in range(max(4, min(worker_count, 16))):
            s = time.perf_counter()
            orch.get_ready_tasks(proj.id, admin["id"], plan_id=plan["id"])
            sched_latencies.append((time.perf_counter() - s) * 1000.0)
        sched_elapsed = time.perf_counter() - t_sched0

        preview_latencies: list[float] = []
        t_prev0 = time.perf_counter()
        for _ in range(5):
            s = time.perf_counter()
            orch.preview_execution_plan(plan["id"], admin["id"])
            preview_latencies.append((time.perf_counter() - s) * 1000.0)
        preview_elapsed = time.perf_counter() - t_prev0

        # Assign one task per agent cleanly
        for i, task in enumerate(tasks):
            orch.assign_task(
                task["id"],
                TaskAssignRequest(agent_id=agents[i].id, mode=AssignmentMode.RECOMMENDED),
                admin["id"],
            )

        # 4. Concurrent progress updates & heartbeat processing across worker_count threads
        def _progress_worker(idx: int) -> tuple[float, float, int]:
            err = 0
            local_repo = SQLiteRepository(db_path)
            try:
                local_orch = OrchestrationService(local_repo)
                s1 = time.perf_counter()
                local_orch.report_task_progress(
                    tasks[idx]["id"],
                    TaskProgressCreate(agent_id=agents[idx].id, event_kind="started", summary=f"Start {idx}"),
                    admin["id"],
                )
                p_ms = (time.perf_counter() - s1) * 1000.0
                s2 = time.perf_counter()
                local_orch.report_task_progress(
                    tasks[idx]["id"],
                    TaskProgressCreate(agent_id=agents[idx].id, event_kind="heartbeat", summary=f"HB {idx}"),
                    admin["id"],
                )
                h_ms = (time.perf_counter() - s2) * 1000.0
                return p_ms, h_ms, err
            except Exception:
                return 0.0, 0.0, 1
            finally:
                local_repo.close()

        progress_latencies: list[float] = []
        heartbeat_latencies: list[float] = []
        prog_errors = 0
        t_prog0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=min(worker_count, 32)) as pool:
            for p_ms, h_ms, err in pool.map(_progress_worker, range(worker_count)):
                if err:
                    prog_errors += err
                else:
                    progress_latencies.append(p_ms)
                    heartbeat_latencies.append(h_ms)
        prog_elapsed = time.perf_counter() - t_prog0

        # 5. Stalled task detection + recovery recommendation
        det_latencies: list[float] = []
        t_det0 = time.perf_counter()
        for _ in range(5):
            s = time.perf_counter()
            orch.get_recovery_recommendations(proj.id, admin["id"], heartbeat_timeout_seconds=60, grace_period_seconds=30)
            det_latencies.append((time.perf_counter() - s) * 1000.0)
        det_elapsed = time.perf_counter() - t_det0

        # 6. Multi-agent task completion (review submit + approval)
        comp_latencies: list[float] = []
        t_comp0 = time.perf_counter()
        for i, task in enumerate(tasks):
            s = time.perf_counter()
            orch.submit_task_for_review(
                task["id"],
                TaskReviewSubmitRequest(agent_id=agents[i].id, summary="Bench complete", run_git_verification=False),
                admin["id"],
            )
            orch.decide_task_review(task["id"], TaskReviewDecisionRequest(approved=True), admin["id"])
            comp_latencies.append((time.perf_counter() - s) * 1000.0)
        comp_elapsed = time.perf_counter() - t_comp0

        # 7. Dashboard orchestration API queries
        headers = {"Authorization": f"Bearer {admin_token}"}
        dash_latencies: list[float] = []
        t_dash0 = time.perf_counter()
        with TestClient(app) as client:
            for path in (
                f"/orchestration/plans?project_id={proj.id}",
                f"/orchestration/capabilities?project_id={proj.id}",
                f"/orchestration/recovery?project_id={proj.id}",
                f"/orchestration/risks?project_id={proj.id}",
                f"/orchestration/approvals?project_id={proj.id}",
            ):
                s = time.perf_counter()
                client.get(path, headers=headers)
                dash_latencies.append((time.perf_counter() - s) * 1000.0)
        dash_elapsed = time.perf_counter() - t_dash0

        # 8. Phase 10 comparison baseline: direct exclusive claim acquisition vs contention
        claim_latencies: list[float] = []
        t_cl0 = time.perf_counter()
        for i, agent in enumerate(agents):
            s = time.perf_counter()
            core.claim(
                ClaimCreate(
                    project_id=proj.id,
                    agent_id=agent.id,
                    paths=[f"bench/file_{i}.py"],
                    mode=ClaimMode.EXCLUSIVE,
                    intent="Phase 10 baseline claim",
                ),
                admin["id"],
            )
            claim_latencies.append((time.perf_counter() - s) * 1000.0)
        claim_elapsed = time.perf_counter() - t_cl0

        app.state.repository.close()

        return {
            "agents": worker_count,
            "task_decomposition": _stats(decomp_latencies, decomp_elapsed),
            "approval_processing": _stats(approval_latencies, approval_elapsed),
            "assignment_recommendation": _stats(rec_latencies, rec_elapsed),
            "scheduler_ready_tasks": _stats(sched_latencies, sched_elapsed),
            "dependency_graph_scheduling": _stats(preview_latencies, preview_elapsed),
            "concurrent_progress_updates": _stats(progress_latencies, prog_elapsed, errors=prog_errors),
            "heartbeat_processing": _stats(heartbeat_latencies, prog_elapsed, errors=prog_errors),
            "stalled_task_detection_and_recovery": _stats(det_latencies, det_elapsed),
            "multi_agent_task_completion": _stats(comp_latencies, comp_elapsed),
            "dashboard_orchestration_queries": _stats(dash_latencies, dash_elapsed),
            "phase10_claim_baseline": _stats(claim_latencies, claim_elapsed),
        }


def run_benchmark(worker_counts: tuple[int, ...] = (2, 4, 8, 16, 32), output_path: Path | None = None) -> dict[str, Any]:
    tracemalloc.start()
    tiers = [_benchmark_tier(w) for w in worker_counts]
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    report = {
        "benchmark": "phase11_autonomous_orchestration",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
            "database_backend": "sqlite_wal",
        },
        "peak_memory_kb": round(peak_bytes / 1024.0, 2),
        "tiers": tiers,
    }
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Run AgentVCS Phase 11 reproducible benchmarks")
    parser.add_argument("--workers", default="2,4,8,16,32", help="Comma-separated agent counts")
    parser.add_argument("--output", type=Path, default=None, help="Optional output JSON path")
    args = parser.parse_args()
    counts = tuple(int(part.strip()) for part in args.workers.split(",") if part.strip())
    result = run_benchmark(counts, args.output)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
