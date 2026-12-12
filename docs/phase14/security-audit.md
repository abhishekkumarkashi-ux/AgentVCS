# Phase 14 Production Security Audit

This document summarizes the internal production security audit conducted for Phase 14 across authentication, authorization, MCP binding, REST endpoints, dashboard CSP, database access, backups, and CI workflows. This internal code review and automated test suite do not constitute an independent third-party penetration test.

## Audit Scope & Controls Verified

- **Authentication & Token Lifecycle (`server/services/core.py`, `cli/main.py`):** `32`-byte URL-safe random bearer tokens hashed with SHA-256 into `human_tokens`; plaintext shown once at initialization/creation/rotation/recovery; atomic rotation revokes previous tokens immediately (`401` on reuse); `avcs admin recover-token --confirm` operates locally against DB with no HTTP password-reset endpoint.
- **Identity & Project Isolation:** `project_members` membership allowlists enforced across claims, ledger, analysis, intelligence, orchestration, and SSE streams; `_require_agent` binds every agent action and MCP session to the owning authenticated human (`403` on cross-project outsider access or agent impersonation).
- **Administrative Authorization:** Human provisioning, token lifecycle, `/auth/audit`, `/projects`, `/projects/{id}/members`, protected paths, claim/plan approvals, and `/metrics` enforce `require_admin`.
- **Approval Binding & Anti-Replay (`server/orchestration/service.py`):** Approvals bind `action_type`, `resource_id`, expiration, and SHA-256 canonical `parameters_sha256` with single-use `status = 'approved' -> 'consumed'` atomic update (`403` on parameter tampering, `409` on replay/expired).
- **Dashboard & HTTP Headers (`server/main.py`, `web/static/dashboard.js`):** Strict CSP (`script-src 'self'`), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`, bearer tokens kept only in JS memory, `textContent`/DOM APIs (zero `innerHTML`/`eval`), plus server-side secret redaction (`sanitize_dashboard_value`).
- **Command & Path Safety:** Repository checkouts resolved strictly inside `AGENTVCS_REPOSITORIES_ROOT` rejecting symlinks and traversal; validation profiles limited to configured allowlists (`validation.py`, `shell=False`); claim paths normalized to reject `..`, null bytes, drive prefixes, and parent/child overlaps (`paths.py`).
- **Webhooks & CI/CD:** `POST /webhooks/github` requires raw HMAC-SHA256 `X-Hub-Signature-256`, canonical `X-GitHub-Delivery` UUID deduplication, 25 MiB cap, and repository match; GitHub workflows run with `permissions: contents: read` and skip fork verification gracefully without leaking or exposing `AGENTVCS_TOKEN`.
- **Dependency Scan (`pip-audit`):** Audited all frozen third-party Python dependencies in `.venv312` (`pip-audit --no-deps --disable-pip`) with exit code `0` (**No known vulnerabilities found**).

## Phase 14 Findings & Remediations

| ID | Severity | Component | Finding & Impact | Resolution | Status |
| --- | --- | --- | --- | --- | --- |
| `P14-S01` | Medium (Reliability/Availability) | `server/observability.py` (`check_readiness`) | Queried SQLite-only `sqlite_master` regardless of backend, forcing `/readyz` to return `503` whenever PostgreSQL was active. | Branch cleanly on `repository.dialect` (`to_regclass('public.schema_migrations')` for PostgreSQL). | **Fixed** (`test_phase14_release_hardening.py`) |
| `P14-S02` | Medium (Availability/DoS) | `server/storage/postgres_repo.py` (`PostgresRepository`) | Inherited `psycopg_pool`'s `30s` default wait on pool exhaustion, stalling requests past CLI (`10s`) and Docker healthcheck (`3s`) timeouts. | Default `AGENTVCS_DB_POOL_TIMEOUT=5.0`s (`min>=0.2s`), configurable pool bounds, verified fast `503 Database temporarily unavailable` with no DSN leak. | **Fixed** (`test_phase14_release_hardening.py`) |
| `P14-S03` | Medium (Packaging Integrity) | `pyproject.toml` | Wheel `package-data` omitted `migrations_postgres/*.sql`, preventing PostgreSQL initialization from built wheel installations. | Added `"migrations_postgres/*.sql"` to `server.storage` package-data and enforced inside release CI + packaging tests. | **Fixed** (`pyproject.toml`, `test_release_packaging.py`) |
| `P14-S04` | Low/Medium (Filesystem Safety) | `server/storage/backup.py` | Backup verification, creation, and restore resolved paths without rejecting symbolic links at caller-supplied targets. | Added `_reject_symlink` check prior to resolution across `verify_sqlite_backup`, `create_sqlite_backup`, and `restore_sqlite_backup`. | **Fixed** (`test_phase14_release_hardening.py`) |
| `P14-S05` | Info/Lifecycle | `server/main.py` (`create_app`) | FastAPI lacked an ASGI `lifespan` handler calling `repository.close()`, delaying pool teardown on graceful shutdown. | Added ASGI `lifespan` closing `repository.close()` cleanly on exit. | **Fixed** (`test_phase14_release_hardening.py`) |

## Operational Boundaries (Explicitly Scoped)

- File claims and Git hooks coordinate cooperating MCP/CLI/Git clients only; AgentVCS does not provide OS kernel sandboxing against uncooperative processes writing directly to disk.
- **CORS, Rate Limiting & Startup Guard (`server/config.py`, `server/main.py`, `server/observability.py`):** `load_and_validate_config()` enforces explicit non-wildcard CORS origins, `>= 16`-char GitHub webhook secrets, non-`:memory:` storage, strong non-placeholder PostgreSQL passwords, and disabled OpenAPI docs (`AGENTVCS_DISABLE_DOCS=true`) when `AGENTVCS_ENV=production`; `SlidingWindowRateLimiter` provides bounded per-client throttling (`429` + `Retry-After`) while keeping `/healthz` and `/readyz` unthrottled.
- **No Built-In Multi-Node Distributed Rate Limiter:** The in-process sliding-window rate limiter applies per ASGI process; multi-replica deployments should also enforce rate limits at the reverse proxy (`caddy` / WAF).
