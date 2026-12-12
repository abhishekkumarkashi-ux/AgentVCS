# Phase 14 Production Release Final Validation Report

## Summary

Phase 14 prepares AgentVCS `0.1.0` for public release engineering on branch `phase-14-production-release` (branched from `phase-13-live-product-deployment` at `f8c63d5`).

## Key Engineering Improvements

- Fixed PostgreSQL readiness probing in `server/observability.py` (`check_readiness`) using `to_regclass('public.schema_migrations')`.
- Added configurable fast-fail PostgreSQL connection pool timeouts (`AGENTVCS_DB_POOL_TIMEOUT=5.0`s, min/max size) in `server/storage/postgres_repo.py` and ASGI `lifespan` repository cleanup in `server/main.py`.
- Added PostgreSQL read-only schema diagnostics in `server/config.py` and `avcs doctor` checks in `cli/main.py` without exposing DSN credentials.
- Added symlink rejection across SQLite online backup, verification, and restore operations in `server/storage/backup.py`.
- Fixed wheel packaging in `pyproject.toml` to bundle `migrations_postgres/*.sql`, updated `tests/test_release_packaging.py`, added `tests/test_phase14_release_hardening.py`, and enhanced `.github/workflows/tests.yml` and `.github/workflows/release.yml` with live PostgreSQL service verification, wheel content checks, and `/readyz` container smoke checks.

## Documentation Suite (`docs/phase14/`)

- [architecture.md](architecture.md)
- [security-audit.md](security-audit.md)
- [reliability-results.md](reliability-results.md)
- [deployment-guide.md](deployment-guide.md)
- [release-process.md](release-process.md)
- [performance-results.md](performance-results.md)
- [known-limitations.md](known-limitations.md)

## Release Gates Pending Owner Action

- Commit an explicit open-source `LICENSE` file.
- Approve branch push, PR, merge to `main`, release tag `v0.1.0`, and artifact publishing.
