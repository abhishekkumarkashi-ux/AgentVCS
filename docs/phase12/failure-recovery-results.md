# Phase 12 Failure & Recovery Experiment Results

All 10 fault-injection scenarios were executed reproducibly via `demo/phase12_experiments.py` against isolated SQLite WAL ledgers and verified by `tests/test_phase12_validation.py`.

| # | Scenario | Initial State | Action | Expected Result | Observed Result | Recovery Worked |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | Two agents claim same exclusive file | `backend/routes.py` unclaimed | Agent A claims exclusive; Agent B claims exclusive | Agent A `granted`; Agent B `contested` | Agent A=`granted`, Agent B=`contested` (`conflicts=1`), 1 claim in DB & dashboard | Yes |
| 2 | Agent disconnects during assigned task | `in_progress`, claim lease `3600s` | Advance clock +50s (within `60s+30s`) then +50s more (+100s) | `0` alerts at 50s; stall alert at 100s; file claim preserved | `alerts@50s=0`, `alerts@100s=['agent_stalled']`, 1 active claim preserved | Yes |
| 3 | Agent stops sending heartbeats | `assigned`, task lease `120s`, claim lease `3600s` | Advance +180s; approve & run `task.recovery` (`release_to_ready`) | Task returns to `ready`; valid file claim preserved | `status='ready'`, `active_claims=1` | Yes |
| 4 | Task becomes blocked | `in_progress` | Report `blocker_reported` then `blocker_cleared` | Transitions `blocked` -> `in_progress`; dashboard shows `task_blocked` | `blocked='blocked'`, `cleared='in_progress'`, 3 progress rows | Yes |
| 5 | Upstream dependency fails | Downstream `proposed` depending on upstream `up` | Upstream reports `failed`; attempt assign downstream | Downstream transitions to `blocked`; `assign_task` raises `ConflictError` | `down_status='blocked'`, `assign` rejected cleanly | Yes |
| 6 | Task requires reassignment | `assigned` to `agent_a` (high risk) | Try unapproved reassign; then approve `task.reassign` for `agent_b` | Unapproved fails; approved reassigns & supersedes old row | `unapproved_err=True`, `new_owner=agent_b`, `superseded_rows=1` | Yes |
| 7 | Approval is expired | Approved `plan.execute` (7-day TTL) | Advance clock +8 days past `expires_at` and activate | Rejected `ConflictError`; approval marked `expired` | Rejected with `approval '...' has expired`; status=`expired` | Yes |
| 8 | Approval is replayed | `plan.execute` consumed once | Re-submit `activate_execution_plan` with same `approval_id` | Rejected `ConflictError` (single-use consumption) | Rejected cleanly; plan remains `active` | Yes |
| 9 | Duplicate progress idempotency key | `assigned` task | Send `idempotency_key='dup-key-1'` twice | Deduplicated to 1 `task_progress_events` row | `progress_events_count=1` | Yes |
| 10 | Unapproved validation command | Active task | Submit `"rm -rf /; echo pwned"` & `"python -c 'print(1)'"` | Blocked before subprocess spawn | `passed=False`, both runs `status='blocked'` | Yes |
