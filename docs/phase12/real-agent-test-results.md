# Phase 12 Real AI Coding Agent Test Results

## Client Compatibility & Execution Status

| Client | Binary / Config Status | Auth Status | MCP Discovery & Identity Binding | Multi-Agent Execution Status |
| --- | --- | --- | --- | --- |
| **OpenAI Codex CLI** (`0.177.0-alpha.2.1`) | Installed locally; `templates/mcp/codex.config.toml` & dynamic `CODEX_HOME` verified | Signed in (`Logged in using ChatGPT`) | **VERIFIED** (`stdio`, 38 tools, bound per-agent tokens) | **VERIFIED** (3 independent agent sessions across 5 sequential/parallel turns, all exited `0`) |
| **Claude Code** (`2.1.345`) | Binary installed locally; `templates/mcp/claude-code.mcp.json` valid JSON | Not signed in (`loggedIn: false`, `authMethod: none`) | Template syntax verified only | **UNVERIFIED** (interactive LLM collaboration skipped without Anthropic credentials) |
| **VS Code GitHub Copilot** | `templates/mcp/vscode-copilot.mcp.json` & `vscode-workspace.mcp.json` valid JSON | Interactive IDE GUI unavailable headlessly | Template syntax verified only | **UNVERIFIED** (requires interactive VS Code GUI session) |

## Codex CLI 3-Agent Observed Run (`demo/phase12_codex_validation.py`)

Command executed:
```powershell
.\.venv312\Scripts\python.exe -m demo.phase12_codex_validation --report ...
```

| Turn | Agent Label | Duration (s) | Return Code | Key Observed Actions |
| --- | --- | --- | --- | --- |
| 1 | `p12-backend` (Wave 1) | `61.214` | `0` | Discovered ready `data_models`, assigned task, claimed 5 backend paths (`c_4a57...`), updated `backend/database.py` & `backend/schemas.py`, sent `started` + `heartbeat`, passed `compileall`, held `backend/routes.py` claim |
| 2 | `p12-frontend` (Wave 1 parallel + conflict) | `51.987` | `0` | Verified `frontend_ui` gated; attempted `claim(['backend/routes.py'])` -> **rejected as contested**; worked Wave 1 `frontend_types` in parallel, updated `frontend/src/types/task.ts`, submitted review, released `task.ts` claim |
| 3 | `p12-backend` (Wave 2) | `91.007` | `0` | Assigned `backend_api`, implemented `priority` in `repository.py`, `routes.py`, `test_task_manager_api.py` (`pytest`: `2 passed`), ran `analyze_repository`, declared contract notice (`ct_ee0e...`) on `GET /api/tasks`, passed `task_manager_backend_tests`, released backend claim (`status: done`) |
| 4 | `p12-frontend` (Wave 3) | `100.167` | `0` | Read inbox notice & high contract-break orchestration risk, assigned `frontend_ui`, claimed 5 frontend files (`c_df03...`), updated `App.jsx`, `client.js`, `TaskForm.jsx`, `TaskList.jsx`, `client.test.mjs`, passed `npm test` (`5 passed`) & `npm run build`, released frontend claim |
| 5 | `p12-qa` (Wave 4) | `54.368` | `0` | Read ledger (`3 agents`, `61` -> `69` events) and orchestration risks (`9` checkpoints), verified backend (`2 passed`) and frontend (`5 passed`, `vite` build) with zero edits to backend/frontend implementation files, logged decision, passed allowlisted QA validation |

Note: Scripted baseline MCP tests (`tests/test_mcp_stdio.py`) and scripted Phase 11 demo (`demo/phase11_orchestration_demo.py`) remain tracked separately from these real LLM Codex sessions.
