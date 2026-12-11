# Phase 10 Performance & Scalability Benchmarks

Measured on local Windows host (`Windows-11-10.0.26300-SP0`, Python `3.12.10`, `12` CPUs) using:

```powershell
.\.venv312\Scripts\python.exe -m demo.phase10_benchmark --workers 2,4,8,16,32,64 --iterations 20 --postgres-url "postgresql://agentvcs:agentvcs_test_pw@127.0.0.1:55432/agentvcs_test"
```

## Graph Metrics (`demo/phase9_task_manager` Extended Fixture)

- Files scanned: `20`
- Graph nodes: `180`
- Graph edges: `340`
- Resolved dependencies: `281`
- Explicit unresolved dependencies: `46`
- Mapped API endpoints: `10`

## Contention Scaling (Same-File Exclusive Claims, 2–64 Workers)

### SQLite WAL (`busy_timeout=30000`, `temp_store=MEMORY`, `synchronous=NORMAL`)

| Workers | Granted | Contested | Errors | Avg (ms) | Median (ms) | P95 (ms) | Throughput (ops/s) | Error Rate |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2 | 1 | 1 | 0 | 101.8362 | 101.8362 | 105.7047 | 18.34 | 0.0 |
| 4 | 1 | 3 | 0 | 74.4187 | 71.7474 | 101.4681 | 37.77 | 0.0 |
| 8 | 1 | 7 | 0 | 110.8206 | 110.9721 | 150.7905 | 47.89 | 0.0 |
| 16 | 1 | 15 | 0 | 148.4928 | 119.4629 | 317.4284 | 50.13 | 0.0 |
| 32 | 1 | 31 | 0 | 393.8928 | 338.8516 | 793.2220 | 37.74 | 0.0 |
| 64 | 1 | 63 | 0 | 785.1519 | 692.5336 | 1401.8503 | 38.18 | 0.0 |

### PostgreSQL (`postgres:16-alpine` via TCP `127.0.0.1:55432`, `pg_advisory_xact_lock`)

| Workers | Granted | Contested | Errors | Avg (ms) | Median (ms) | P95 (ms) | Throughput (ops/s) | Error Rate |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2 | 1 | 1 | 0 | 110.8209 | 110.8209 | 124.0111 | 15.96 | 0.0 |
| 4 | 1 | 3 | 0 | 108.6954 | 109.2754 | 149.6192 | 26.08 | 0.0 |
| 8 | 1 | 7 | 0 | 212.6664 | 211.0290 | 316.9960 | 24.48 | 0.0 |
| 16 | 1 | 15 | 0 | 362.1649 | 360.6267 | 577.6076 | 25.98 | 0.0 |
| 32 | 1 | 31 | 0 | 653.2557 | 686.6436 | 941.1114 | 28.39 | 0.0 |
| 64 | 1 | 63 | 0 | 1057.9972 | 1080.9050 | 1775.1051 | 30.38 | 0.0 |

## Per-Operation Latency, Throughput & Peak Memory

| Operation | Count | Avg (ms) | Median (ms) | P95 (ms) | Throughput (ops/s) | Peak Memory (MiB) | Error Rate |
|---|---:|---:|---:|---:|---:|---:|---:|
| Claim acquisition | 20 | 20.4383 | 19.4761 | 25.7774 | 48.93 | — | 0.0 |
| Claim rejection (`409`) | 20 | 19.3095 | 18.3508 | 23.0804 | 51.79 | — | 0.0 |
| Heartbeat | 20 | 20.8941 | 18.9031 | 28.8143 | 47.86 | — | 0.0 |
| Notice delivery roundtrip | 10 | 44.2497 | 40.1582 | 63.3430 | 22.60 | — | 0.0 |
| Ledger retrieval | 20 | 24.8472 | 23.2882 | 36.9581 | 40.25 | — | 0.0 |
| Python AST analysis (batch) | 20 | 128.2992 | 111.7160 | 202.2067 | 7.79 | 0.8017 | 0.0 |
| JavaScript AST analysis (batch) | 20 | 94.4805 | 92.6701 | 104.1408 | 10.58 | 0.3526 | 0.0 |
| TypeScript/TSX AST analysis (batch) | 20 | 6.2624 | 6.3029 | 6.5458 | 159.65 | 0.0783 | 0.0 |
| Cross-language graph build | 10 | 22.1405 | 21.1764 | 30.0839 | 45.16 | 0.5281 | 0.0 |
| OpenAPI contract mapping | 20 | 1.4580 | 1.4616 | 1.5693 | 685.50 | 0.0281 | 0.0 |
| Blast-radius calculation | 10 | 20.7267 | 20.3888 | 24.4127 | 48.25 | — | 0.0 |
| Merge forecasting | 5 | 197.3034 | 13.7817 | 928.4986 | 5.07 | — | 0.0 |
| Event replay | 10 | 44.0981 | 41.0184 | 75.5212 | 22.68 | — | 0.0 |
| Concurrent project isolation | 32 | 236.1108 | 178.7246 | 731.6781 | 37.49 | — | 0.0 |

Zero project isolation breaches occurred across the 32 concurrent cross-project requests (`isolation_breaches = 0`).

## Phase 9 vs Phase 10 Baseline Comparison

| Metric | Phase 9 Baseline | Phase 10 Measured | Notes |
|---|---:|---:|---|
| 16-worker SQLite avg (ms) / ops/s | 214.8816 / 40.61 | 148.4928 / 50.13 | Improved with `temp_store=MEMORY` & `synchronous=NORMAL` |
| Claim acquisition avg (ms) | 34.0660 | 20.4383 | `-40%` latency |
| Claim rejection avg (ms) | 32.7662 | 19.3095 | `-41%` latency |
| Heartbeat avg (ms) | 34.2700 | 20.8941 | `-39%` latency |
| Notice delivery avg (ms) | 69.5696 | 44.2497 | `-36%` latency |
| Ledger retrieval avg (ms) | 43.3272 | 24.8472 | `-43%` latency |

*Note: Local in-process `TestClient` measurements exclude WAN/LAN socket handshake latency; Docker PostgreSQL runs inside a local container over loopback TCP.*
