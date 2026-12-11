# Changelog

All notable changes to AgentVCS are documented in this file.

## [0.1.0] — Release Candidate (Phases 1–8)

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
