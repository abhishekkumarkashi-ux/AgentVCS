"""Reproducible Phase 9 multi-agent coordination benchmark suite.

Measures isolated AgentVCS performance across 2, 4, 8, and 16 concurrent agents,
claim acquisition/rejection, heartbeats, notices, ledger reads, AST analysis,
merge forecasting, event ledger growth, and coordination overhead.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import tempfile
import time
from typing import Any

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
TASK_MANAGER_SRC = REPO_ROOT / "demo" / "phase9_task_manager"


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[max(0, (95 * len(ordered) + 99) // 100 - 1)]


def _latency_stats(latencies_ms: list[float], elapsed_s: float, *, errors: int = 0) -> dict[str, Any]:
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
        return {n for n in names if n in {"node_modules", "dist", "__pycache__", ".pytest_cache"}}

    shutil.copytree(TASK_MANAGER_SRC, checkout, ignore=_ignore)
    for cmd in (
        ["git", "init", "-b", "main"],
        ["git", "config", "user.email", "bench@example.invalid"],
        ["git", "config", "user.name", "Phase9 Benchmark"],
        ["git", "add", "."],
        ["git", "commit", "-m", "baseline"],
        ["git", "checkout", "-b", "feature/bench-forecast"],
    ):
        subprocess.run(cmd, cwd=checkout, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    schemas_py = checkout / "backend" / "schemas.py"
    schemas_py.write_text(schemas_py.read_text(encoding="utf-8") + "\n# bench edit\n", encoding="utf-8")
    for cmd in (
        ["git", "add", "backend/schemas.py"],
        ["git", "commit", "-m", "feature edit"],
        ["git", "checkout", "main"],
    ):
        subprocess.run(cmd, cwd=checkout, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def run_phase9_benchmark(worker_counts: tuple[int, ...] = (2, 4, 8, 16)) -> dict[str, Any]:
    from server.main import create_app
    from server.models.schemas import AgentCreate, ProjectCreate

    with tempfile.TemporaryDirectory(prefix="agentvcs_p9_bench_") as tmp:
        root = Path(tmp)
        repos_root = root / "repos"
        repos_root.mkdir(parents=True, exist_ok=True)
        prev_repos = os.environ.get("AGENTVCS_REPOSITORIES_ROOT")
        os.environ["AGENTVCS_REPOSITORIES_ROOT"] = str(repos_root)
        try:
            app = create_app(str(root / "bench.db"))
            service = app.state.service
            admin, admin_tok = service.create_human("BenchAdmin", is_admin=True)
            project = service.create_project(ProjectCreate(name="phase9-bench"), admin["id"])
            _seed_git_repo(repos_root / project.id)

            with TestClient(app) as client:
                admin_headers = {"Authorization": f"Bearer {admin_tok}"}

                # 1. Concurrency benchmarks across 2, 4, 8, 16 workers
                concurrency_results: list[dict[str, Any]] = []
                for workers in worker_counts:
                    participants: list[tuple[str, dict[str, str], int]] = []
                    for i in range(workers):
                        hu, tok = service.create_human(f"W-{workers}-{i}")
                        service.add_project_member(project.id, hu["id"], admin["id"])
                        ag = service.register_agent(
                            AgentCreate(project_id=project.id, tool="codex", label=f"w{workers}-{i}"),
                            hu["id"],
                        )
                        participants.append((ag.id, {"Authorization": f"Bearer {tok}"}, i))

                    # Contested same-file race
                    def _attempt_contested(item: tuple[str, dict[str, str], int]) -> tuple[int, float]:
                        ag_id, hdrs, _ = item
                        t0 = time.perf_counter()
                        r = client.post(
                            "/claims",
                            headers=hdrs,
                            json={
                                "project_id": project.id,
                                "agent_id": ag_id,
                                "paths": [f"bench/contested_{workers}.py"],
                                "intent": f"contested {workers}",
                            },
                        )
                        return r.status_code, (time.perf_counter() - t0) * 1000

                    t_race = time.perf_counter()
                    with ThreadPoolExecutor(max_workers=workers) as pool:
                        race_outcomes = list(pool.map(_attempt_contested, participants))
                    race_s = time.perf_counter() - t_race
                    race_lat = [ms for _, ms in race_outcomes]
                    race_errors = sum(1 for code, _ in race_outcomes if code not in (200, 409))
                    concurrency_results.append(
                        {
                            "workers": workers,
                            "granted": sum(1 for code, _ in race_outcomes if code == 200),
                            "contested": sum(1 for code, _ in race_outcomes if code == 409),
                            "coordination_failures": race_errors,
                            **_latency_stats(race_lat, race_s, errors=race_errors),
                        }
                    )

                # 2. Operation-by-operation micro-benchmarks using dedicated agent pair
                hb_h, hb_tok = service.create_human("BenchOpsA")
                fe_h, fe_tok = service.create_human("BenchOpsB")
                service.add_project_member(project.id, hb_h["id"], admin["id"])
                service.add_project_member(project.id, fe_h["id"], admin["id"])
                ag_a = service.register_agent(AgentCreate(project_id=project.id, tool="codex", label="ops-a"), hb_h["id"])
                ag_b = service.register_agent(AgentCreate(project_id=project.id, tool="codex", label="ops-b"), fe_h["id"])
                hdr_a = {"Authorization": f"Bearer {hb_tok}"}
                hdr_b = {"Authorization": f"Bearer {fe_tok}"}

                # Acquisition & release cycle (30 ops)
                acq_ms: list[float] = []
                rej_ms: list[float] = []
                hb_ms: list[float] = []
                acq_errs = 0
                rej_errs = 0
                hb_errs = 0

                # Hold one claim for rejection & heartbeat measurement
                held = client.post(
                    "/claims",
                    headers=hdr_a,
                    json={"project_id": project.id, "agent_id": ag_a.id, "paths": ["bench/held.py"], "intent": "hold"},
                ).json()["claim_id"]

                for idx in range(30):
                    t0 = time.perf_counter()
                    r_acq = client.post(
                        "/claims",
                        headers=hdr_a,
                        json={
                            "project_id": project.id,
                            "agent_id": ag_a.id,
                            "paths": [f"bench/uncontested_{idx}.py"],
                            "intent": "acq",
                        },
                    )
                    acq_ms.append((time.perf_counter() - t0) * 1000)
                    if r_acq.status_code != 200:
                        acq_errs += 1
                    else:
                        cid = r_acq.json()["claim_id"]
                        client.post(f"/claims/{cid}/release", headers=hdr_a, json={"agent_id": ag_a.id})

                    t1 = time.perf_counter()
                    r_rej = client.post(
                        "/claims",
                        headers=hdr_b,
                        json={"project_id": project.id, "agent_id": ag_b.id, "paths": ["bench/held.py"], "intent": "rej"},
                    )
                    rej_ms.append((time.perf_counter() - t1) * 1000)
                    if r_rej.status_code != 409:
                        rej_errs += 1

                    t2 = time.perf_counter()
                    r_hb = client.post(
                        f"/claims/{held}/heartbeat",
                        headers=hdr_a,
                        json={"agent_id": ag_a.id, "lease_seconds": 300},
                    )
                    hb_ms.append((time.perf_counter() - t2) * 1000)
                    if r_hb.status_code != 200:
                        hb_errs += 1

                # Notice delivery (declare_interface_change + inbox)
                c_b_held = client.post(
                    "/claims",
                    headers=hdr_b,
                    json={"project_id": project.id, "agent_id": ag_b.id, "paths": ["bench/consumer.py"], "intent": "listen"},
                ).json()["claim_id"]
                notice_ms: list[float] = []
                notice_errs = 0
                for idx in range(15):
                    t0 = time.perf_counter()
                    r_dec = client.post(
                        "/contracts",
                        headers=hdr_a,
                        json={
                            "project_id": project.id,
                            "agent_id": ag_a.id,
                            "claim_id": held,
                            "target": f"bench/api_{idx}.py",
                            "kind": "schema",
                            "before": "v1",
                            "after": f"v{idx + 2}",
                            "expected_impact": "consumer update",
                        },
                    )
                    r_in = client.get(
                        "/inbox",
                        params={"project_id": project.id, "agent_id": ag_b.id, "unread_only": True},
                        headers=hdr_b,
                    )
                    notice_ms.append((time.perf_counter() - t0) * 1000)
                    if r_dec.status_code != 201 or r_in.status_code != 200:
                        notice_errs += 1
                client.post(f"/claims/{held}/release", headers=hdr_a, json={"agent_id": ag_a.id})
                client.post(f"/claims/{c_b_held}/release", headers=hdr_b, json={"agent_id": ag_b.id})

                # Ledger retrieval (30 ops)
                ledger_ms: list[float] = []
                for _ in range(30):
                    t0 = time.perf_counter()
                    r_l = client.get(
                        "/ledger",
                        params={"project_id": project.id, "agent_id": ag_a.id},
                        headers=hdr_a,
                    )
                    ledger_ms.append((time.perf_counter() - t0) * 1000)
                    assert r_l.status_code == 200

                # Dependency analysis & Merge forecast (5 ops each)
                analysis_ms: list[float] = []
                forecast_ms: list[float] = []
                for _ in range(5):
                    t0 = time.perf_counter()
                    r_a = client.post("/analysis", json={"project_id": project.id}, headers=admin_headers)
                    analysis_ms.append((time.perf_counter() - t0) * 1000)
                    assert r_a.status_code == 200

                    t1 = time.perf_counter()
                    r_f = client.post(
                        "/intelligence/merge-forecasts",
                        json={"project_id": project.id, "source_branch": "feature/bench-forecast", "target_branch": "main"},
                        headers=admin_headers,
                    )
                    forecast_ms.append((time.perf_counter() - t1) * 1000)
                    assert r_f.status_code == 200

                # Event ledger growth & replay scaling (add up to 1000 events)
                replay_scaling: list[dict[str, Any]] = []
                base_events = len(client.get("/events", params={"project_id": project.id, "limit": 500}, headers=admin_headers).json())
                for target_total in (200, 600, 1000):
                    current = len(client.get("/events", params={"project_id": project.id, "limit": 1000}, headers=admin_headers).json())
                    needed = max(0, target_total - current)
                    if needed > 0:
                        with service.repository.transaction(immediate=True) as conn:
                            for idx in range(needed):
                                service._append_event(
                                    conn,
                                    project.id,
                                    "decision.logged",
                                    ag_a.id,
                                    None,
                                    {"decision_id": f"d_p9_{target_total}_{idx}", "title": "Scale event"},
                                    "2026-12-11T09:00:00Z",
                                )
                    t0 = time.perf_counter()
                    r_rep = client.post(
                        "/intelligence/replay",
                        json={"project_id": project.id, "limit": 500},
                        headers=admin_headers,
                    )
                    rep_ms = (time.perf_counter() - t0) * 1000
                    assert r_rep.status_code == 200
                    replay_scaling.append(
                        {
                            "target_events": target_total,
                            "reconstructed_claims": len(r_rep.json()["state"]["claims"]),
                            "replay_ms": round(rep_ms, 4),
                        }
                    )

                # Coordination overhead: claim + check + release vs raw /healthz
                health_ms: list[float] = []
                coord_ms: list[float] = []
                for idx in range(20):
                    t0 = time.perf_counter()
                    assert client.get("/healthz").status_code == 200
                    health_ms.append((time.perf_counter() - t0) * 1000)

                    t1 = time.perf_counter()
                    c = client.post(
                        "/claims",
                        headers=hdr_a,
                        json={"project_id": project.id, "agent_id": ag_a.id, "paths": [f"bench/ov_{idx}.py"], "intent": "ov"},
                    ).json()
                    client.post(
                        "/claims/check",
                        headers=hdr_a,
                        json={"project_id": project.id, "agent_id": ag_a.id, "paths": [f"bench/ov_{idx}.py"]},
                    )
                    client.post(f"/claims/{c['claim_id']}/release", headers=hdr_a, json={"agent_id": ag_a.id})
                    coord_ms.append((time.perf_counter() - t1) * 1000)

                return {
                    "measurement_scope": "In-process FastAPI TestClient over isolated WAL SQLite on local Windows host",
                    "concurrency_scaling": concurrency_results,
                    "operations": {
                        "claim_acquisition": _latency_stats(acq_ms, sum(acq_ms) / 1000.0, errors=acq_errs),
                        "claim_rejection": _latency_stats(rej_ms, sum(rej_ms) / 1000.0, errors=rej_errs),
                        "heartbeat": _latency_stats(hb_ms, sum(hb_ms) / 1000.0, errors=hb_errs),
                        "notice_delivery_roundtrip": _latency_stats(notice_ms, sum(notice_ms) / 1000.0, errors=notice_errs),
                        "ledger_retrieval": _latency_stats(ledger_ms, sum(ledger_ms) / 1000.0),
                        "dependency_analysis": _latency_stats(analysis_ms, sum(analysis_ms) / 1000.0),
                        "merge_forecast": _latency_stats(forecast_ms, sum(forecast_ms) / 1000.0),
                    },
                    "event_ledger_growth": {
                        "baseline_events_before_seed": base_events,
                        "replay_scaling": replay_scaling,
                    },
                    "coordination_overhead": {
                        "baseline_healthz_median_ms": round(statistics.median(health_ms), 4),
                        "full_claim_check_release_median_ms": round(statistics.median(coord_ms), 4),
                        "added_coordination_overhead_ms": round(
                            statistics.median(coord_ms) - statistics.median(health_ms), 4
                        ),
                    },
                }
        finally:
            if prev_repos is None:
                os.environ.pop("AGENTVCS_REPOSITORIES_ROOT", None)
            else:
                os.environ["AGENTVCS_REPOSITORIES_ROOT"] = prev_repos


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    report = run_phase9_benchmark()
    text = json.dumps(report, indent=2)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
