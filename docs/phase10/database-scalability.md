# Database Scalability Architecture

AgentVCS defaults to **WAL-mode SQLite** for simple zero-dependency deployment and adds an **optional PostgreSQL backend** (`PostgresRepository`) for multi-process / shared-server coordination where multiple API processes write concurrently.

## Option Evaluation

- **Option A — SQLite WAL Tuning (Implemented & Default)**:
  - Retained `journal_mode=WAL`, `foreign_keys=ON`, and `busy_timeout=30000`, and added `PRAGMA temp_store = MEMORY` plus `PRAGMA synchronous = NORMAL` for file-backed SQLite databases in `server/storage/sqlite_repo.py`.
  - Suitable for single-node local or small-team deployments (`1` to `64` concurrent workers measured cleanly without SQLITE_BUSY errors on single-host disk).
  - Limitation: SQLite WAL must not run on multi-writer network filesystems (NFS/SMB) or multiple independent application instances on separate hosts.
- **Option B — Optional PostgreSQL Backend (Implemented)**:
  - `server/storage/factory.py` selects `PostgresRepository` when `AGENTVCS_DATABASE_URL` begins with `postgresql://` or `postgres://` (unless overridden by `AGENTVCS_DATABASE_PATH`).
  - Uses `psycopg_pool.ConnectionPool` (`min_size=1`, `max_size=20`) and serialized immediate write transactions (`SET TRANSACTION ISOLATION LEVEL READ COMMITTED` + `SELECT pg_advisory_xact_lock(74219831)`) to enforce atomic exclusive path overlap checks across independent OS processes and application workers.
  - PostgreSQL schema lives in `server/storage/migrations_postgres/001_all.sql` (matching SQLite migrations `001`–`007`).

## Atomicity & Multi-Process Evidence

Tested in `tests/test_database_scalability.py`:

- **SQLite WAL 6-process spawn race**: 6 independent Python OS processes barrier-synchronized on the same exclusive file path -> strictly `1` `granted`, `5` `contested`, `0` lost locks.
- **Live PostgreSQL 8-process spawn race** (`postgres:16-alpine`): 8 independent Python OS processes barrier-synchronized against PostgreSQL via `PostgresRepository` -> strictly `1` `granted`, `7` `contested`, `0` errors.

## Limitations & Trade-Offs

- Because claim path overlap uses prefix/directory matching (`paths_overlap` in Python) rather than equality on a single path column, `PostgresRepository.transaction(immediate=True)` serializes immediate write transactions with a cluster-wide advisory lock. This preserves identical exclusion semantics to `BEGIN IMMEDIATE` in SQLite, while bounding maximum write throughput across unrelated projects to single-lock serialization.
- `avcs db backup` and `avcs db restore` remain SQLite-only and fail safely with explicit instructions to use `pg_dump` / `pg_restore` when configured for PostgreSQL.
