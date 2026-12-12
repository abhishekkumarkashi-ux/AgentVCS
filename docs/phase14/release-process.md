# Phase 14 Release Engineering & Checklist

## Centralized Versioning & Packaging

- Single version source of truth: `server/version.py` (`__version__ = "0.1.0"`).
- `pyproject.toml` reads `version = {attr = "server.version.__version__"}` and packages:
  - `migrations/*.sql` (8 SQLite schema migrations `001`–`008`)
  - `migrations_postgres/*.sql` (2 PostgreSQL migrations `001_all.sql`, `002_phase11_orchestration.sql`)
  - `web/templates/*.html`, `web/static/*.css`, `web/static/*.js`
- Both `avcs --version` (`avcs 0.1.0`) and `avcs-mcp --version` (`avcs-mcp 0.1.0`) resolve dynamically from `server.version.__version__`.

## Local Artifact Build & Clean-Environment Verification

```powershell
python -m pip install -e ".[dev,postgres,release]"
python -m build
python -m twine check dist/*
```

Install built artifacts into an isolated virtual environment outside the repository and validate CLI, FastAPI `/readyz`, and packaged SQL migrations:

```powershell
python -m venv $env:TEMP\avcs-p14-wheel
& "$env:TEMP\avcs-p14-wheel\Scripts\python.exe" -m pip install dist\agentvcs-0.1.0-py3-none-any.whl
& "$env:TEMP\avcs-p14-wheel\Scripts\avcs.exe" --version
& "$env:TEMP\avcs-p14-wheel\Scripts\avcs-mcp.exe" --version
```

## GitHub Actions Workflows (Minimum Permissions)

All workflows restrict permissions to `contents: read` and never pass secrets to fork pull requests:

1. **`.github/workflows/tests.yml`:** Compiles all Python packages, checks `avcs --version` & `avcs-mcp --version`, validates templates and JS (`dashboard.js`, `phase12_dashboard_check.mjs`), runs Task Manager frontend `npm test` + `npm run build`, runs full pytest suites (`tests/`, `demo/sample_project`, `demo/phase9_task_manager/backend/tests`), runs benchmark smoke test, runs `postgres-verify` against a live PostgreSQL 16 service container, and builds/smoke-tests the Docker image checking both `/healthz` and `/readyz`.
2. **`.github/workflows/release.yml`:** Manual `workflow_dispatch` runner validating compilation, tests, wheel/sdist build, `twine check`, PostgreSQL & SQLite migrations inside the wheel, clean venv smoke checks (`avcs`, `avcs-mcp`, `/readyz`), `SHA256SUMS.txt`, Docker build, and artifact upload **without automatic external publishing**.
3. **`.github/workflows/agentvcs-verify.yml`:** Skips cleanly when hosted `AGENTVCS_SERVER_URL`, `AGENTVCS_PROJECT_ID`, and `AGENTVCS_TOKEN` are unset.

## Public Release Gates Remaining for Human Maintainer

- [ ] Select and commit an explicit open-source `LICENSE` file.
- [ ] Approve push/PR/merge into `main`.
- [ ] Tag `v0.1.0` and publish GitHub Release / PyPI package explicitly after review.
