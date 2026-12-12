# Phase 13 — Live Product Deployment & Real-World Usage Results

## Deliverables Implemented

1. **CLI Project Membership Management (`cli/main.py`):**
   - Added `avcs project members`, `avcs project add-member`, and `avcs project remove-member` so multi-agent setups can onboard separate human accounts cleanly from the CLI without direct REST calls.
2. **Database Outage Sanitization (`server/main.py`):**
   - Extended `unhandled_exception_handler` to map `sqlite3.Error`, `psycopg`, and `psycopg_pool` exceptions to HTTP `503 {"detail": "Database temporarily unavailable", "correlation_id": ...}` without exposing file paths, DSNs, SQL statements, or bearer tokens.
3. **Reproducible Acceptance Suite & Tests (`demo/phase13_acceptance.py`, `tests/test_phase13_validation.py`):**
   - End-to-end automated acceptance covering clean onboarding CLI (`avcs init`, `login`, `human create`, `project add-member`, `project members`, `doctor --strict`), 3 real concurrent MCP stdio sessions, Wave 1 parallel execution, exclusive claim conflict rejection, mid-plan server restart recovery, stalled lease recovery preserving active claims, allowlisted Task Manager validation, security boundary checks, and database unavailability resilience.
4. **Developer Onboarding & Operational Docs (`docs/phase13/`, `README.md`, `docs/installation.md`, `MCP_SETUP.md`, `TROUBLESHOOTING.md`):**
   - Added Windows PowerShell and Linux first-time setup guides, multi-agent coordination runbooks, real-agent vs deterministic test transparency, dashboard verification summary, and security/operational limitations.

## Index

- [architecture.md](architecture.md)
- [first-time-setup.md](first-time-setup.md)
- [multi-agent-usage.md](multi-agent-usage.md)
- [real-agent-results.md](real-agent-results.md)
- [dashboard-verification.md](dashboard-verification.md)
- [failure-security-results.md](failure-security-results.md)
- [acceptance-results.md](acceptance-results.md)

## Known Security & Operational Limitations

1. **Advisory File Coordination Outside Git:** Claims and MCP checks prevent cooperating agents from stepping on each other and Git hooks verify staged/pushed paths, but AgentVCS cannot block an external process that edits arbitrary filesystem paths without calling AgentVCS or triggering Git hooks.
2. **Single-Node SQLite vs Multi-Instance PostgreSQL:** Default SQLite WAL targets single-host deployments; horizontal multi-process/multi-instance deployments require PostgreSQL (`AGENTVCS_DATABASE_URL`) with transactional advisory locks.
3. **Client Coverage Boundaries:** OpenAI Codex CLI (`codex-cli 0.177.0-alpha.2.1`) executed live 3-agent interactive MCP sessions; Claude Code (`2.1.345`) remains unverified locally due to `loggedIn: false`, and VS Code Copilot GUI remains unverified headlessly.
4. **No Repository LICENSE File:** No `LICENSE` file is included pending explicit repository-owner approval.
