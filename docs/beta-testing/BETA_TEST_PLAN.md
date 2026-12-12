# AgentVCS External Beta Test Plan

This test plan lets an independent beta tester verify AgentVCS `v0.1.0` end-to-end across clean installation, two-agent MCP integration, shared/conflicting claims, task orchestration, progress reporting, stalled-agent recovery, claim release, Git enforcement, REST API, and dashboard behavior.

Before starting, complete [GETTING_STARTED.md](GETTING_STARTED.md) using an **isolated temporary directory and database**.

---

## Test Tracks

1. **Track A — Reproducible Baseline Script:** Execute `demo/beta_scenario.py` (deterministic two-agent MCP stdio + REST + Dashboard + recovery scenario; or `python -m demo.beta_scenario --with-codex` if Codex CLI is configured).
2. **Track B — Manual Two-Agent Real AI Client Session:** Run Steps BT-01 through BT-10 below using two separate real AI coding agent sessions (e.g. Codex CLI, Claude Code, or VS Code Copilot) connected to the same AgentVCS project with **distinct human accounts and tokens**.

> Always keep scripted SDK results and real interactive LLM results separate when filling out [TEST_RESULTS_TEMPLATE.md](TEST_RESULTS_TEMPLATE.md).

---

## Manual Two-Agent Beta Test Scenarios (Track B)

### BT-01 — Clean Installation, Server Health & Identity Isolation
- **Setup:** Install `v0.1.0` in a clean Python 3.12 venv, run `avcs init`, start `uvicorn server.main:app`, and provision Agent A (`<TOKEN_A>`) and Agent B (`<TOKEN_B>`).
- **Verify:**
  - `GET /healthz` and `GET /readyz` return HTTP `200`.
  - `avcs mcp doctor` succeeds in both Agent A and Agent B shells.
  - A third non-member human token receives HTTP `403` on project endpoints (project isolation check).

### BT-02 — MCP Startup & Tool Discovery
- **Action:** Open Agent A and Agent B AI client sessions pointed at the isolated sandbox Git repository `<AGENTVCS_REPOSITORIES_ROOT>/<PROJECT_ID>`.
- **Verify:**
  - Both clients discover AgentVCS MCP tools (`38` tools in `v0.1.0`, including `get_brief`, `get_ledger`, `claim`, `check`, `declare_interface_change`, `inbox`, `release`, `assign_task`, `report_task_progress`, `submit_task_for_review`, `get_recovery_recommendations`).
  - Neither agent needs to supply `project_id` or `agent_id` in tool arguments (bound by server configuration at startup).

### BT-03 — Shared Claims (`mode="shared"`)
- **Action:**
  1. Agent A calls `claim(paths=["shared_notes.md"], mode="shared", intent="Read architecture notes")`.
  2. Agent B calls `claim(paths=["shared_notes.md"], mode="shared", intent="Read architecture notes from frontend")`.
- **Verify:**
  - Both calls return `ok: true` and `result.status == "granted"`.
  - `GET /claims?project_id=<PROJECT_ID>` and Dashboard **Claims Monitor** show both active shared claims concurrently.

### BT-04 — Exclusive Claims, Conflicting Edits & Git Enforcement
- **Action:**
  1. Agent A calls `claim(paths=["backend/api.py"], mode="exclusive", intent="Implement items endpoint")`.
  2. Agent B attempts `claim(paths=["backend/api.py"], mode="exclusive", intent="Conflicting edit")`.
  3. Agent B also tries calling `claim(paths=["backend"], mode="exclusive", intent="Directory prefix conflict")` *(parent-directory overlap check)*.
  4. On disk in the test repo, stage or leave an uncommitted change to `backend/api.py` under Agent B's credentials and run `avcs verify --mode working` (with `.avcs/config.yml` or env configured for Agent B).
- **Verify:**
  - Step 1 returns `status: "granted"`.
  - Steps 2 and 3 return `status: "contested"` via MCP (and HTTP `409` if called via raw REST) naming Agent A.
  - Step 4 exits non-zero reporting an active exclusive claim held by Agent A.

### BT-05 — Interface Change Declaration & Inbox Notices
- **Action:**
  1. **Contract rule check (idle agent):** Before Agent B holds any active claim, have Agent A declare a minor contract (`target="GET /api/version"`) and have Agent B check `inbox` and `get_ledger`.
  2. **Active-claim notice check:** Have Agent B claim `frontend_ui.js` (`mode="exclusive"`), then have Agent A call `declare_interface_change(target="GET /api/items", kind="route", before="[]", after="{items:[], total:0}", expected_impact="Frontend must read response.items", claim_id=<AGENT_A_CLAIM_ID>)`.
  3. Agent B calls `inbox(unread_only=false)`.
- **Verify:**
  - Step 1 confirms active-claim targeting: idle Agent B gets `0` `contract_change` notices in `inbox`, while `get_ledger()` still exposes `GET /api/version` under `contracts`.
  - Steps 2–3 confirm active-claim delivery: Agent B's `inbox` receives the `contract_change` notice referencing `GET /api/items`.

### BT-06 — Execution Plan, Dependency Gating & Task Assignment
- **Action:** Using the Dashboard (`/dashboard` Orchestration Center) or Admin REST token (`$env:AGENTVCS_TOKEN = <ADMIN_TOKEN>`):
  1. Create a two-task dependent plan via `POST /orchestration/plans` (`backend_task` -> `frontend_task`, `request_approval: true`).
  2. Approve the pending `approval_id` (`POST /orchestration/approvals/{approval_id}/decide` with `{"approved": true}`) and activate (`POST /orchestration/plans/{plan_id}/activate`).
  3. Inspect `ready_task_ids`, `task_key`, `assignable`, and `status` on the returned plan (and via `get_ready_tasks`).
  4. Have Agent B attempt `assign_task` on `frontend_task` (`assignable: false`) before `backend_task` finishes.
  5. Have Agent A assign the ready `backend_task` (`assign_task`).
- **Verify:**
  - On current `main` (post-`v0.1.0` ordering fix), `ready` Wave 0 tasks appear before `proposed` dependent tasks (`plan["tasks"][0]["status"] == "ready"` and `assignable: true`), and each task preserves `task_key`. *(If testing raw tagged `@v0.1.0` directly, always select via `get_ready_tasks` or `status == "ready"` rather than assuming `plan["tasks"][0]`.)*
  - Agent B's premature `assign_task` on `frontend_task` is rejected (`HTTP 409`: `task ... is in state 'proposed' and cannot be assigned; incomplete dependencies: ...`).
  - Agent A's `assign_task` succeeds (`status: "assigned"`).

### BT-07 — Progress Updates, Heartbeats & Idempotency
- **Action:**
  1. Agent A calls `report_task_progress(task_id=<BE_TASK_ID>, event_kind="started", summary="Implementing API", idempotency_key="beta-step-1")`.
  2. Agent A repeats the exact same `report_task_progress` call with `idempotency_key="beta-step-1"`.
  3. Agent A sends `report_task_progress(task_id=<BE_TASK_ID>, event_kind="heartbeat", summary="Still working", lease_seconds=600)`.
  4. Agent B attempts to report progress on Agent A's task (or spoof `agent_id` over REST).
- **Verify:**
  - Step 1 transitions task status to `in_progress`.
  - Step 2 returns the existing task without duplicating `progress_events` length.
  - Step 3 records a heartbeat without errors.
  - Step 4 fails with HTTP `403` (impersonation/ownership protection).

### BT-08 — Agent Recovery (Stalled Task Detection & Bound Recovery)
- **Action:**
  1. Inspect recovery alerts via MCP (`get_recovery_recommendations()`) or Admin REST (`GET /orchestration/recovery?project_id=<PROJECT_ID>&heartbeat_timeout_seconds=10&grace_period_seconds=0`) after waiting past `heartbeat_timeout_seconds` (without Agent A sending another heartbeat).
  2. As Admin (Dashboard or REST), create a bound recovery approval:
     `POST /orchestration/approvals` (`action_type: "task.recovery"`, `resource_id: <BE_TASK_ID>`, `parameters: {"task_id": "<BE_TASK_ID>", "action": "release_to_ready"}`).
  3. Approve it (`POST /orchestration/approvals/{approval_id}/decide` with `{"approved": true}`).
  4. Execute recovery (`POST /orchestration/tasks/{BE_TASK_ID}/recover` with `{"action": "release_to_ready", "approval_id": "<APPROVAL_ID>", "reason": "Simulated agent stall"}`).
  5. Attempt to replay the same `approval_id` on another request.
- **Verify:**
  - Recovery alert detects the stalled/inactive task (`stalled` / `grace_period` behavior).
  - After bound recovery executes, `backend_task` returns to `ready`, historical `progress_events` are preserved, and Agent A's active file claims remain intact (`release_to_ready` does **not** silently steal active claims).
  - Replaying the consumed `approval_id` is rejected (`HTTP 409`).

### BT-09 — Claim Release & Re-Acquisition
- **Action:**
  1. Agent A calls `release` on `backend/api.py` and `shared_notes.md` with handoff summaries.
  2. Agent B calls `release` on `frontend_ui.js` and `shared_notes.md`.
  3. Agent B claims `backend/api.py` (`mode="exclusive"`), then releases it cleanly.
- **Verify:**
  - Released claims transition to `done`.
  - Agent B can acquire `backend/api.py` after Agent A releases it.
  - `GET /claims?project_id=<PROJECT_ID>` ends with `0` active claims.

### BT-10 — Live Dashboard & REST API Verification
- **Action:** During Steps BT-03 through BT-09, keep `http://127.0.0.1:8000/dashboard` open in a browser and check REST API endpoints (`/dashboard/overview`, `/dashboard/activity`, `/events`, `/orchestration/plans`, `/metrics`, `/stream`).
- **Verify:**
  - Connection indicator turns `Connected` and SSE status updates without browser console errors.
  - Agent Monitor, Claims Monitor, Contract Changes, Collaboration Timeline, and Orchestration Center reflect real server state.
  - Stopping and restarting `uvicorn` preserves projects, agents, tasks, events, and active claims in SQLite.

---

## Cleanup

Stop `uvicorn` (`Ctrl+C`) and delete only your disposable test workspace directory (`$env:TEMP\agentvcs-beta` or `/tmp/agentvcs-beta`). Do not delete production databases or Docker volumes (`agentvcs_agentvcs-data`).
