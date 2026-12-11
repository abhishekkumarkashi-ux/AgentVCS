# Phase 9 Performance Benchmarks

Measured using `.\.venv312\Scripts\python.exe -m demo.phase9_benchmark` (`in-process FastAPI TestClient over isolated WAL SQLite on local Windows host`).

## Concurrency Scaling (Contested Same-File Claims)

| Workers | Granted | Contested | Failures | Avg Latency (ms) | Median (ms) | P95 (ms) | Throughput (ops/s) | Error Rate |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2 | 1 | 1 | 0 | 180.6483 | 180.6483 | 197.0726 | 9.96 | 0.0 |
| 4 | 1 | 3 | 0 | 67.5396 | 69.3024 | 86.2576 | 41.62 | 0.0 |
| 8 | 1 | 7 | 0 | 127.2184 | 128.3785 | 164.6842 | 44.75 | 0.0 |
| 16 | 1 | 15 | 0 | 214.8816 | 197.2956 | 372.4100 | 40.61 | 0.0 |

## Per-Operation Latency & Throughput

| Operation | Count | Avg (ms) | Median (ms) | P95 (ms) | Throughput (ops/s) | Error Rate |
|---|---:|---:|---:|---:|---:|---:|
| Claim acquisition | 30 | 34.0660 | 32.5692 | 46.7700 | 29.35 | 0.0 |
| Claim rejection (`409`) | 30 | 32.7662 | 31.7571 | 37.6453 | 30.52 | 0.0 |
| Heartbeat | 30 | 34.2700 | 34.0969 | 44.4346 | 29.18 | 0.0 |
| Notice delivery roundtrip (`POST /contracts` + `GET /inbox`) | 15 | 69.5696 | 68.8261 | 75.8792 | 14.37 | 0.0 |
| Ledger retrieval (`GET /ledger`) | 30 | 43.3272 | 39.1834 | 60.7038 | 23.08 | 0.0 |
| Dependency analysis (`POST /analysis`) | 5 | 138.7080 | 86.4226 | 352.2800 | 7.21 | 0.0 |
| Merge forecast (`POST /intelligence/merge-forecasts`) | 5 | 371.3819 | 30.2654 | 1737.4441 | 2.69 | 0.0 |

## Event Ledger Replay Scaling & Coordination Overhead

- **Replay latency (`limit=500`):**
  - Baseline ledger before synthetic padding: `330` events
  - `200` target events (`36` reconstructed claims): `75.1329 ms`
  - `600` target events (`36` reconstructed claims): `90.4128 ms`
  - `1000` target events (`36` reconstructed claims): `81.4839 ms`
- **Coordination overhead vs baseline `/healthz`:**
  - `/healthz` median latency: `7.7113 ms`
  - Full `claim` + `check` + `release` cycle median latency: `87.7627 ms`
  - Added coordination overhead: `80.0514 ms`

## Scope & Scaling Limitations

- Single-node WAL SQLite (`busy_timeout=30000`) serializes write transactions reliably up to 16 concurrent threads with zero coordination errors, but is not horizontally scalable across multi-writer hosts.
- Measurements exclude TCP socket handshake/network latency because `TestClient` executes in-process.
