# Phase 11 Stalled Task Detection & Recovery

The recovery coordinator (`get_recovery_recommendations` and `execute_recovery_action`) monitors in-flight work without discarding uncommitted state or stealing valid file claims.

## Monitored Stall Conditions

`GET /orchestration/recovery` evaluates active tasks (`assigned`, `in_progress`, `blocked`, `review`) against explicit timeout and grace thresholds:

- `lease_expired`: `lease_expires_at <= now`
- `heartbeat_timeout`: active work exceeds `heartbeat_timeout_seconds + grace_period_seconds` without a progress event or heartbeat
- `blocked_timeout`: task remained `blocked` longer than `heartbeat_timeout_seconds + grace_period_seconds`
- `review_stalled`: task stayed in `review` beyond `review_timeout_seconds + grace_period_seconds`
- `agent_unavailable`: assigned agent profile is marked `unavailable` or `offline`.

Short transient interruptions inside `grace_period_seconds` (default `60s`) produce zero stall alerts.

## Recovery Strategies & Safety Rules

`POST /orchestration/tasks/{task_id}/recover` supports:

1. `notify_agent` (non-destructive): sends a status-request notice directly to the assigned agent's inbox.
2. `mark_stalled` (non-destructive): emits `task.stalled` notice/audit entry and flags the task metadata for coordinator triage.
3. `release_to_ready` (approval-gated): returns an expired/stalled task to `ready` (`assigned_agent_id = NULL`) and supersedes the active assignment row. Requires a consumed `approval_requests` record with `action_type="task.recovery"`.
4. `reassign` (approval-gated): transitions the task directly to a designated `target_agent_id` after verifying the bound approval.

**File Claim Preservation:** Neither `release_to_ready` nor `reassign` revokes active file claims in `claims`; valid claims remain intact until released by their owner or expired naturally on their own lease schedule.
