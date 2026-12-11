# Phase 11 Performance & Reproducible Benchmarks

Benchmarks executed via `python -m demo.phase11_benchmark --workers 2,4,8,16,32` on isolated SQLite WAL ledgers.

## Environment

- **Python:** 3.12.10 (`Windows-11-10.0.26300-SP0`, 12 logical CPUs)
- **Storage Backend:** SQLite WAL (`PRAGMA foreign_keys = ON`, `synchronous = NORMAL`)
- **Peak Traced Memory:** `6197.16 KB` (`tracemalloc` across the full 2 -> 32 worker sweep)
- **Measured Error Rate:** `0.0` across all operations and concurrency tiers.

## Measured Results Summary

| Agents | Decomposition (avg ms) | Approval (avg ms) | Recommend (avg ms) | Ready Queue (avg ms) | Preview / Schedule (avg ms) | Concurrent Progress (avg ms / p95 ms) | Heartbeat (avg ms) | Stalled Detect (avg ms) | Completion (avg ms) | Dashboard Queries (avg ms) | Phase 10 Claim Baseline (avg ms) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2 | 0.49 | 6.83 | 23.10 | 5.17 | 35.44 | 24.59 / 30.04 | 27.51 | 5.69 | 41.51 | 98.10 | 10.48 |
| 4 | 0.53 | 8.72 | 35.46 | 5.22 | 64.81 | 36.40 / 46.87 | 43.42 | 4.75 | 33.79 | 108.63 | 11.09 |
| 8 | 0.51 | 8.42 | 52.50 | 5.49 | 124.26 | 111.52 / 227.32 | 18.08 | 4.40 | 33.90 | 90.00 | 10.29 |
| 16 | 0.49 | 10.06 | 95.67 | 5.78 | 271.84 | 380.66 / 1019.36 | 21.39 | 5.26 | 39.02 | 108.08 | 10.84 |
| 32 | 0.33 | 8.68 | 163.65 | 8.29 | 615.80 | 533.83 / 1140.89 | 67.54 | 4.92 | 37.77 | 119.91 | 11.77 |

## Measurement-Driven Optimization Applied

Initial benchmarking showed `preview_execution_plan()` scaling quadratically because each task recommendation re-queried `list_agent_capabilities()` for all project agents (`1698.64 ms` avg at 16 agents; `5410.53 ms` avg at 32 agents).

Preloading capability profiles once per `preview_execution_plan()` call and passing them via `_profiles` into `recommend_task_assignment()` reduced measured execution preview latency to:

- **16 agents:** `1698.64 ms` -> `271.84 ms` (**6.25x faster**)
- **32 agents:** `5410.53 ms` -> `615.80 ms` (**8.79x faster**)

## Observations & Scaling Limits

- Single-node SQLite WAL write serialization causes concurrent multi-thread progress write tail latency to rise at 16–32 simultaneous writers (`p95 = 1140.89 ms` at 32 workers, `0.0` errors) compared with uncontended direct claim baseline (~`10.3–11.8 ms`).
- For multi-host or heavy write-concurrent workloads above ~32 concurrent workers, use the PostgreSQL repository backend.
