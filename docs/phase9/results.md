# Phase 9 Validation Results

## 1. Executive Summary

AgentVCS Phase 9 validated real-world multi-agent collaboration over a Team Task Manager application (`demo/phase9_task_manager/`) on both Windows (Python 3.12.10) and Linux (`python:3.12-slim`), including three independent real OpenAI Codex CLI (`codex-cli 0.176.0-alpha.10`) MCP sessions collaborating across backend, frontend, and QA roles.

## 2. Live Real AI Agent Execution (`demo.phase9_codex_collab`)

- **Client & Transport:** `codex-cli 0.176.0-alpha.10` over MCP stdio (`python -m agentvcs_mcp.server`)
- **Total Duration (5 interleaved turns):** `~353.32s` total turn execution (`118.739s` Backend Turn 1, `32.749s` Frontend Turn 1, `42.682s` Backend Turn 2, `104.914s` Frontend Turn 2, `54.235s` QA Turn 1)
- **Identities:** 3 distinct human accounts & tokens (`p9-backend`, `p9-frontend`, `p9-qa`); `active_claims_after: 0`
- **Authoritative Server Event Ledger (`20` events):**
  `project.created`, `project.member_added` (x3), `agent.session` (Backend), `claim.created`, `agent.session` (Frontend), `claim.contested` (`409` on `backend/routes.py`), `claim.created` (frontend files), `agent.session` (Backend), `analysis.completed` (`143` nodes, `257` edges), `contract.declared` (`GET /api/tasks` priority field & query filter), `notice.created`, `claim.released` (Backend), `agent.session` (Frontend), `notice.read`, `claim.released` (Frontend), `agent.session` (QA), `decision.logged` (`Phase 9 Task Priority Integration Verified`).
- **Outcome in Isolated Git Working Tree:** Modified `backend/database.py`, `backend/schemas.py`, `backend/repository.py`, `backend/routes.py`, `backend/tests/test_task_manager_api.py`, `frontend/src/api/client.js`, `frontend/src/components/TaskForm.jsx`, `frontend/src/components/TaskList.jsx`, `frontend/src/App.jsx`, `frontend/tests/client.test.mjs`; backend `2 passed`, frontend `4 passed`, `vite build` transformed `35` modules.

## 3. AI Client Verification Matrix

| Client | Configuration | Transport | Real Execution Status |
|---|---|---|---|
| OpenAI Codex CLI (`0.176.0-alpha.10`) | Isolated `CODEX_HOME/config.toml` + `env_vars` | MCP stdio | **Verified live (3 independent identities, 5 turns, 20 ledger events)** |
| Claude Code (`2.1.341`) | `templates/mcp/claude.mcp.json` pattern | MCP stdio | **Unverified live** (`claude auth status` reports `loggedIn: false`, `authMethod: none`) |
| VS Code GitHub Copilot | `templates/mcp/vscode.mcp.json` pattern | MCP stdio | **Unverified live** (no authenticated interactive GUI Copilot chat session in test environment) |

## 4. Automated Test & Infrastructure Summary

| Check | Platform | Result |
|---|---|---|
| `python -m pytest -q` (root suite incl. `tests/test_phase9_validation.py`) | Windows Python 3.12.10 | **124 passed** |
| `python -m pytest demo/sample_project -q` | Windows Python 3.12.10 | **4 passed** |
| `python -m pytest demo/phase9_task_manager/backend/tests -q` | Windows Python 3.12.10 | **2 passed** |
| `npm test` & `vite build` (`demo/phase9_task_manager/frontend`) | Windows Node v24.12.0 | **3 passed**, Vite built (`35 modules`) |
| `python -m pytest -o addopts="" -q` (incl. live JS/FastAPI/Vite E2E test) | Linux `python:3.12-slim` container | **124 passed** |
| `python -m pytest -q demo/sample_project` | Linux `python:3.12-slim` container | **4 passed** |
| `python -m pytest -q demo/phase9_task_manager/backend/tests` | Linux `python:3.12-slim` container | **2 passed** |
| Hardened Docker build + `/readyz` + `avcs init` + container restart persistence | Docker Desktop Linux | **Verified** (`docker-p9-persist` survived `docker restart`) |
| `python -m compileall` & `node --check web/static/dashboard.js` | Windows & Linux | **Passed** |
| Hosted GitHub Actions (`tests.yml`) | `ubuntu-latest` | **Updated in branch (`npm ci` + Task Manager test step added); pending push approval** |

## 5. Known Limitations Documented in Phase 9

1. **Python-only static AST analysis:** `AnalysisService` detects `backend/schemas.py` -> `backend/routes.py` / `repository.py` / `auth.py` / `app.py` / `test_task_manager_api.py`, but does not detect JavaScript/JSX frontend consumers (`frontend/src/api/client.js`). Cross-tier route notifications rely on declaring API-route targets (`GET /api/tasks`).
2. **Resolved during Phase 9 final validation — directory overlap without trailing slash:** `paths_overlap` and `normalize_path` now ensure both `backend` and `backend/` consistently overlap child files (`backend/routes.py`) across Windows and POSIX separators, while distinguishing existing directories from regular files when repository root context is provided.
3. **Single-node SQLite coordination:** Reliable up to 16 concurrent threads in benchmark (`0.0` error rate), not multi-host horizontally scalable.
4. **External interactive clients:** Claude Code live LLM session and VS Code Copilot GUI chat remain unverified due to absent credentials/GUI.
