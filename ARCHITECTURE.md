# AgentVCS Architecture

> Release candidate documentation for AgentVCS `0.1.0`. See also [docs/architecture.md](docs/architecture.md) and [docs/decisions.md](docs/decisions.md).

## Core Principle

AgentVCS sits on top of Git as a shared claims ledger, enforcement layer, and coordination intelligence service:

- **The ledger holds intent** (claims, leases, path policies, interface contracts, notices, decisions, and sequenced events).
- **Git holds source code.** AgentVCS never stores repository source text in SQLite.

## System Components

| Component | Path | Responsibility |
|---|---|---|
| **FastAPI app & middleware** | `server/main.py`, `server/observability.py` | Security headers, CSP, correlation IDs (`X-Correlation-ID`), structured JSON logs, bounded metrics, unhandled error handling |
| **REST adapters** | `server/api/routes.py` | Thin HTTP endpoints, bearer token auth, admin authorization, SSE `/stream`, `/healthz`, `/readyz`, `/metrics` |
| **Core ledger service** | `server/services/core.py` | Atomic claims (`BEGIN IMMEDIATE`), lease expiration/takeover, token lifecycle & recovery, project membership, contracts, inbox, GitHub webhooks |
| **Storage & backups** | `server/storage/sqlite_repo.py`, `server/storage/migrations/`, `server/storage/backup.py` | SQLite WAL repository, ordered schema migrations (`001`–`007`), online SQLite backup/restore & integrity verification |
| **Static AST & dependency analysis** | `server/analysis/` | Non-executing Python `ast`/`tokenize` scanner, incremental file-hash cache, dependency graph, blast radius, contract diffs |
| **Predictive intelligence** | `server/intelligence/service.py` | Read-only `git merge-tree` merge forecasting, event-derived reliability evidence, bounded historical replay (up to 5,000 events), situational briefs |
| **CLI** | `cli/main.py`, `cli/client.py`, `cli/verification.py`, `cli/hooks.py` | `avcs` Typer CLI for bootstrap (`init`), token/admin management, DB backup/restore/diagnostics, Git verification, and hooks |
| **MCP stdio adapter** | `agentvcs_mcp/server.py`, `agentvcs_mcp/config.py` | Official MCP SDK (`mcp>=1,<2`) stdio server delegating to the authenticated REST API; binds project and agent identity at startup |
| **Dashboard** | `server/api/dashboard.py`, `web/templates/`, `web/static/` | Five Jinja2 documents share a layout and session. Each imports its own JS module, with REST reads and `Last-Event-ID` SSE updates |

## Database Schema & Migrations

SQLite runs in WAL mode with `PRAGMA foreign_keys = ON` and a 30-second `busy_timeout`. Migrations in `server/storage/migrations/` execute idempotently inside `BEGIN IMMEDIATE` transactions:

1. `001_initial.sql`: `humans`, `projects`, `agents`, `claims`, `claim_paths`, `path_policies`, `notices`, `events`.
2. `002_phase2_coordination.sql`: `contracts`, `decisions`.
3. `003_project_members.sql`: `project_members` allowlist and legacy backfill.
4. `004_phase3_webhooks.sql`: `webhook_deliveries` durable deduplication registry.
5. `005_phase4_analysis.sql`: `analysis_file_cache`, `analysis_runs`, `analysis_notice_deliveries`.
6. `006_phase5_intelligence.sql`: `events.event_version`, `merge_forecasts`, `intelligence_observations`.
7. `007_phase7_tokens_and_audit.sql`: `human_tokens` (multi-token lifecycle with revocation metadata) and `auth_audit_events`.

## Single-Process Architecture & Scaling Boundaries

AgentVCS is intentionally a **single-process FastAPI + SQLite** application:

- SQLite `BEGIN IMMEDIATE` serializes write transactions cleanly on one host without an external message broker.
- **No horizontal scaling:** Do not run multiple independent API containers or multiple Uvicorn worker processes against a shared network filesystem SQLite file. Scale vertically or isolate per-team deployments until a future PostgreSQL repository backend is implemented.
