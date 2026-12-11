# Phase 9 Multi-Agent Collaboration Workflow

`demo/phase9_codex_collab.py` orchestrates independent `codex exec` sessions over a disposable git clone of `demo/phase9_task_manager/` connected to a live isolated AgentVCS server.

## Five-Turn Interleaved Protocol

1. **Turn A1 (`p9-backend`, Backend token):** Calls `get_brief` and `get_ledger`, claims `backend/database.py`, `backend/schemas.py`, `backend/repository.py`, `backend/routes.py`, and `backend/tests/test_task_manager_api.py`, implements task `priority` (`low | medium | high`, default `medium`) and `?priority=` filtering, runs `pytest`, and holds the backend claim.
2. **Turn B1 (`p9-frontend`, Frontend token):** Calls `get_brief` and `get_ledger`, attempts `claim(["backend/routes.py"])` and receives a `409` conflict owned by `p9-backend`, then claims `frontend/src/api/client.js`, `TaskForm.jsx`, `TaskList.jsx`, `App.jsx`, and `frontend/tests/client.test.mjs` without editing files yet.
3. **Turn A2 (`p9-backend`):** Looks up active claim via `get_ledger`, refreshes Python AST graph via `analyze_repository`, declares interface change (`target="GET /api/tasks"`, `kind="route"`), and releases the backend claim.
4. **Turn B2 (`p9-frontend`):** Reads `inbox` notice from Agent A, updates frontend client/UI/tests for task `priority`, runs `npm test` and `npm run build`, and releases the frontend claim.
5. **Turn C1 (`p9-qa`, QA token):** Inspects `get_ledger` and `replay_events`, runs both backend `pytest` and frontend `npm test` + `npm run build`, and records a verification entry via `log_decision`.

## Reproducing the Run

```powershell
.\.venv312\Scripts\python.exe -m demo.phase9_codex_collab --report artifacts/codex_collab_report.json
```

Requirements:
- Signed-in Codex CLI (`codex login status` reports logged in).
- Isolated server starts on an ephemeral loopback port against a fresh temporary SQLite database and temporary git checkout, then tears down cleanly.
