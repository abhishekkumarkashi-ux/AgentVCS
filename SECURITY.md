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
  - Strict CSP on `/dashboard`: `default-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'`.
  - Dashboard keeps bearer tokens in page memory only (never `localStorage`, URLs, or cookies).
  - Event/notice/dashboard payloads redact credential keys and URL userinfo (`sanitize_dashboard_value`).
  - `OSError` and unhandled exceptions do not leak internal filesystem paths or stack traces to HTTP callers.
- **Prompt-Injection Trust Boundary:** Situational briefs segregate project- and agent-authored prose into a labeled untrusted JSON block (`content_trust: "untrusted_project_text"`) with explicit `content_safety` metadata.
- **Container Hardening:** Non-root UID/GID `10001`, `chmod 700 /data`, `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges:true`, loopback binding by default.

## Audit Findings Summary (Phase 7)

- **Fixed in Phase 7:**
  - Added multi-token lifecycle (`human_tokens`), rotation, revocation, `auth_audit_events`, and trusted local `avcs admin recover-token`.
  - Added `AGENTVCS_DATABASE_PATH`/`AGENTVCS_DATABASE_URL` conflict diagnostics (`avcs db info`).
  - Eliminated `OSError` path disclosure on `/analysis` and `/intelligence/merge-forecasts`, added global unhandled 500 handler, added security headers + `/dashboard` CSP + `AGENTVCS_DISABLE_DOCS`, and applied credential sanitization on `/events`.
  - Hardened `Dockerfile` and `compose.yaml` (`read_only`, `cap_drop: ALL`, `no-new-privileges`, `/readyz` healthcheck).
- **Documented Medium/Operational Limitations (Not Claimed Resolved In-App):**
  - No built-in TLS termination or rate-limiting middleware: deploy behind a reverse proxy with TLS (or Tailscale) and network access controls for non-loopback use.
  - Self-reported CLI verification results (`/intelligence/verification`) are authenticated to the agent owner, not independently re-verified server-side.
  - GitHub Actions PR verification does not automatically map GitHub PR actors to separate AgentVCS human identities; fork PRs do not receive repository secrets.
  - No formal third-party penetration test or external dependency CVE scan was performed in this workspace.
