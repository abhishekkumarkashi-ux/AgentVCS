# Phase 11 Human Approval & Governance

Phase 11 enforces explicit administrator approvals (`approval_requests`) before launching execution plans or performing sensitive recovery, reassignment, schema, merge, or release operations.

## Approval Lifecycle

- **States:** `pending`, `approved`, `rejected`, `consumed`, `expired`.
- **Creation:** Triggered automatically by `create_execution_plan(..., request_approval=True)` (`action_type="plan.execute"`) or explicitly via `POST /orchestration/approvals`.
- **Decision:** Only administrators (`require_admin`) belonging to the project can approve or reject via `POST /orchestration/approvals/{approval_id}/decide`, recording `approver_id`, `decided_at`, and `decision_note`.

## Cryptographic Parameter Binding & Replay Prevention

Every `approval_requests` row stores:

- `action_type` (e.g., `plan.execute`, `task.recovery`, `task.reassign`, `git.merge`, `release.publish`)
- `resource_id` (target `plan_id`, `task_id`, or branch/artifact identifier)
- Canonical `parameters_json` and `parameters_sha256` digest.

When `_consume_approval_in_tx()` validates an approval inside an atomic transaction:

1. Verifies `project_id`, `action_type`, and `resource_id` match the requested operation (`ForbiddenError` on mismatch).
2. Recomputes the canonical SHA-256 digest of supplied parameters and verifies equality against `parameters_sha256` (`ForbiddenError` on parameter tampering).
3. Checks `expires_at > now` (automatically transitions overdue approvals to `expired` and raises `ConflictError`).
4. Uses an atomic single-use `UPDATE approval_requests SET status = 'consumed', consumed_at = ? WHERE id = ? AND status = 'approved'` compare-and-swap update so an approval can never be replayed.
