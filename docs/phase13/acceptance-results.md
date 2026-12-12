# Phase 13 Clean Installation & Reproducible Acceptance Results

## 1. Clean Virtual Environment First-Time Installation

Verified inside a freshly created Python 3.12 virtual environment installed with `pip install .` (isolated temporary DB, zero dependency on repository root `agentvcs.db`):

1. `avcs init --project-name clean-install-demo --human-name LeadAdmin --database <temp_db>` initialized SQLite WAL (`journal_mode: "wal"`, `migration_count: 8`) and issued the bootstrap admin token once.
2. Started live `uvicorn` server on a free loopback port.
3. Verified `avcs login`, `avcs human create` (separate developer account), `avcs project add-member`, `avcs agent register`, `avcs db info`, and `avcs doctor --strict` (`doctor_ok: true`, HTTP `/readyz` `200`, authenticated MCP session bound to registered agent).
4. Verified both installed console scripts (`avcs --version` -> `avcs 0.1.0`, `avcs-mcp --version` -> `avcs-mcp 0.1.0`), then removed the temporary directory and virtual environment.

## 2. Reproducible End-to-End Acceptance Suite (`demo/phase13_acceptance.py`)

Command:

```powershell
python -m demo.phase13_acceptance
```

Recorded summary (`execution_mode: "deterministic_acceptance_with_real_mcp_stdio"`):

- `installation_success`: `true`
- `server_readiness_ok`: `true` (`db_diagnostics`: `configuration_conflict: false`, `journal_mode: "wal"`, `migration_count: 8`)
- `connected_agents`: `3` (`p13-backend`, `p13-frontend`, `p13-qa` over 3 concurrent `agentvcs_mcp.server` stdio subprocesses)
- `tasks_created`: `5`, `tasks_completed`: `5`, `parallel_execution_waves`: `4`
- `claim_conflicts_detected`: `1` (exclusive contention on `backend/routes.py`), `mcp_errors`: `[]`
- `server_restart_persistence_ok`: `true` (mid-plan uvicorn stop & restart over same SQLite DB preserved project, active plan, claims, and ledger)
- `recovery_events`: `alerts_detected: 1` (`condition: "lease_expired"`), `recovered_status: "ready"`, `active_claims_preserved: 1`
- `validation_results`: `passed: true` (`task_manager_backend_tests`: 2 passed, `frontend_test`: 4 passed / 0 failed, `frontend_build`: `vite build` 37 modules exit 0)
- `security_and_failure_checks`:
  - `outsider_cross_project_status`: `403`
  - `impersonation_status`: `403`
  - `disallowed_command_status`: `"blocked"`
  - `approval_replay_status`: `409`
  - `db_unavailable_readyz_status`: `503`
  - `tokens_leaked_in_logs`: `[]`
- `metrics_snapshot`: `api_requests_total: 29`, `mcp_requests_total: 18`, `active_claims: 0`
- `total_events_recorded`: `68`, `final_project_status`: `"completed"`
