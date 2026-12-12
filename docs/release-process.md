# Release Process & Candidate Checklist

## Versioning

AgentVCS uses Semantic Versioning (`MAJOR.MINOR.PATCH`) managed centrally in `server/version.py` (`__version__`). `pyproject.toml`, `server/main.py`, `avcs --version`, and `avcs-mcp --version` all read from this single attribute.

## Build & Validate Artifacts Locally

```powershell
python -m pip install -e ".[dev,release]"
python -m build
twine check dist/*
```

Test clean wheel installation in an isolated virtual environment outside the repository:

```powershell
python -m venv $env:TEMP\avcs-wheel-test
& "$env:TEMP\avcs-wheel-test\Scripts\python.exe" -m pip install dist\agentvcs-0.1.0-py3-none-any.whl
Push-Location $env:TEMP
& "$env:TEMP\avcs-wheel-test\Scripts\avcs.exe" --version
& "$env:TEMP\avcs-wheel-test\Scripts\avcs-mcp.exe" --version
& "$env:TEMP\avcs-wheel-test\Scripts\avcs.exe" db info --database $env:TEMP\wheel-smoke.db
Pop-Location
```

*(Note: `dist/` is gitignored and must not be committed.)*

## CI Release Candidate Workflow

Trigger `.github/workflows/release.yml` manually via GitHub Actions `workflow_dispatch`. It compiles assets, validates dashboard JS and Docker Compose, runs all tests, builds sdist/wheel, runs `twine check`, tests clean wheel installation in a fresh venv, builds the Docker image, and uploads `dist/` + `SHA256SUMS.txt` as workflow artifacts without publishing externally.

## Pre-Release Checklist

- [x] `server/version.py`, `pyproject.toml`, `avcs --version`, `avcs-mcp --version`, `CHANGELOG.md`, and `RELEASE_NOTES.md` match (`0.1.0`).
- [x] `pyproject.toml` wheel `package-data` includes both SQLite `migrations/*.sql` and PostgreSQL `migrations_postgres/*.sql`.
- [x] Full root test suite, PostgreSQL integration tests, `demo/sample_project`, and `demo/phase9_task_manager` tests/build pass on Windows and Linux Python 3.12.
- [x] `python -m build` and `twine check dist/*` pass; clean wheel installation verified.
- [x] `docker build`, `/healthz`, `/readyz`, persistence across restart, and online backup verified.
- [x] `pip check`, `SECURITY.md`, `CONTRIBUTING.md`, `README.md`, and `docs/phase14/` are up to date.
- [ ] **Human approval gate:** Add a `LICENSE` file chosen by the repository owner before publishing publicly.
- [ ] **Human approval gate:** Merge approved release branch to `main`, create annotated Git tag `v0.1.0`, and publish GitHub Release / PyPI package only after explicit maintainer approval.
