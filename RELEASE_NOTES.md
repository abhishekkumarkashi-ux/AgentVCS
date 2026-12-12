# AgentVCS Release Notes — `0.1.0` (Phase 14 Production Release Candidate)

## Summary

AgentVCS `0.1.0` completes Phases 1–14 (Cross-Language Intelligence, PostgreSQL Multi-Process Scalability, Autonomous Multi-Agent Orchestration, Real Multi-Agent Codex Validation, Live Deployment Hardening, and Release Engineering).

## Phase 13–14 Highlights

- **PostgreSQL Readiness, Pool Hardening & Shutdown Safety:** `check_readiness()` supports both SQLite (`sqlite_master`) and PostgreSQL (`to_regclass('public.schema_migrations')`), `PostgresRepository` configures bounded pool timeouts (`AGENTVCS_DB_POOL_TIMEOUT=5.0`s default) failing fast with sanitized HTTP `503 Database temporarily unavailable`, FastAPI `lifespan` closes repositories cleanly on shutdown, and `avcs db info` / `avcs doctor` surface sanitized PostgreSQL diagnostics.
- **Packaging, Backup & Workflow Hardening:** `pyproject.toml` packages `migrations_postgres/*.sql` alongside SQLite migrations, `server/storage/backup.py` rejects symlinks across backup/verify/restore operations, and `.github/workflows/tests.yml` / `.github/workflows/release.yml` validate PostgreSQL 16 live tests, wheel migration data, clean-venv `/readyz`, frontend builds, and Docker `/readyz`.
- **Team Onboarding & Outage Sanitization (Phase 13):** Added `avcs project members`, `avcs project add-member`, `avcs project remove-member`, sanitized database exception handling, `demo/phase13_acceptance.py`, and live 3-agent Codex CLI verification (`demo/phase12_codex_validation.py`).
- **Autonomous Orchestration & Cross-Language Intelligence (Phases 9–12):** Added Tree-sitter Python/JS/JSX/TS/TSX dependency mapping, OpenAPI contract analysis, DAG orchestration plans, CAS assignment, bound approvals, stalled recovery, and Dashboard Orchestration Center (`docs/phase14/`).

## Phase 8 Highlights

- **Centralized Versioning & Packaging:** Single version source of truth in `server/version.py` (`0.1.0`), `avcs --version`, `avcs-mcp --version`, `build` + `twine check` validation, clean-wheel virtual environment verification, `CHANGELOG.md`, `CONTRIBUTING.md`, and `docs/release-process.md`.
- **Developer Onboarding & Client Guides:** Added `docs/getting-started.md`, `docs/installation.md`, `docs/configuration.md`, `docs/codex-integration.md`, `docs/claude-code-integration.md`, and `docs/vscode-copilot-integration.md`.
- **Unified Diagnostics (`avcs doctor`):** Single command inspecting runtime versions, SQLite configuration, `/healthz`, `/readyz`, `/auth/me`, and MCP connectivity without exposing credentials.
- **Backend / Frontend Multi-Agent Demo:** Added `python -m demo.multi_agent_demo`, `tests/test_multi_agent_demo.py`, and `docs/multi-agent-demo.md`.
- **Security & Dependency Verification:** Rejected embedded URL credentials in `MCPSettings.validate_server_url`, restricted POSIX SQLite files to `0o600`, and verified zero known dependency CVEs via `pip-audit`.

## Phase 7 Highlights

- **Administrative Token Lifecycle & Recovery (Migration `007`):**
  - Added `human_tokens` and `auth_audit_events` tables while preserving existing human accounts, tokens, agents, and projects.
  - Added admin REST routes and `avcs human` / `avcs token` CLI commands for creating additional tokens, atomic token rotation, token revocation, and audit inspection.
  - Added trusted local administrator recovery (`avcs admin recover-token --confirm`) directly against SQLite with no unauthenticated HTTP reset endpoint.
- **Database & Docker Consistency:**
  - Canonicalized `AGENTVCS_DATABASE_PATH` > `AGENTVCS_DATABASE_URL` resolution to absolute paths and added non-mutating `avcs db info` diagnostics with conflict detection.
  - Verified project persistence across container stop/start and full restarts in isolated Docker Compose tests.
- **Real MCP Client Integration:**
  - Added read-only/stateful `ToolAnnotations`, `python -m agentvcs_mcp.server --check` / `avcs mcp doctor`, and templates under `templates/mcp/` for Codex, Claude Code, and VS Code Copilot/Workspace.
  - Verified two independent real **Codex CLI (`0.176.0-alpha.10`)** MCP stdio sessions end-to-end against a live AgentVCS server.
- **CI/CD & Security Hardening:**
  - Updated `.github/workflows/tests.yml` with `pip check`, `compileall`, template checks, `node --check web/static/dashboard.js`, full/sample test suites, benchmark smoke test, and Docker build + `/healthz` smoke test.
  - Added manual `.github/workflows/release.yml` (artifact build + SHA256 checksums, no automatic publish).
  - Added HTTP security headers, `/dashboard` CSP, `AGENTVCS_DISABLE_DOCS`, OSError path-leak prevention, global 500 handler, `/events` credential sanitization, and SSE connection caps.
- **Observability & Backups:**
  - Added `/readyz`, admin-only `/metrics`, `X-Correlation-ID` propagation, and structured JSON logging (`server/observability.py`).
  - Added online SQLite backup, integrity/FK verification, and non-destructive restore (`avcs db backup`, `avcs db verify-backup`, `avcs db restore`).
- **Hardened Container & End-to-End Acceptance:**
  - Hardened `Dockerfile` (`chmod 700 /data`, `/readyz` healthcheck, graceful shutdown timeout) and `compose.yaml` (`read_only: true`, `cap_drop: [ALL]`, `no-new-privileges:true`, `tmpfs: /tmp`).
  - Added `tests/test_acceptance_e2e.py` covering all 16 end-to-end acceptance steps on `demo/sample_project`.

## Performance & Supported Workload Summary

Measured locally on Python `3.12.10` (`python -m demo.benchmark --iterations 200 --warmup 20 --suite extended`, in-process FastAPI `TestClient`):

- `GET /events` (200 ops, 20 warmup): `12.48 ms` avg, `12.28 ms` median, `13.67 ms` p95, `80.09 ops/s`, `0` errors.
- Concurrent exclusive claim contention (16 threads): `1` granted, `15` contested, `0.450 s` total, `126.30 ms` avg.
- Historical replay (1,000 events): `77.33 ms`, `incomplete: false`.
- Sample project AST analysis: `52.45 ms`; blast radius: `19.46 ms`; dashboard overview: `19.70 ms`; merge forecast (`git merge-tree`): `862.64 ms`.

**Supported workload & scaling limits:** Designed for single-process deployment (one Uvicorn worker + local SQLite WAL volume, up to tens of concurrent agents, <= 5,000 Python files / 50 MB source per analysis, <= 5,000 events per replay, <= 100 concurrent SSE connections by default). **Does not support horizontal scaling across multiple server processes sharing SQLite over a network filesystem.**

## Known Limitations

- Hosted GitHub Actions `Tests` and `Release Candidate Verification` passed on commit `219968f` (`v0.1.0`); real external GitHub.com webhook delivery remains unverified against GitHub's cloud service.
- `agentvcs` is not published on PyPI, and GitHub Release `v0.1.0` currently attaches source archives only (no downloadable `.whl` or `.tar.gz` assets yet). Install directly via `pip install "git+https://github.com/abhishekkumarkashi-ux/AgentVCS.git@v0.1.0"` or a local source clone (`MIT` license at `LICENSE`).
- Claude Code interactive LLM sessions and VS Code Copilot GUI chat sessions remain externally unverified (`codex-cli` up to `0.177.1` real stdio sessions and official MCP SDK integration tests were executed).
- No built-in TLS termination (terminate TLS behind Caddy/Nginx or Tailscale; built-in rate limiting is disabled by default in `development` profile and defaults to `600/min` in `production`).
- Reliability verification records (`POST /intelligence/verification`) are authenticated but self-reported.
- No formal third-party penetration test was performed.
