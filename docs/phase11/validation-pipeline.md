# Phase 11 Sandboxed Automated Validation Pipeline

`server/orchestration/validation.py` runs allowlisted project verification checks when agents run validation (`POST /orchestration/tasks/{task_id}/validate`) or submit work for review (`POST /orchestration/tasks/{task_id}/submit-review`).

## Built-In Validation Profiles

Arbitrary shell commands are rejected. Only explicitly named profiles in `default_validation_profiles()` (or server-configured profile registries) can run:

- `compileall` — `python -m compileall -q .` (30s timeout)
- `pytest_unit` — `python -m pytest -q` (60s timeout)
- `task_manager_backend_tests` — `python -m pytest -q` inside `backend/tests` (60s timeout)
- `dashboard_js_check` — `node --check web/static/dashboard.js` (20s timeout)
- `frontend_test` — `npm test` inside `frontend` (60s timeout)
- `frontend_build` — `npm run build` inside `frontend` (90s timeout)

Unrecognized or injected command names (for example `"rm -rf /; echo pwned"`) immediately return `status="blocked"` without spawning a subprocess.

## Sandbox Controls

- `shell=False` direct argument execution with no shell metacharacter expansion.
- Working directory containment checks (`subdir` resolved inside `checkout_root` so path traversal outside the checkout is blocked).
- Minimal environment forwarding omitting `AGENTVCS_TOKEN` and `AGENTVCS_DATABASE_URL` secrets.
- Bounded output capture (`MAX_OUTPUT_CHARS = 8000`) with regex redaction (`Bearer ...`, `token=...`, `password=...`, `secret=...`, `api_key=...`) replaced by `[REDACTED]`.
- Execution telemetry (command, status, exit code, duration, redacted excerpt) is recorded in `validation_runs`.
