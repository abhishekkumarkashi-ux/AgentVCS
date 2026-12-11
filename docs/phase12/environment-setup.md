# Phase 12 Isolated Validation Environment Setup

Every Phase 12 experiment ran exclusively against disposable temporary SQLite databases and temporary git clones so neither `agentvcs.db` nor `demo/phase9_task_manager/` was altered.

## Isolation Controls

1. **Temporary SQLite Databases:** Created per run inside `tempfile.mkdtemp(prefix="agentvcs_p12_*")` / `tempfile.TemporaryDirectory(prefix="avcs-p12-*")` and cleaned up inside `finally` blocks.
2. **Temporary Task Manager Repository Clones:** `_copy_task_manager()` copies `demo/phase9_task_manager/` (excluding `.db`, `dist/`, `__pycache__/`, `.pytest_cache/`, and `node_modules/`), links `frontend/node_modules` read-only via Windows directory junction (`mklink /J`) or POSIX symlink, and runs `git init -b main` cleanly inside `repos_root/<project_id>`.
3. **Ephemeral Server Binding:** Live FastAPI + uvicorn servers bind only to `127.0.0.1:<free_port>` with `AGENTVCS_REPOSITORIES_ROOT` scoped to the temporary `repos_root`.
4. **Per-Agent Codex Isolation:** Each Codex agent (`p12-backend`, `p12-frontend`, `p12-qa`) uses an isolated `CODEX_HOME` directory containing its generated `config.toml` referencing environment variables (`AGENTVCS_TOKEN`, `AGENTVCS_SERVER_URL`, `AGENTVCS_PROJECT_ID`, `AGENTVCS_TOOL`, `AGENTVCS_AGENT_LABEL`) without hardcoding bearer tokens.

## Environment Versions Verified

- **OS & Python:** Windows 11 (`Python 3.12.10`) and Linux Docker container (`python:3.12-slim`)
- **Node.js / Frontend:** Node `v24.12.0`
- **Codex CLI:** `codex-cli 0.177.0-alpha.2.1` (`Logged in using ChatGPT`)
- **Claude Code:** `2.1.345 (Claude Code)` (`loggedIn: false` — external auth absent)
- **Chromium CDP:** `ms-playwright\chromium-1248\chrome-win64\chrome.exe`
