# Phase 13 Security & Failure Testing Results

Verified across `demo/phase13_acceptance.py` and `tests/test_phase13_validation.py` on isolated temporary infrastructure:

| Scenario | Expected Behavior | Observed Result |
| --- | --- | --- |
| Agent process crashes / lease expires (`lease_expired`) | Stalled alert raised after timeout + grace; approved `release_to_ready` resets task without revoking valid file claims | `alerts_detected: 1`, `condition: "lease_expired"`, `recovered_status: "ready"`, `active_claims_preserved: 1` |
| Two agents claim same exclusive file | First agent granted; second agent rejected (`contested`) | `claim_conflicts_detected: 1` |
| Duplicate progress update (`idempotency_key`) | Safe deduplication inside `task_progress_events` | Duplicate retry accepted idempotently with 0 MCP errors |
| Cross-project outsider access | Outsider bearer token denied (`403`) | HTTP `403` |
| Agent impersonation attempt | Backend token submitting progress for QA `agent_id` denied (`403`) | HTTP `403` |
| Replay consumed approval | Re-submitting used `plan.execute` approval denied (`409`) | HTTP `409` |
| Disallowed validation command | `"rm -rf /"` blocked before subprocess spawn | `status: "blocked"` |
| Database unavailable (`/readyz` & REST) | `/readyz` returns `503 not_ready`; DB outage raises sanitized `503 Database temporarily unavailable` with no path/token leak | Verified both in `test_database_unavailability_returns_sanitized_503` and `phase13_acceptance` (`/readyz -> 503`) |
| Server restart mid-active orchestration | Stopping uvicorn cleanly & restarting against same SQLite DB preserves active plan, tasks, claims, and events | `server_restart_persistence_ok: true` |
| Secret leakage scan across logs | Zero plaintext bearer tokens in `agentvcs` JSON logs | `tokens_leaked_in_logs: []` |
