# Phase 9 Multi-Agent Security & Trust Boundary Review

Verified by `demo/phase9_experiments.py::run_recovery_and_security_suite()` and `tests/test_phase9_validation.py::test_phase9_failure_recovery_and_security_boundaries`.

## Verified Controls

1. **Separate Agent Identities & Tokens:** Backend, Frontend, and QA humans receive distinct human IDs and bearer tokens. Tokens are stored hashed in `human_tokens`.
2. **Non-Impersonation:** Attempting `POST /claims/{claim_id}/heartbeat` with another human's bearer token targeting `a1.id` is rejected (`403 Forbidden`).
3. **Project Isolation:** Querying `/ledger` for `proj2` with a token only authorized on `proj1` returns `403 Forbidden`.
4. **Authentication Required:** Unauthenticated `/ledger` requests fail closed (`401 Unauthorized`).
5. **No Token Exposure in Events/Config:** Serialized project events contain zero bearer token strings; `codex` `config.toml` passes variable names via `env_vars`, never token values.
6. **Prompt-Injection Isolation:** `POST /intelligence/brief` preserves `content_safety` warnings marking untrusted claim/decision/contract text.

## Accurate Enforcement Boundaries

- **Claims are coordination-layer locks, not OS filesystem sandboxes:** Holding or lacking an AgentVCS claim does not block local filesystem writes at the kernel level. Enforcement relies on compliant MCP clients checking/claiming before edits plus server/client **Git hooks (`pre-commit`, `avcs verify`)** blocking unowned committed changes.
- **Independent Penetration Testing Claim:** This review is an automated functional boundary verification and internal review, not an external penetration test.
