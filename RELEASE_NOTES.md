# AgentVCS Release Notes — `0.1.0` (Phase 7 Release Candidate)

## Summary

AgentVCS `0.1.0` completes Phase 7 (Production Readiness, Real AI Agent Integration, and Release Engineering) on top of Phases 1–6 (core claim ledger, MCP stdio server, Git enforcement & webhooks, Python AST analysis & dashboard/SSE, merge forecasting & replay, and sample app/Docker baseline).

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

- Hosted GitHub Actions runs (`tests.yml`, `agentvcs-verify.yml`, `release.yml`) and real GitHub webhook delivery remain unverified against GitHub's cloud service from this local environment.
- Claude Code (`2.1.341`) interactive LLM sessions and VS Code Copilot GUI chat sessions remain unverified (Codex CLI real sessions and official MCP SDK integration tests were executed).
- No built-in TLS termination or HTTP rate limiting (deploy behind a TLS reverse proxy or Tailscale).
- Reliability verification records (`POST /intelligence/verification`) are authenticated but self-reported.
- No formal third-party penetration test or external dependency CVE audit was performed.
