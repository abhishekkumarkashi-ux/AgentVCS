# AgentVCS Production Verification Report

**Verification date:** 2026-12-13
**Application:** Fly.io app `agentvcs`, region `iad`
**Purpose:** Record the verified production baseline for the production repair branch and the public-readiness release.

## Deployment and service

- The production image before the public-readiness deployment was `agentvcs:deployment-01M9NWT28Q239YF9BAW2GT4ZAW` (release v3). The public-readiness deployment completed as release v4 with image `registry.fly.io/agentvcs:deployment-01M9P2P89Z1YN2XMXSZ73G788M`.
- The service listens on port `8080`; `fly.toml` routes HTTPS traffic to that port and checks `/readyz`.
- Immediately after release v4, `/healthz`, `/readyz`, and `/dashboard` returned HTTP 200; `/` returned HTTP 302 with `Location: /dashboard`. The machine status showed machine `8745410b607128` started and healthy (1/1), with the existing volume attached. The static asset and readiness-body follow-up could not be confirmed in this session.
- A later direct probe from this workspace could not establish a connection to `agentvcs.fly.dev`. The latest read-only Fly status query shows app status `suspended` and machine `8745410b607128` stopped under the configured auto-stop policy; its health-check warning says the machine has not started. The encrypted volume remains attached. Current endpoint reachability is therefore not verified while the machine is stopped. Do not treat the immediate post-deployment checks as a current availability check. `/docs` returned 404 in the earlier production verification.
- Missing or invalid authentication returned HTTP 401 as expected.
- The user confirmed CLI login, administrator listing, dashboard authentication, and live updates after deployment and restart.

## Persistent database and restart check

- SQLite database: `/data/agentvcs.db`.
- Fly volume: `vol_49q08llko7nky65v`, mounted at `/data` on machine `8745410b607128` in app `agentvcs`.
- The machine was restarted. It returned to service with health and readiness checks passing, and the same volume remained attached.
- The administrator remained `h_663f93ae78a745b886c31357f34b17d1`; the project remained `p_5b7c2d958ecf4854a9e0b864ed68964c` (`agentvcs-production`). Read-only database checks confirmed both records after restart. The user confirmed CLI, dashboard, and live-update checks after restart.
- The database was present on the attached volume after restart. Migrations 001 through 008 were recorded; no migration or destructive database operation was pending during the restart test.

## Backup and recovery

- The pre-deployment SQLite backup at `/data/agentvcs-pre-deploy-20261213.db` passed SQLite integrity and foreign-key checks.
- The backup resides on the same attached Fly volume as the live database. It verifies backup-file integrity, but it is not an independent off-volume disaster-recovery copy.
- `avcs db info` reports the effective database target without creating a database or displaying secrets. `avcs admin recover-token --confirm` now requires an explicit `--database` target to prevent accidental recovery against a database selected through environment defaults.
- Before any future recovery, verify the target in the environment that can access the intended database and obtain separate authorization. Token recovery changes database state.

## Authentication and data checks

- CLI authentication as Administrator succeeded; `avcs human list` showed the administrator with `is_admin: true`.
- One active administrator token was reported during verification. Token material was not included in this report.
- Dashboard authentication and live updates succeeded after restart.

## Current branch verification

- Full repository pytest suite: **169 passed, 3 skipped, 0 failed** (Python 3.12; 193.30 seconds). One Starlette deprecation warning remains.
- CI Python verify steps passed: `pip check`, compile/import/config checks, and CLI version checks.
- Node 22 syntax checks passed. Frontend tests: **4 passed**; production build passed with Vite 6.4.6.
- Sample application tests: **4 passed**. Phase 9 Task Manager backend tests: **2 passed**.
- Benchmark smoke: **20 iterations, 2 warmups, 0 errors** (in-process only; not a production load test).
- PostgreSQL 16 integration/scalability CI suite: **15 passed**.
- Docker CI checks passed: both Compose configs validated, image built, the updated Caddyfile validated, and a disposable production-profile container returned health 200, readiness 200, root 302 to `/dashboard`, and dashboard 200.
- Current npm audit: **0 vulnerabilities** after updating the Task Manager frontend to Vite `^6.4.6` and `@vitejs/plugin-react` `^4.7.0`. Python `pip-audit` found no known vulnerabilities in installed third-party dependencies; the editable local `agentvcs` package is not a PyPI package and is not covered by that database query.
- Release v4 was deployed after approval. No database migration, reset, or data modification was performed as part of this deployment. The branch commit was pushed after approval; the pre-existing `v0.1.0` tag was not modified.

## Security and public-readiness findings

- Authentication uses high-entropy URL-safe bearer tokens stored as SHA-256 hashes; token creation displays plaintext once. Administrator recovery operates directly on an explicit local database path and does not expose an HTTP reset route.
- API handlers enforce authentication and project membership; MCP sessions bind the caller's identity and agent session. Error responses are generic, and structured request logs exclude authorization headers and exception text.
- Production configuration disables OpenAPI docs by default, rejects wildcard CORS, enables rate limiting, uses Fly HTTPS and readiness checks, and runs the container as UID/GID `10001` with a read-only root filesystem and dropped capabilities in Compose.
- **Medium availability risk:** production remains one 256 MB machine with `min_machines_running = 0`; cold starts, memory pressure, and deploy/restart downtime remain possible. The rate limiter is in-process and is not shared across multiple machines.
- **Medium recovery risk:** an off-volume backup process is now documented, but no new off-volume backup was produced. The verified backup remains on the production volume. Use encrypted, access-controlled storage; external-provider upload still requires explicit approval.
- **Low reproducibility risk:** Python dependencies use lower-bound ranges and the Docker base image uses the moving `python:3.12-slim` tag. A lock or constraints file and pinned base-image digest would make future rebuilds reproducible.
- **Public release blocker:** the repository's existing known-limitations note says there is no `LICENSE` file. The owner must choose a license before external redistribution; this review did not invent or add one.
- AgentVCS claims coordinate cooperating clients; they do not prevent uncooperative processes from writing files directly. The included two-agent MCP demo is scripted and human-supervised, not an unattended autonomous-agent benchmark.

The earlier baseline run at commit `4f19017` recorded **168 passed, 3 skipped**. During this hardening pass, an initial full-suite attempt also found a Linux/Windows `node_modules` mismatch and a non-reproducible Phase 13 review conflict. Platform-native frontend dependencies were restored; both affected tests passed individually, and the final complete suite passed.

## Public readiness hardening work

- The local application code now defines `GET /` as a fixed HTTP 302 redirect to `/dashboard`; a regression test checks the redirect, destination, dashboard, liveness, and readiness routes.
- This code change is included in production release v4. The post-deployment root probe returned 302 to `/dashboard`; a later probe from this workspace could not connect, so present reachability needs a fresh check from an environment with Fly access.
- The Fly SQLite backup command and off-volume download procedure are documented in `BACKUP_RESTORE.md`. No new production backup was created or copied off the volume during this work.
- Container port references in local Compose, production Compose, and Caddy have been aligned with the Docker image's port `8080`.

## Remaining operational risks

- The database and the verified backup are on the same volume. Loss or corruption of that volume could affect both; maintain and periodically verify a separate off-volume backup.
- The production service currently uses one 256 MB machine and one attached volume. Machine restart or deployment can temporarily interrupt service.
- The service is configured to stop when idle (`min_machines_running = 0`), which can add startup latency.
