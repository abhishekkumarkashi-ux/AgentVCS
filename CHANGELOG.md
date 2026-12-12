# Changelog

All notable changes to AgentVCS are documented in this file.

## [0.1.0] — Production Release Candidate (Phases 1–14)

### Added & Hardened (Phases 9–14)
- **PostgreSQL & Pool Resilience (Phase 14):** Fixed `/readyz` readiness checks for PostgreSQL (`to_regclass('public.schema_migrations')`), added configurable fast-fail pool bounds (`AGENTVCS_DB_POOL_MIN_SIZE`, `AGENTVCS_DB_POOL_MAX_SIZE`, `AGENTVCS_DB_POOL_TIMEOUT=5.0`s) returning sanitized HTTP `503`, added ASGI `lifespan` repository cleanup on shutdown, and extended `avcs db info` / `avcs doctor` diagnostics safely for PostgreSQL.
- **Packaging, Security & CI (Phase 14):** Bundled `migrations_postgres/*.sql` in `pyproject.toml` wheel package data, rejected symlinks in `server/storage/backup.py`, hardened `.github/workflows/tests.yml` (PostgreSQL 16 service job + Docker `/readyz` + frontend build) and `.github/workflows/release.yml`, added `tests/test_phase14_release_hardening.py`, and published `docs/phase14/`.
- **Deployment & Onboarding (Phase 13):** Added `avcs project members`/`add-member`/`remove-member`, sanitized database error `503` handler in `server/main.py`, reproducible acceptance suite (`demo/phase13_acceptance.py`), and setup guides under `docs/phase13/`.
- **Autonomous Orchestration & Real Validation (Phases 11–12):** Goal-to-DAG task decomposition, wave scheduler, explainable capability matching, CAS task assignment, bound single-use approvals, stalled task recovery, allowlisted validation runner, Dashboard Orchestration Center (`#orchestration-center`), and live 3-agent Codex CLI + headless Chromium validation.
- **Cross-Language Intelligence & Scalability (Phases 9–10):** Tree-sitter JS/JSX/TS/TSX dependency graphs, OpenAPI backend/frontend contract mapping, coordination risk reports, optional PostgreSQL backend (`agentvcs[postgres]`), and FastAPI + React Task Manager reference app.

### Added (Phase 8 — Release, Adoption & Real-World Validation)
- Centralized version source of truth in `server/version.py` (`__version__ = "0.1.0"`), dynamic `pyproject.toml` versioning, `avcs --version`, and `avcs-mcp --version`.
- Release build & clean-wheel verification workflow updates in `.github/workflows/release.yml` (`build`, `twine check`, isolated wheel venv verification).
- Unified diagnostic command `avcs doctor` (and `--strict`) checking Python/Git runtime, database diagnostics, `/healthz`, `/readyz`, `/auth/me`, and MCP setup without leaking secrets.
- Reproducible scripted backend/frontend multi-agent demonstration (`python -m demo.multi_agent_demo`, `tests/test_multi_agent_demo.py`, `docs/multi-agent-demo.md`).
- Security hardening: `MCPSettings.validate_server_url` rejects embedded URL credentials; `SQLiteRepository` restricts newly initialized POSIX database files to `0o600`.
- Onboarding and integration documentation: `docs/getting-started.md`, `docs/installation.md`, `docs/configuration.md`, `docs/codex-integration.md`, `docs/claude-code-integration.md`, `docs/vscode-copilot-integration.md`, `docs/release-process.md`, `CONTRIBUTING.md`, and `CHANGELOG.md`.

### Added (Phase 7 — Production Readiness & Real MCP Integration)
- Migration `007_phase7_tokens_and_audit.sql` adding `human_tokens` and `auth_audit_events`.
- Admin REST/CLI token lifecycle (`avcs human`, `avcs token create/rotate/revoke/list/audit`) and trusted local admin recovery (`avcs admin recover-token --confirm`).
- Read-only database diagnostics (`avcs db info`), online SQLite backup/verify/restore (`avcs db backup`, `avcs db verify-backup`, `avcs db restore`), and `avcs mcp doctor`.
- Operational endpoints (`GET /readyz`, admin `GET /metrics`), `X-Correlation-ID`, structured JSON logging, `/dashboard` strict CSP, security headers, and `AGENTVCS_DISABLE_DOCS`.
- Hardened `Dockerfile` and `compose.yaml` (`read_only: true`, `cap_drop: [ALL]`, `no-new-privileges:true`, UID/GID `10001`).
- Linux POSIX pre-commit hook permission fix (`[ -x "$user_hook" ]`) verified on hosted GitHub Actions (`ubuntu-latest`).

### Previous Phases (Phases 1–6)
- **Phase 6:** Sample FastAPI project (`demo/sample_project`), scripted MCP demo (`demo/run_demo.py`), local benchmark runner (`demo/benchmark.py`), and prompt-injection trust boundaries on situational briefs.
- **Phase 5:** Read-only `git merge-tree` merge forecasts, event-based reliability evidence, bounded historical replay, situational briefs, and coordination risks.
- **Phase 4:** Non-executing Python AST analysis, incremental dependency graphs, contract diff notices, live dashboard, and `Last-Event-ID` SSE stream.
- **Phase 3:** Git ownership verification (`avcs verify`), managed pre-commit hooks, GitHub Actions workflow, signed GitHub webhooks, and branch reconciliation.
- **Phase 2:** Official MCP SDK stdio server (`agentvcs_mcp`), interface contracts, project decisions, and project membership allowlists.
- **Phase 1:** Atomic SQLite claim engine (`BEGIN IMMEDIATE`), 30-minute leases, protected path approvals, REST API, `avcs` CLI, and sequenced event log.
