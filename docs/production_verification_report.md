# AgentVCS Production Verification Report

**Verification date:** 2026-12-13
**Application:** Fly.io app `agentvcs`, region `iad`
**Purpose:** Record the verified production baseline for the production repair branch.

## Deployment and service

- The production image deployed was `agentvcs:deployment-01M9NWT28Q239YF9BAW2GT4ZAW`.
- The service listens on port `8080`; `fly.toml` routes HTTPS traffic to that port and checks `/readyz`.
- `/healthz`, `/readyz`, the dashboard, and its static JavaScript and stylesheet returned HTTP 200 after deployment and after restart. `/readyz` reported the database as healthy. `/docs` returned 404 in production.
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

## Repository verification

- Full repository pytest suite: **168 passed, 3 skipped**, with one Starlette deprecation warning (Python 3.12; 213.51 seconds).
- The Dockerfile, Fly configuration, and CI Docker port mapping were reviewed against the deployed port and readiness path. Docker image build and container smoke checks had passed during deployment verification.
- This report records production verification; it does not claim that every separate CI job (frontend, sample applications, PostgreSQL service, or benchmark) was run in this baseline pass.
- No production deployment or Git push was performed as part of this baseline preparation.

## Remaining operational risks

- The database and the verified backup are on the same volume. Loss or corruption of that volume could affect both; maintain and periodically verify a separate off-volume backup.
- The production service currently uses one 256 MB machine and one attached volume. Machine restart or deployment can temporarily interrupt service.
- The service is configured to stop when idle (`min_machines_running = 0`), which can add startup latency.
