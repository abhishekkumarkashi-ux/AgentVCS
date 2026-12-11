"""Reproducible Phase 10 cross-language intelligence and scalability benchmark suite.

Measures SQLite WAL (and optional PostgreSQL) coordination scaling across 2, 4, 8, 16, 32,
and 64 concurrent workers, plus per-operation latency, throughput, memory usage, graph size,
resolved vs unresolved dependencies, OpenAPI mapping, blast radius, merge forecast, replay,
and concurrent project isolation.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import tracemalloc
from typing import Any

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
TASK_MANAGER_SRC = REPO_ROOT / "demo" / "phase9_task_manager"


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


def _seed_git_repo(checkout: Path) -> None:
    def _ignore(_src: str, names: list[str]) -> set[str]:
        return {
            n
            for n in names
            if n in {"node_modules", "dist", "__pycache__", ".pytest_cache"} or n.endswith(".db")
        }

    shutil.copytree(TASK_MANAGER_SRC, checkout, ignore=_ignore)
    for cmd in (
        ["git", "init", "-b", "main"],
        ["git", "config", "user.email", "bench@example.invalid"],
        ["git", "config", "user.name", "Phase10 Benchmark"],
        ["git", "add", "."],
        ["git", "commit", "-m", "baseline"],
        ["git", "checkout", "-b", "feature/bench-forecast"],
    ):
        subprocess.run(cmd, cwd=checkout, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    schemas_py = checkout / "backend" / "schemas.py"
    schemas_py.write_text(schemas_py.read_text(encoding="utf-8") + "\n# bench feature edit\n", encoding="utf-8")
    for cmd in (
        ["git", "add", "backend/schemas.py"],
        ["git", "commit", "-m", "feature edit"],
        ["git", "checkout", "main"],
    ):
        subprocess.run(cmd, cwd=checkout, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def _run_contention_sweep(
    app,
    project_id: str,
    admin_id: str,
    worker_counts: tuple[int, ...],
) -> list[dict[str, Any]]:
    from server.models.schemas import AgentCreate

    service = app.state.service
    results: list[dict[str, Any]] = []
    with TestClient(app) as client:
        for workers in worker_counts:
            participants: list[tuple[str, dict[str, str]]] = []
            dialect = getattr(app.state.repository, "dialect", "sqlite")
            for idx in range(workers):
                human, tok = service.create_human(f"P10-{dialect}-{workers}-{idx}")
                service.add_project_member(project_id, human["id"], admin_id)
                ag = service.register_agent(
                    AgentCreate(project_id=project_id, tool="codex", label=f"cw-{workers}-{idx}"),
                    human["id"],
                )
                participants.append((ag.id, {"Authorization": f"Bearer {tok}"}))

            target_path = f"backend/contested_{workers}.py"

            def _attempt(item: tuple[str, dict[str, str]]) -> tuple[float, str, int]:
                agent_id, headers = item
                t0 = time.perf_counter()
                resp = client.post(
                    "/claims",
                    headers=headers,
                    json={
                        "project_id": project_id,
                        "agent_id": agent_id,
                        "paths": [target_path],
                        "mode": "exclusive",
                        "intent": f"contention-{workers}",
                    },
                )
                dt = (time.perf_counter() - t0) * 1000.0
                if resp.status_code == 200:
                    return dt, resp.json()["status"], resp.status_code
                if resp.status_code == 409:
                    return dt, "contested", resp.status_code
                return dt, "error", resp.status_code

            started = time.perf_counter()
            with ThreadPoolExecutor(max_workers=workers) as pool:
                outcomes = list(pool.map(_attempt, participants))
            elapsed_s = time.perf_counter() - started

            latencies = [item[0] for item in outcomes]
            statuses = [item[1] for item in outcomes]
            granted = sum(1 for st in statuses if st == "granted")
            contested = sum(1 for st in statuses if st == "contested")
            errors = sum(1 for st in statuses if st == "error")

            results.append(
                {
                    "workers": workers,
                    "granted": granted,
                    "contested": contested,
                    "errors": errors,
                    **_stats(latencies, elapsed_s, errors=errors),
                }
            )
    return results


def run_phase10_benchmark(
    worker_counts: tuple[int, ...] = (2, 4, 8, 16, 32, 64),
    *,
    postgres_url: str | None = None,
    op_iterations: int = 20,
) -> dict[str, Any]:
    from server.analysis.graph import blast_radius, build_dependency_graph
    from server.analysis.js_ts_ast import analyze_js_ts_source
    from server.analysis.openapi import collect_backend_contracts, compare_endpoint_contracts
    from server.analysis.python_ast import analyze_source
    from server.analysis.scanner import scan_project_sources
    from server.main import create_app
    from server.models.schemas import AgentCreate, ProjectCreate

    with tempfile.TemporaryDirectory(prefix="agentvcs_p10_bench_") as tmp:
        root = Path(tmp)
        repos_root = root / "repos"
        repos_root.mkdir(parents=True, exist_ok=True)
        prev_repos = os.environ.get("AGENTVCS_REPOSITORIES_ROOT")
        os.environ["AGENTVCS_REPOSITORIES_ROOT"] = str(repos_root)
        try:
            app = create_app(str(root / "bench_sqlite.db"))
            service = app.state.service
            admin, admin_tok = service.create_human("BenchAdmin", is_admin=True)
            project = service.create_project(ProjectCreate(name="phase10-bench"), admin["id"])
            checkout = repos_root / project.id
            _seed_git_repo(checkout)

            # Prepare concurrent project isolation projects
            proj_a = project
            proj_b = service.create_project(ProjectCreate(name="phase10-isolated-b"), admin["id"])
            human_a, tok_a = service.create_human("UserA")
            human_b, tok_b = service.create_human("UserB")
            service.add_project_member(proj_a.id, human_a["id"], admin["id"])
            service.add_project_member(proj_b.id, human_b["id"], admin["id"])

            admin_headers = {"Authorization": f"Bearer {admin_tok}"}
            headers_a = {"Authorization": f"Bearer {tok_a}"}
            headers_b = {"Authorization": f"Bearer {tok_b}"}

            # 1. Database contention sweep on SQLite WAL
            sqlite_contention = _run_contention_sweep(app, project.id, admin["id"], worker_counts)

            # 2. Microbenchmarks with memory measurement (Python, JS, TS/TSX, Graph, OpenAPI)
            scanned = scan_project_sources(checkout)
            py_sources = [(p, s.source or "") for p, s in scanned.items() if s.language == "python"]
            js_sources = [(p, s.source or "", s.language) for p, s in scanned.items() if s.language in {"javascript", "jsx"}]
            ts_sources = [(p, s.source or "", s.language) for p, s in scanned.items() if s.language in {"typescript", "tsx"}]

            parsed_files: dict[str, dict[str, Any]] = {}
            for path, src_item in scanned.items():
                parsed_files[path] = app.state.analysis_service._analyze_scanned(src_item)

            def _measure_fn(fn, iters: int) -> tuple[dict[str, Any], float, Any]:
                tracemalloc.start()
                lats: list[float] = []
                last_res = None
                t_start = time.perf_counter()
                for _ in range(iters):
                    t0 = time.perf_counter()
                    last_res = fn()
                    lats.append((time.perf_counter() - t0) * 1000.0)
                total_s = time.perf_counter() - t_start
                _, peak = tracemalloc.get_traced_memory()
                tracemalloc.stop()
                return _stats(lats, total_s), round(peak / (1024 * 1024), 4), last_res

            py_stat, py_mem, _ = _measure_fn(
                lambda: [analyze_source(p, src) for p, src in py_sources],
                op_iterations,
            )
            js_stat, js_mem, _ = _measure_fn(
                lambda: [analyze_js_ts_source(p, src, language=lang) for p, src, lang in js_sources],
                op_iterations,
            )
            ts_stat, ts_mem, _ = _measure_fn(
                lambda: [analyze_js_ts_source(p, src, language=lang) for p, src, lang in ts_sources],
                op_iterations,
            )
            graph_stat, graph_mem, graph_sample = _measure_fn(
                lambda: build_dependency_graph(parsed_files),
                max(5, op_iterations // 2),
            )
            openapi_stat, openapi_mem, endpoints_sample = _measure_fn(
                lambda: (
                    collect_backend_contracts(parsed_files),
                    compare_endpoint_contracts([], collect_backend_contracts(parsed_files), has_previous=True),
                ),
                op_iterations,
            )

            resolved_deps = sum(1 for e in graph_sample["edges"] if e.get("resolution") == "resolved")
            unresolved_deps = len(graph_sample.get("unresolved", []))

            # 3. End-to-end API operation latencies over TestClient
            with TestClient(app) as client:
                op_agent = service.register_agent(
                    AgentCreate(project_id=project.id, tool="codex", label="op-runner"),
                    human_a["id"],
                )
                second_agent = service.register_agent(
                    AgentCreate(project_id=project.id, tool="codex", label="op-contester"),
                    admin["id"],
                )

                # Seed baseline analysis snapshot cleanly
                init_analysis = client.post(
                    "/analysis",
                    headers=admin_headers,
                    json={"project_id": project.id},
                )
                assert init_analysis.status_code == 200

                # Claim acquisition & heartbeat & release loop
                acq_lats, rej_lats, hb_lats, notice_lats, ledger_lats = [], [], [], [], []
                lock_resp = client.post(
                    "/claims",
                    headers=admin_headers,
                    json={
                        "project_id": project.id,
                        "agent_id": second_agent.id,
                        "paths": ["backend/locked_bench.py"],
                        "mode": "exclusive",
                        "intent": "hold lock for 409/contested check",
                    },
                )
                locked_claim_id = lock_resp.json()["claim_id"]

                for i in range(op_iterations):
                    p = f"frontend/src/bench_{i}.js"
                    t0 = time.perf_counter()
                    r_claim = client.post(
                        "/claims",
                        headers=headers_a,
                        json={
                            "project_id": project.id,
                            "agent_id": op_agent.id,
                            "paths": [p],
                            "mode": "exclusive",
                            "intent": f"op {i}",
                        },
                    )
                    acq_lats.append((time.perf_counter() - t0) * 1000.0)
                    cid = r_claim.json()["claim_id"]

                    t0 = time.perf_counter()
                    client.post(
                        f"/claims/{cid}/heartbeat",
                        headers=headers_a,
                        json={"agent_id": op_agent.id, "lease_seconds": 600},
                    )
                    hb_lats.append((time.perf_counter() - t0) * 1000.0)

                    t0 = time.perf_counter()
                    client.post(
                        "/claims",
                        headers=headers_a,
                        json={
                            "project_id": project.id,
                            "agent_id": op_agent.id,
                            "paths": ["backend/locked_bench.py"],
                            "mode": "exclusive",
                            "intent": "contested test",
                        },
                    )
                    rej_lats.append((time.perf_counter() - t0) * 1000.0)

                    t0 = time.perf_counter()
                    client.get("/ledger", headers=headers_a, params={"project_id": project.id, "agent_id": op_agent.id})
                    ledger_lats.append((time.perf_counter() - t0) * 1000.0)

                    if i < 10:
                        t0 = time.perf_counter()
                        client.post(
                            "/contracts",
                            headers=headers_a,
                            json={
                                "project_id": project.id,
                                "agent_id": op_agent.id,
                                "target": p,
                                "kind": "signature",
                                "before": "v1",
                                "after": "v2",
                                "expected_impact": "bench notice",
                                "claim_id": cid,
                            },
                        )
                        client.get("/inbox", headers=admin_headers, params={"project_id": project.id, "agent_id": second_agent.id})
                        notice_lats.append((time.perf_counter() - t0) * 1000.0)

                    client.post(
                        f"/claims/{cid}/release",
                        headers=headers_a,
                        json={"agent_id": op_agent.id, "summary": "done"},
                    )

                client.post(
                    f"/claims/{locked_claim_id}/release",
                    headers=admin_headers,
                    json={"agent_id": second_agent.id, "summary": "done"},
                )

                # Blast radius & Merge forecast & Replay
                br_lats, mf_lats, rp_lats = [], [], []
                for _ in range(10):
                    t0 = time.perf_counter()
                    r_br = client.post(
                        "/analysis/blast-radius",
                        headers=admin_headers,
                        json={"project_id": project.id, "changed_paths": ["backend/schemas.py"], "depth": 5},
                    )
                    assert r_br.status_code == 200
                    br_lats.append((time.perf_counter() - t0) * 1000.0)

                    t0 = time.perf_counter()
                    r_rp = client.post(
                        "/intelligence/replay",
                        headers=admin_headers,
                        json={"project_id": project.id, "limit": 500},
                    )
                    assert r_rp.status_code == 200
                    rp_lats.append((time.perf_counter() - t0) * 1000.0)

                for _ in range(5):
                    t0 = time.perf_counter()
                    r_mf = client.post(
                        "/intelligence/merge-forecasts",
                        headers=admin_headers,
                        json={
                            "project_id": project.id,
                            "source_branch": "feature/bench-forecast",
                            "target_branch": "main",
                        },
                    )
                    assert r_mf.status_code in (200, 201)
                    mf_lats.append((time.perf_counter() - t0) * 1000.0)

                # Concurrent project isolation under 16 workers alternating cross-project checks
                iso_lats: list[float] = []
                iso_errors = 0

                def _iso_check(idx: int) -> tuple[float, bool]:
                    own_proj = proj_a.id if idx % 2 == 0 else proj_b.id
                    other_proj = proj_b.id if idx % 2 == 0 else proj_a.id
                    hdr = headers_a if idx % 2 == 0 else headers_b
                    t0 = time.perf_counter()
                    ok_own = client.get("/claims", headers=hdr, params={"project_id": own_proj}).status_code == 200
                    ok_denied = client.get("/claims", headers=hdr, params={"project_id": other_proj}).status_code == 403
                    dt = (time.perf_counter() - t0) * 1000.0
                    return dt, (ok_own and ok_denied)

                iso_t0 = time.perf_counter()
                with ThreadPoolExecutor(max_workers=16) as pool:
                    iso_out = list(pool.map(_iso_check, range(32)))
                iso_elapsed = time.perf_counter() - iso_t0
                iso_lats = [x[0] for x in iso_out]
                iso_errors = sum(1 for _, ok in iso_out if not ok)

            # Optional live PostgreSQL contention sweep
            postgres_contention: list[dict[str, Any]] | None = None
            pg_url = postgres_url or os.environ.get("AGENTVCS_TEST_POSTGRES_URL")
            if pg_url:
                pg_app = create_app(pg_url)
                try:
                    with pg_app.state.repository.transaction(immediate=True) as conn:
                        conn.execute("TRUNCATE TABLE projects, humans, auth_audit_events RESTART IDENTITY CASCADE")
                    pg_srv = pg_app.state.service
                    pg_admin, _ = pg_srv.create_human("PgBenchAdmin", is_admin=True)
                    pg_proj = pg_srv.create_project(ProjectCreate(name="phase10-pg-bench"), pg_admin["id"])
                    postgres_contention = _run_contention_sweep(pg_app, pg_proj.id, pg_admin["id"], worker_counts)
                finally:
                    pg_app.state.repository.close()

            return {
                "environment": {
                    "platform": platform.platform(),
                    "python": sys.version.split()[0],
                    "cpu_count": os.cpu_count(),
                    "database_backends": ["sqlite_wal", *(["postgresql"] if postgres_contention is not None else [])],
                },
                "graph_metrics": {
                    "files_scanned": len(parsed_files),
                    "node_count": len(graph_sample["nodes"]),
                    "edge_count": len(graph_sample["edges"]),
                    "resolved_dependencies": resolved_deps,
                    "unresolved_dependencies": unresolved_deps,
                    "endpoint_count": len(endpoints_sample[0]),
                },
                "sqlite_contention": sqlite_contention,
                "postgres_contention": postgres_contention,
                "operations": {
                    "claim_acquisition": _stats(acq_lats, sum(acq_lats) / 1000.0),
                    "claim_rejection": _stats(rej_lats, sum(rej_lats) / 1000.0),
                    "heartbeat": _stats(hb_lats, sum(hb_lats) / 1000.0),
                    "notice_delivery": _stats(notice_lats, sum(notice_lats) / 1000.0),
                    "ledger_retrieval": _stats(ledger_lats, sum(ledger_lats) / 1000.0),
                    "python_analysis": {**py_stat, "peak_memory_mib": py_mem},
                    "javascript_analysis": {**js_stat, "peak_memory_mib": js_mem},
                    "typescript_tsx_analysis": {**ts_stat, "peak_memory_mib": ts_mem},
                    "cross_language_graph": {**graph_stat, "peak_memory_mib": graph_mem},
                    "openapi_contract_mapping": {**openapi_stat, "peak_memory_mib": openapi_mem},
                    "blast_radius": _stats(br_lats, sum(br_lats) / 1000.0),
                    "merge_forecasting": _stats(mf_lats, sum(mf_lats) / 1000.0),
                    "event_replay": _stats(rp_lats, sum(rp_lats) / 1000.0),
                    "concurrent_project_isolation": {
                        **_stats(iso_lats, iso_elapsed, errors=iso_errors),
                        "isolation_breaches": iso_errors,
                    },
                },
            }
        finally:
            if prev_repos is None:
                os.environ.pop("AGENTVCS_REPOSITORIES_ROOT", None)
            else:
                os.environ["AGENTVCS_REPOSITORIES_ROOT"] = prev_repos


def main() -> None:
    parser = argparse.ArgumentParser(description="Run AgentVCS Phase 10 performance and scalability benchmarks.")
    parser.add_argument("--workers", default="2,4,8,16,32,64", help="Comma-separated worker counts.")
    parser.add_argument("--iterations", type=int, default=20, help="Iterations for operation microbenchmarks.")
    parser.add_argument("--postgres-url", default=None, help="Optional PostgreSQL DSN to benchmark contention.")
    parser.add_argument("--output", default=None, help="Optional file path to write JSON report.")
    args = parser.parse_args()

    workers = tuple(int(part.strip()) for part in args.workers.split(",") if part.strip())
    report = run_phase10_benchmark(
        worker_counts=workers,
        postgres_url=args.postgres_url,
        op_iterations=args.iterations,
    )
    rendered = json.dumps(report, indent=2)
    if args.output:
        Path(args.output).write_text(rendered + "\n", encoding="utf-8")
    print(rendered)


if __name__ == "__main__":
    main()
