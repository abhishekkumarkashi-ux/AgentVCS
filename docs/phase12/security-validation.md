# Phase 12 Security & Data Integrity Validation

Security and isolation properties were verified across `demo/phase12_experiments.py`, `tests/test_phase12_validation.py`, and the 3-agent Codex session logs.

## Verified Security Controls

| Control | Check Performed | Observed Result |
| --- | --- | --- |
| Authentication | `GET /orchestration/plans?project_id=...` without bearer token | `401 Unauthorized` |
| Cross-Project Isolation | Outsider human queries `GET /orchestration/plans` & `GET /dashboard/overview` on protected project | `403 Forbidden` |
| Governance Role Enforcement | Non-admin project member attempts `POST /orchestration/approvals/{id}/decide` | `403 Forbidden` |
| Agent Identity Binding | Human B submits `POST /orchestration/tasks/{id}/progress` spoofing `agent_a` | `403 Forbidden` |
| Secret Leakage Audit | Captured structured JSON logs across server + HTTP/MCP requests scanned for `admin_token`, `tok_a`, `tok_b`, `tok_out` | `0` tokens leaked (`tokens_leaked_in_logs: []`) |
| Validation Sandbox | Submitted `"rm -rf /; echo pwned"` and `"python -c 'print(1)'"` to `/validate` | Both blocked (`status: "blocked"`), zero shell/subprocess execution |
| Recovery History Integrity | Verified superseded `task_assignments`, `task_progress_events`, and active `claims` after `release_to_ready` and `task.reassign` | `1` superseded assignment preserved; valid file claim kept intact; progress log intact |
| Approval Binding & Replay | Verified expired approval (`+8d`) and single-use replay rejection | Expired transitions to `expired` (`409`); replay rejected (`409`) |
