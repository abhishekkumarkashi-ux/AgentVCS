"""Measure local authenticated event-read latency through the FastAPI test client."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import statistics
import tempfile
import time


from fastapi.testclient import TestClient

from server.models.schemas import ProjectCreate


def _percentile_95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[max(0, (95 * len(ordered) + 99) // 100 - 1)]


def run_benchmark(iterations: int, warmup: int) -> dict:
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

    return {
        "workload": "authenticated GET /events over local SQLite via FastAPI TestClient",
        "measurement_scope": "in-process; excludes network and external deployment overhead",
        "iterations": iterations,
        "warmup_iterations": warmup,
        "operation_count": len(latencies_ms),
        "duration_seconds": round(duration_seconds, 6),
        "latency_ms": {
            "average": round(statistics.mean(latencies_ms), 4),
            "median": round(statistics.median(latencies_ms), 4),
            "p95": round(_percentile_95(latencies_ms), 4),
        },
        "throughput_operations_per_second": round(
            iterations / duration_seconds, 2
        ),
        "errors": {
            "count": sum(status_errors.values()),
            "http_status_counts": dict(sorted(status_errors.items())),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=500)
    parser.add_argument("--warmup", type=int, default=25)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.iterations < 1:
        parser.error("--iterations must be at least 1")
    if args.warmup < 0:
        parser.error("--warmup cannot be negative")

    result = run_benchmark(args.iterations, args.warmup)
    output = json.dumps(result, indent=2, sort_keys=True)
    if args.output:
        args.output.write_text(output + "\n", encoding="utf-8")
    print(output)
    return 1 if result["errors"]["count"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
