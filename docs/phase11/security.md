# Phase 11 Security Review & Trust Boundaries

## Threat Controls Implemented & Verified

| Surface | Control | Verification Evidence |
| --- | --- | --- |
| Task & Plan Isolation | Every `/orchestration/...` route and service method verifies `project_id` membership (`403` for non-members, `401` unauthenticated) | `test_orchestration_security_isolation_impersonation_and_bounds` |
| Agent Identity Binding | `report_task_progress`, `submit_task_for_review`, and MCP write tools verify `human_id` owns target `agent_id` in the project (`403` on spoofing) | `test_orchestration_security_isolation_impersonation_and_bounds`, `tests/test_mcp_stdio.py` |
| Human Governance | `activate_execution_plan` and `decide_approval` enforce `require_admin`; non-admins receive `403` | `test_orchestration_security_isolation_impersonation_and_bounds` |
| Approval Tampering & Replay | `approval_requests` hashes canonical parameters (`parameters_sha256`), validates `action_type` + `resource_id` + `expires_at`, and consumes atomically via single-use CAS update | `test_stalled_recovery_approvals_binding_and_validation_security` |
| Assignment Race Conditions | `assign_task` enforces compare-and-swap SQL (`WHERE id = ? AND status = 'ready' AND assigned_agent_id IS NULL`) and rejects unauthorized overwrites (`ConflictError`) | 6-process spawn races in SQLite (`test_orchestration.py`) & live PostgreSQL 16 (`test_database_scalability.py`) |
| Command Injection & Secrets | Validation runs only allowlisted non-shell commands (`shell=False`), bounds `subdir` inside checkout, strips `AGENTVCS_TOKEN`/`AGENTVCS_DATABASE_URL`, and redacts output tokens | `test_orchestration_security_isolation_impersonation_and_bounds` |
| Progress Idempotency | Duplicate progress retries deduplicated by `(task_id, idempotency_key)` partial unique index | `test_plan_approval_scheduler_assignment_progress_and_review_lifecycle` |
| Plan Exhaustion Bounds | `ExecutionPlanCreate` limits `tasks` to max 50 items and validates acyclic graphs before insertion | `test_orchestration_security_isolation_impersonation_and_bounds`, `test_dag_cycle_detection_and_deterministic_goal_decomposition` |
| Dashboard XSS Protection | Zero `innerHTML` or `eval(`; strict `script-src 'self'` CSP header enforced | `test_dashboard_serves_orchestration_center_with_csp` |

## Residual Limitations

- **OS Filesystem Enforcement:** Task assignments and file claims remain advisory/ledger-enforced (plus optional Git hooks/CI verification); they do not sandbox local editor processes at the kernel level.
- **No External Penetration Test:** Security validation reflects internal review and automated regression testing, not an independent third-party penetration test.
- **SQLite Multi-Host Concurrency:** Multi-host distributed deployment requires the optional PostgreSQL backend (`postgresql://...`) rather than shared network storage SQLite files.
