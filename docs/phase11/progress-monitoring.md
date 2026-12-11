# Phase 11 Progress Monitoring & Event Model

Phase 11 extends AgentVCS event logging and heartbeats with structured per-task telemetry in `task_progress_events` and `orchestration_events`.

## Supported Progress Events

Agents submit attributed updates via `POST /orchestration/tasks/{task_id}/progress` or MCP tool `report_task_progress`:

- `started` — moves an `assigned` or `blocked` task to `in_progress` and starts lease tracking.
- `progress_update` — records incremental milestone summaries and `files_modified`.
- `files_modified` / `claim_acquired` — logs claimed or edited workspace paths.
- `blocker_reported` — transitions an active task to `blocked` with `blocker_reason`.
- `blocker_cleared` — resumes a `blocked` task back to `in_progress`.
- `tests_executed` — attaches test execution telemetry (`tests_passed`).
- `heartbeat` — refreshes `last_heartbeat_at` and optionally extends `lease_expires_at` (`graceful liveness` without resetting `started_at`).
- `failed` — records execution failure with failure reason and transitions task to `failed`.

## Idempotency & Grace Periods

- **Idempotent retries:** Providing `idempotency_key` deduplicates retries deterministically via partial unique index `(task_id, idempotency_key) WHERE idempotency_key IS NOT NULL`.
- **Attribution enforcement:** Every progress report verifies that the acting `human_id` owns `agent_id` in the target project, blocking impersonation across agents (`403 Forbidden`).
- **Timeout & grace configuration:** Default thresholds (`DEFAULT_HEARTBEAT_STALL_SECONDS = 300`, `DEFAULT_REVIEW_STALL_SECONDS = 900`, `DEFAULT_RECONNECT_GRACE_SECONDS = 60`) prevent brief network disconnects from immediately flagging active agents as failed.
