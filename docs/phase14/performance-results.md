# Phase 14 Performance & Scalability Measurements

All measurements below were recorded locally on `Windows-11-10.0.26300-SP0` (`Python 3.12.10`, `12` CPUs) using in-process FastAPI `TestClient` against SQLite WAL and live Docker `postgres:16-alpine`. No performance figures were extrapolated.

## 1. SQLite WAL vs PostgreSQL 16 Concurrent Claim Contention (`demo.phase10_benchmark`)

`workers=2..16`, `iterations=25`, `0.0` error rate across every tier (`1` granted, `workers - 1` contested per wave):

| Workers | SQLite WAL Avg (ms) | SQLite WAL P95 (ms) | SQLite Throughput (ops/s) | PostgreSQL 16 Avg (ms) | PostgreSQL 16 P95 (ms) | PostgreSQL 16 Throughput (ops/s) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2 | 234.63 | 239.07 | 8.23 | 134.74 | 146.52 | 13.48 |
| 4 | 85.46 | 104.59 | 36.78 | 186.44 | 254.55 | 15.61 |
| 8 | 107.59 | 123.23 | 54.29 | 186.83 | 298.21 | 25.90 |
| 16 | 170.51 | 235.81 | 64.51 | 387.78 | 613.64 | 24.63 |

## 2. Core & Analysis Operations (`demo.phase10_benchmark` & `demo.benchmark`)

- **Claim Acquisition (`25` ops):** `30.92 ms` avg, `28.52 ms` median, `43.95 ms` p95, `32.34 ops/s`.
- **Claim Rejection (`25` ops):** `30.32 ms` avg, `25.68 ms` median, `43.95 ms` p95, `32.98 ops/s`.
- **Heartbeat (`25` ops):** `30.58 ms` avg, `26.73 ms` median, `44.45 ms` p95, `32.70 ops/s`.
- **Ledger Retrieval (`25` ops):** `36.90 ms` avg, `34.12 ms` median, `57.89 ms` p95, `27.10 ops/s`.
- **Cross-Language Graph Build (`12` runs, `20` files / `180` nodes / `340` edges / `281` resolved / `46` unresolved):** `43.60 ms` avg (`0.53 MiB` peak).
- **OpenAPI Contract Mapping (`25` ops, `10` endpoints):** `2.69 ms` avg, `371.14 ops/s`.
- **Blast Radius (`10` ops):** `26.56 ms` avg (`29.57 ms` p95).
- **Merge Forecasting (`5` ops):** `347.66 ms` avg (`19.17 ms` median).
- **Concurrent Project Isolation (`32` ops across isolated projects):** `362.10 ms` avg, `26.62 ops/s`, `0` isolation breaches, `0.0` error rate.
- **Event History Growth & Replay (`demo.benchmark`, `1000` events):** `GET /events` (`100` ops, `10` warmup): `29.01 ms` avg, `28.18 ms` median, `40.86 ms` p95, `34.46 ops/s`, `0` errors; `POST /intelligence/replay` (`1000` seeded events): `364.61 ms`, `incomplete: false`.

## 3. Orchestration Plan, Assignment & Dashboard Scaling (`demo.phase11_benchmark` & Chromium)

Measured across `2`, `4`, `8`, and `16` concurrent agents (`peak_memory_kb: 6076.83`, `0.0` error rate at all tiers):

| Agents | Decomposition Avg (ms) | Assignment Rec Avg (ms) | Scheduler Ready Avg (ms) | Graph Schedule Avg (ms) | Stalled Recovery Avg (ms) | Dashboard Query Avg (ms) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2 | 0.75 | 28.53 | 6.99 | 53.57 | 6.76 | 130.04 |
| 4 | 0.58 | 39.22 | 6.29 | 75.23 | 4.49 | 113.69 |
| 8 | 0.41 | 59.17 | 6.18 | 142.10 | 9.67 | 263.68 |
| 16 | 0.83 | 135.49 | 8.70 | 382.89 | 5.70 | 134.46 |

- **Headless Chromium Large-Plan Rendering (`demo.phase12_dashboard_check.mjs`):** Under `2` plans (`54` total tasks), dashboard rendered bounded lists (`renderedTasks: 20`, `dagCircles: 24`, `tokenInputCleared: true`) with `0` JavaScript runtime exceptions.

## Observed Bottlenecks & Scaling Boundaries

- Write-transaction serialization (`BEGIN IMMEDIATE` in SQLite; `_ADVISORY_WRITE_LOCK_KEY` in PostgreSQL) preserves atomic path-overlap guarantees at the cost of linearizing concurrent writers (PostgreSQL p95 reaches `613.64 ms` under `16`-worker contention over Docker loopback TCP).
- Under strict single-connection PostgreSQL pool saturation (`max_size=1`, `AGENTVCS_DB_POOL_TIMEOUT=0.3`), concurrent requests fail fast (< `3.0s`) with sanitized HTTP `503` instead of queuing for `30s`.
