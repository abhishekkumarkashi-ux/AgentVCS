# Phase 14 Production Release Architecture

Phase 14 finalizes AgentVCS `0.1.0` on top of Phases 1–13, focusing on backend readiness parity, PostgreSQL connection pool resilience, clean server shutdown, packaging completeness, CI hardening, and release documentation.

## System Topology

1. **Application Layer (`server/main.py`):**
   - FastAPI factory `create_app(database)` with security headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, `/dashboard` CSP `script-src 'self'`), `X-Correlation-ID` propagation, structured JSON logs (`server/observability.py`), bounded in-process `MetricsRegistry`, admin-only `/metrics`, and FastAPI `lifespan` cleanup calling `repository.close()` on graceful ASGI shutdown.
   - `unhandled_exception_handler` translates `sqlite3.Error`, `psycopg`, and `psycopg_pool` exceptions into sanitized HTTP `503 {"detail": "Database temporarily unavailable", "correlation_id": ...}` without disclosing database paths, DSNs, or tokens.
2. **Storage & Diagnostics (`server/storage/`, `server/config.py`, `server/observability.py`):**
   - **SQLite WAL (default single-node):** `SQLiteRepository` with `BEGIN IMMEDIATE` write transactions, `0o600` file permissions on POSIX, and 8 schema migrations (`001`–`008`).
   - **PostgreSQL 16 (optional multi-process `agentvcs[postgres]`):** `PostgresRepository` with advisory write lock serialization (`_ADVISORY_WRITE_LOCK_KEY`), read-only read transactions, configurable bounded pool sizing (`AGENTVCS_DB_POOL_MIN_SIZE` default `1`, `AGENTVCS_DB_POOL_MAX_SIZE` default `20`, `AGENTVCS_DB_POOL_TIMEOUT` default `5.0`s), and packaged SQL migrations (`migrations_postgres/001_all.sql`, `002_phase11_orchestration.sql`).
   - `check_readiness(repository)` now branches cleanly on `repository.dialect` (`sqlite_master` for SQLite; `to_regclass('public.schema_migrations')` for PostgreSQL).
   - `database_diagnostics()` inspects SQLite metadata read-only and probes PostgreSQL safely via sanitized URLs (`sanitize_url`) without creating uninitialized DB files or exposing passwords.
3. **Backup & Recovery (`server/storage/backup.py`, `cli/main.py`):**
   - Online SQLite backups via `sqlite3.Connection.backup`, `PRAGMA integrity_check`, `PRAGMA foreign_key_check`, symlink rejection on source/destination/target paths, and non-destructive restore with `--force` and `--confirm` gates.
4. **Clients & Orchestration:**
   - Official MCP stdio adapter (`agentvcs_mcp/server.py`) binding authenticated project and agent identity server-side.
   - CLI (`avcs`), Git pre-commit hooks, PR verification (`avcs verify`), and signed GitHub webhook ingestion (`/webhooks/github`).
   - Phase 11 orchestration (`server/orchestration/`): DAG decomposition, wave scheduler, explainable capability matching, CAS task assignment, bound human approvals, stalled-task recovery (`active` exclusive file claims preserved), and allowlisted validation runner (`server/orchestration/validation.py`).
