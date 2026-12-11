# Phase 9 Failure Recovery Verification

Executed by `demo/phase9_experiments.py` (`run_conflict_experiments` and `run_recovery_and_security_suite`) and existing Phase 7/8 acceptance tests.

## Verified Recovery Scenarios

| Scenario | Verification Method | Result |
|---|---|---|
| Agent stops heartbeating / terminates holding lease | Advance lease clock past `expires_at`; competing agent submits `claim` | Lease marks `stale`, event `claim.stale` recorded, ownership transitions cleanly (`granted`) |
| API server restart | Instantiate fresh `create_app(db_path)` against persistent SQLite file | Projects, registered agents, active claims (`GET /ledger`), and events survive intact |
| MCP stdio session disconnect / restart | Separate sequential `codex exec` MCP turns reusing the same `AGENTVCS_TOKEN` + `AGENTVCS_AGENT_LABEL` | `POST /agents/session` rebinds deterministically; existing claims and inbox notices remain accessible |
| SQLite online backup & non-destructive restore | `create_sqlite_backup` -> `verify_sqlite_backup` -> `restore_sqlite_backup(..., force=False)` to new path | `integrity_check == "ok"`; restored instance serves original claim ID and ledger state |
| Docker container persistence | Isolated Docker Compose lifecycle (start, register project, restart, verify persistence, clean down `-v`) | Verified on Linux container deployment using isolated `-p` project name |
