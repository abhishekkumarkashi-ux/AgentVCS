# AgentVCS Security Policy & Audit Summary

## Security Architecture

- **Authentication:** Random 32-byte `secrets.token_urlsafe(32)` bearer tokens. Only SHA-256 hashes and a non-secret 8-character prefix are stored in `human_tokens` (migrated cleanly from `humans.token_hash` in migration `007`). Plaintext tokens are returned **once** at creation/rotation/recovery and never stored or logged.
- **Authorization & Isolation:**
  - Administrator-only routes (`require_admin`): human provisioning (`POST /humans`, `GET /humans`), token lifecycle (`GET/POST /humans/{id}/tokens`, `POST /humans/{id}/tokens/rotate`, `POST /tokens/{id}/revoke`, `GET /auth/audit`), project creation, membership management, path protection, claim approval, and `/metrics`.
  - Project membership allowlist (`project_members`) enforced on all project reads, analysis, intelligence, SSE streams, and agent registration.
  - Agent ownership (`_require_agent`) binds every agent action to the authenticated human; callers cannot spoof another human's agent ID or supply an arbitrary ID in MCP tools.
- **Token Lifecycle & Recovery:**
  - Create additional tokens (`avcs token create`), rotate compromised/expired tokens atomically (`avcs token rotate`), or revoke individual tokens (`avcs token revoke`).
  - All creation, rotation, revocation, and recovery events are recorded in `auth_audit_events`.
  - **Lost administrator token recovery:** Performed strictly via trusted local CLI against the database (`avcs admin recover-token --confirm`, or `docker compose exec agentvcs avcs admin recover-token --confirm`). There is **no** unauthenticated HTTP reset endpoint and **no** hardcoded backdoor or default password.
- **Webhooks:** `POST /webhooks/github` verifies raw-body `X-Hub-Signature-256` with `hmac.compare_digest`, rejects bodies > 25 MiB and non-JSON payloads, validates canonical delivery UUIDs, validates repository-to-project mapping and PR base repo match, and deduplicates deliveries transactionally in `webhook_deliveries`.
- **Static Analysis & Git Safety:**
  - Python AST analysis (`server/analysis/python_ast.py`) never imports or executes target code, skips symlinks and build/venv directories, and enforces file-count (5,000), per-file (1 MB), and total-size (50 MB) limits.
  - `repository_checkout_path()` enforces strict project ID regex and prevents symlink/directory escapes outside `AGENTVCS_REPOSITORIES_ROOT`.
  - Git commands use `subprocess.run` with explicit argument arrays (`shell=False`), `--end-of-options`, and `GIT_TERMINAL_PROMPT=0`.
- **HTTP & Dashboard Hardening:**
  - Security headers on all responses: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, and `Cache-Control: no-store` on non-static routes.
  - Strict CSP on all dashboard pages including `/dashboard`: `default-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'`.
  - The dashboard sends a bearer token to `POST /dashboard/session` and clears the input after successful authentication. The browser stores only a random HttpOnly, SameSite=Strict session cookie and sends a separate per-session nonce in the `X-Dashboard-Session` header. Use HTTPS in deployment so the server sets Secure. Configure trusted proxy forwarding for the correct HTTPS scheme.
  - Browser sessions expire after one hour. The process keeps up to 1,024 entries with token IDs and rechecks revocation and privileges. Browser access is limited to the registered routes in `server/api/dashboard.py`. Sign-out invalidates the shared browser session, including other tabs.
  - Event/notice/dashboard payloads redact credential keys and URL userinfo (`sanitize_dashboard_value`).
  - `OSError` and unhandled exceptions do not leak internal filesystem paths or stack traces to HTTP callers.
- **Prompt-Injection Trust Boundary:** Situational briefs segregate project- and agent-authored prose into a labeled untrusted JSON block (`content_trust: "untrusted_project_text"`) with explicit `content_safety` metadata.
- **Container Hardening:** Non-root UID/GID `10001`, `chmod 700 /data`, `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges:true`, loopback binding by default.

## Audit Findings Summary (Phases 7–8)

- **Fixed in Phase 7:**
  - Added multi-token lifecycle (`human_tokens`), rotation, revocation, `auth_audit_events`, and trusted local `avcs admin recover-token`.
  - Added `AGENTVCS_DATABASE_PATH`/`AGENTVCS_DATABASE_URL` conflict diagnostics (`avcs db info`).
  - Eliminated `OSError` path disclosure on `/analysis` and `/intelligence/merge-forecasts`, added global unhandled 500 handler, added security headers + `/dashboard` CSP + `AGENTVCS_DISABLE_DOCS`, and applied credential sanitization on `/events`.
  - Hardened `Dockerfile` and `compose.yaml` (`read_only`, `cap_drop: ALL`, `no-new-privileges`, `/readyz` healthcheck).
- **Phase 8 Security Review Findings:**

| ID | Severity | Component | Reproduction & Impact | Recommended Fix | Status | Test Evidence |
|---|---|---|---|---|---|---|
| `P8-S01` | Low/Medium | `agentvcs_mcp/config.py` (`MCPSettings.validate_server_url`) | Passing `AGENTVCS_SERVER_URL=https://user:secret@host` bypassed URL credential rejection and appeared in MCP diagnostic metadata. | Parse with `urlsplit` and reject URLs missing hostname or containing embedded username/password. | **Fixed** | `tests/test_security_hardening.py::test_mcp_config_rejects_embedded_credentials_in_server_url` |
| `P8-S02` | Medium | `server/storage/sqlite_repo.py` (`SQLiteRepository.initialize`) | On POSIX hosts, newly created SQLite files inherited process umask (`0o644`), potentially exposing metadata/token hashes to local host users. | Restrict owner-owned SQLite DB files to `0o600` on POSIX (`os.name == "posix"`). | **Fixed** | `tests/test_security_hardening.py::test_sqlite_db_file_permissions_restricted_on_posix` (verified on Linux container) |
| `P8-S03` | Low | `server/storage/backup.py` on Windows | `os.chmod(..., 0o600)` does not restrict Windows NTFS ACLs the way `icacls` does. | Store backups in an operator-restricted directory on Windows; use `0o600` on POSIX. | **Documented** | Manual verification + `BACKUP_RESTORE.md` |
| `P8-S04` | Info/Op | `server/main.py` CORS & TLS | No `CORSMiddleware` is installed (same-origin browser default). No built-in TLS termination or HTTP rate limiting. | Place TLS, reverse-proxy auth boundary, and rate limiting in front of non-loopback deployments. | **Documented** | `DEPLOYMENT.md` & `SECURITY.md` |

- **Phase 14 Security Review & Dependency Scan:** See [`docs/phase14/security-audit.md`](docs/phase14/security-audit.md) for `P14-S01` through `P14-S05` (PostgreSQL `/readyz` compatibility, fast-fail `5.0`s pool timeout + sanitized `503` handler, wheel packaging of `migrations_postgres/*.sql`, backup/restore symlink rejection, and ASGI `lifespan` repository close), plus `pip-audit` across frozen third-party runtime dependencies (**No known vulnerabilities found**).
- **Documented Medium/Operational Limitations (Not Claimed Resolved In-App):**
  - No built-in TLS termination or rate-limiting middleware: deploy behind a reverse proxy with TLS (or Tailscale) and network access controls for non-loopback use.
  - Self-reported CLI verification results (`/intelligence/verification`) are authenticated to the agent owner, not independently re-verified server-side.
  - GitHub Actions PR verification does not automatically map GitHub PR actors to separate AgentVCS human identities; fork PRs do not receive repository secrets.
  - This internal security review and `pip-audit` check are **not** an independent third-party penetration test.
