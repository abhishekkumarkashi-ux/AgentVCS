# Phase 13 Live Product Deployment Architecture

Phase 13 hardens and validates first-time installation, team member onboarding, mid-plan server restart recovery, database outage resilience, and multi-agent operation on top of Phases 1–12.

## Deployment & Operational Additions

1. **Project Membership CLI (`cli/main.py`):**
   - `avcs project members --project-id <id>`: lists granted project members (`GET /projects/{id}/members`).
   - `avcs project add-member --project-id <id> --human-id <human_id>`: grants membership (`PUT /projects/{id}/members/{human_id}`) so multi-agent teams can onboard separate human accounts cleanly via CLI.
   - `avcs project remove-member --project-id <id> --human-id <human_id>`: revokes project access and invalidates active claims (`DELETE /projects/{id}/members/{human_id}`).
2. **Sanitized Database-Outage Handling (`server/main.py`):**
   - `unhandled_exception_handler` catches `sqlite3.Error`, `psycopg`, and `psycopg_pool` errors and returns HTTP `503 {"detail": "Database temporarily unavailable", "correlation_id": ...}` without leaking internal filesystem paths, SQL strings, DSNs, or tokens.
   - `/readyz` continues to probe connectivity and `schema_migrations`, returning `503 {"status": "not_ready", "database": "unavailable"|"uninitialized"}` when unavailable.
3. **End-to-End Acceptance Suite (`demo/phase13_acceptance.py` & `tests/test_phase13_validation.py`):**
   - Reproduces clean CLI onboarding, 3 simultaneous real MCP stdio sessions, exclusive claim conflict rejection, parallel wave execution, mid-plan server restart persistence, stalled recovery preserving active claims, allowlisted Task Manager validation, security checks, and database unavailability from a blank temporary environment.
