# Contributing to AgentVCS

Thank you for contributing to AgentVCS.

## Prerequisites

- Python `3.12` (`>=3.12,<3.13`)
- Git `2.38+`
- Node.js `22+` (for validating `web/static/dashboard.js` syntax)
- Docker Engine & Docker Compose (for container tests)

## Development Setup

```powershell
git clone https://github.com/abhishekkumarkashi-ux/AgentVCS.git
cd AgentVCS
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev,release]"
```

## Working Guidelines

1. Create a feature branch from `main` (never force-push or rewrite shared history).
2. Keep the three core seams clean: storage (`server/storage/`), analysis (`server/analysis/`), and protocol adapters (`server/api/`, `cli/`, `agentvcs_mcp/`).
3. Respect the project non-goals in [AGENTVCS_PROJECT_BRIEF.md](AGENTVCS_PROJECT_BRIEF.md) — never store source code in SQLite or execute analyzed repository files.
4. Never commit bearer tokens, `.env` files, or `.db` database files.
5. Add tests for all behavioral changes and security fixes.

## Verification Checklist Before Opening a PR

```powershell
python -m pip check
python -m compileall -q server cli agentvcs_mcp web action demo tests
node --check web/static/dashboard.js
docker compose config -q
python -m pytest -v
python -m pytest -v demo/sample_project/tests
```

## Licensing Note

No `LICENSE` file has been published in this repository yet. Do not add third-party code with incompatible terms; repository maintainers should select and commit an explicit license before public package distribution.
