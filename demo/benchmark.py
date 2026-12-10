"""Measure local AgentVCS latency and concurrency across SQLite, REST, analysis, and replay."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import tempfile
import time

from fastapi.testclient import TestClient

from server.models.schemas import AgentCreate, ClaimCreate, ClaimResultStatus, ProjectCreate


def _percentile_95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[max(0, (95 * len(ordered) + 99) // 100 - 1)]


def _summarize_latencies(latencies_ms: list[float], duration_seconds: float, errors: Counter[str]) -> dict:
    return {
        "operation_count": len(latencies_ms),
        "duration_seconds": round(duration_seconds, 6),
        "latency_ms": {
            "average": round(statistics.mean(latencies_ms), 4),
            "median": round(statistics.median(latencies_ms), 4),
            "p95": round(_percentile_95(latencies_ms), 4),
            "max": round(max(latencies_ms), 4),
        },
        "throughput_operations_per_second": round(len(latencies_ms) / duration_seconds, 2),
        "errors": {
            "count": sum(errors.values()),
            "http_status_counts": dict(sorted(errors.items())),
        },
    }


def _measure_concurrent_claims(service, project_id: str, admin_id: str, workers: int = 16) -> dict:
    participants = []
    for index in range(workers):
        human, _ = service.create_human(f"BenchWorker-{index}")
        service.add_project_member(project_id, human["id"], admin_id)
        agent = service.register_agent(
            AgentCreate(project_id=project_id, tool="custom", label=f"bench-{index}"),
            human["id"],
        )
        participants.append((index, agent.id, human["id"]))

    def attempt(entry):
        index, agent_id, human_id = entry
        op_start = time.perf_counter()
        result = service.claim(
            ClaimCreate(
                project_id=project_id,
                agent_id=agent_id,
                paths=["src/contested.py"],
                intent=f"concurrent bench {index}",
            ),
            human_id,
        )
        return result.status, (time.perf_counter() - op_start) * 1000

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        outcomes = list(pool.map(attempt, participants))
    duration = time.perf_counter() - started
    granted = sum(1 for status, _ in outcomes if status == ClaimResultStatus.GRANTED)
    contested = sum(1 for status, _ in outcomes if status == ClaimResultStatus.CONTESTED)
    latencies = [ms for _, ms in outcomes]
    return {
        "workers": workers,
        "granted": granted,
        "contested": contested,
        "duration_seconds": round(duration, 6),
        "latency_ms": {
            "average": round(statistics.mean(latencies), 4),
            "p95": round(_percentile_95(latencies), 4),
            "max": round(max(latencies), 4),
        },
    }


def _measure_large_replay(client: TestClient, headers: dict, service, project_id: str, admin_id: str, event_count: int = 1000) -> dict:
    agent = service.register_agent(
        AgentCreate(project_id=project_id, tool="custom", label="replay-bench"),
        admin_id,
    )
    with service.repository.transaction(immediate=True) as conn:
        for index in range(event_count):
            service._append_event(
                conn,
                project_id,
                "decision.logged",
                agent.id,
                None,
                {
                    "decision_id": f"d_bench_{index}",
                    "title": f"Decision {index}",
                    "description": "Benchmark decision",
                    "reasoning": "Measure replay performance",
                    "related_files": ["src/api.py"],
                },
                "2026-12-10T00:00:00Z",
            )
    started = time.perf_counter()
    response = client.post(
        "/intelligence/replay",
        json={"project_id": project_id, "limit": 500},
        headers=headers,
    )
    elapsed_ms = (time.perf_counter() - started) * 1000
    return {
        "events_seeded": event_count,
        "http_status": response.status_code,
        "latency_ms": round(elapsed_ms, 4),
        "incomplete": response.json().get("state", {}).get("incomplete") if response.status_code == 200 else None,
    }


def _measure_analysis_and_forecast(client: TestClient, headers: dict, project_id: str, directory: str) -> dict:
    sample_src = Path(__file__).resolve().parents[1] / "demo" / "sample_project" / "src"
    repos_root = Path(directory) / "repos"
    checkout = repos_root / project_id
    shutil.copytree(sample_src, checkout / "src")
    for cmd in (
        ["git", "init", "-b", "main"],
        ["git", "config", "user.email", "bench@example.test"],
        ["git", "config", "user.name", "Benchmark"],
        ["git", "add", "."],
        ["git", "commit", "-m", "baseline"],
        ["git", "checkout", "-b", "feature/bench"],
    ):
        subprocess.run(cmd, cwd=checkout, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    auth_py = checkout / "src" / "auth.py"
    auth_py.write_text(auth_py.read_text(encoding="utf-8") + "\n# bench\n", encoding="utf-8")
    for cmd in (
        ["git", "add", "src/auth.py"],
        ["git", "commit", "-m", "feature edit"],
        ["git", "checkout", "main"],
    ):
        subprocess.run(cmd, cwd=checkout, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    prev_root = os.environ.get("AGENTVCS_REPOSITORIES_ROOT")
    os.environ["AGENTVCS_REPOSITORIES_ROOT"] = str(repos_root)
    try:
        t0 = time.perf_counter()
        analysis_resp = client.post("/analysis", json={"project_id": project_id}, headers=headers)
        analysis_ms = (time.perf_counter() - t0) * 1000

        t1 = time.perf_counter()
        blast_resp = client.post(
            "/analysis/blast-radius",
            json={"project_id": project_id, "changed_paths": ["src/auth.py"], "depth": 5},
            headers=headers,
        )
        blast_ms = (time.perf_counter() - t1) * 1000

        t2 = time.perf_counter()
        forecast_resp = client.post(
            "/intelligence/merge-forecasts",
            json={"project_id": project_id, "source_branch": "feature/bench", "target_branch": "main"},
            headers=headers,
        )
        forecast_ms = (time.perf_counter() - t2) * 1000

        t3 = time.perf_counter()
        dash_resp = client.get(f"/dashboard/overview?project_id={project_id}", headers=headers)
        dash_ms = (time.perf_counter() - t3) * 1000
    finally:
        if prev_root is None:
            os.environ.pop("AGENTVCS_REPOSITORIES_ROOT", None)
        else:
            os.environ["AGENTVCS_REPOSITORIES_ROOT"] = prev_root

    return {
        "analysis": {"http_status": analysis_resp.status_code, "latency_ms": round(analysis_ms, 4)},
        "blast_radius": {"http_status": blast_resp.status_code, "latency_ms": round(blast_ms, 4)},
        "merge_forecast": {"http_status": forecast_resp.status_code, "latency_ms": round(forecast_ms, 4)},
        "dashboard_overview": {"http_status": dash_resp.status_code, "latency_ms": round(dash_ms, 4)},
    }


def run_benchmark(iterations: int, warmup: int, *, suite: str = "baseline") -> dict:
    with tempfile.TemporaryDirectory(prefix="agentvcs-benchmark-") as directory:
        bootstrap_path = str(Path(directory) / "bootstrap.db")
        previous_database_path = os.environ.get("AGENTVCS_DATABASE_PATH")
        os.environ["AGENTVCS_DATABASE_PATH"] = bootstrap_path
        try:
            from server.main import create_app
        finally:
            if previous_database_path is None:
                os.environ.pop("AGENTVCS_DATABASE_PATH", None)
            else:
                os.environ["AGENTVCS_DATABASE_PATH"] = previous_database_path
        app = create_app(str(Path(directory) / "benchmark.db"))
        service = app.state.service
        human, token = service.create_human("Benchmark", is_admin=True)
        project = service.create_project(ProjectCreate(name="benchmark"), human["id"])
        headers = {"Authorization": f"Bearer {token}"}
        params = {"project_id": project.id, "since": 0, "limit": 1}
        latencies_ms: list[float] = []
        status_errors: Counter[str] = Counter()

        with TestClient(app) as client:
            for _ in range(warmup):
                response = client.get("/events", params=params, headers=headers)
                if response.status_code != 200:
                    raise RuntimeError(
                        f"Benchmark warmup failed with HTTP {response.status_code}"
                    )

            started = time.perf_counter()
            for _ in range(iterations):
                operation_started = time.perf_counter()
                response = client.get("/events", params=params, headers=headers)
                latencies_ms.append(
                    (time.perf_counter() - operation_started) * 1000
                )
                if response.status_code != 200:
                    status_errors[str(response.status_code)] += 1
            duration_seconds = time.perf_counter() - started

            summary = _summarize_latencies(latencies_ms, duration_seconds, status_errors)
            report = {
                "workload": "authenticated GET /events over local SQLite via FastAPI TestClient",
                "measurement_scope": "in-process; excludes network and external deployment overhead",
                "iterations": iterations,
                "warmup_iterations": warmup,
                **summary,
            }
            if suite == "extended":
                report["extended"] = {
                    "concurrent_claims": _measure_concurrent_claims(service, project.id, human["id"]),
                    "replay_1000_events": _measure_large_replay(client, headers, service, project.id, human["id"]),
                    "analysis_forecast_dashboard": _measure_analysis_and_forecast(client, headers, project.id, directory),
                }
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=500)
    parser.add_argument("--warmup", type=int, default=25)
    parser.add_argument("--suite", choices=["baseline", "extended"], default="baseline")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.iterations < 1:
        parser.error("--iterations must be at least 1")
    if args.warmup < 0:
        parser.error("--warmup cannot be negative")

    result = run_benchmark(args.iterations, args.warmup, suite=args.suite)
    output = json.dumps(result, indent=2, sort_keys=True)
    if args.output:
        args.output.write_text(output + "\n", encoding="utf-8")
    print(output)
    return 1 if result["errors"]["count"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
