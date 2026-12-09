# Decision Log

## 2026-12-09: Python runtime in this workspace

- Status: unresolved
- Decision: The project manifest targets only Python 3.12, as required by the fixed
  stack. This implementation was executed under Python 3.13.7 because 3.12 is absent.
- Evidence: No Python 3.12 interpreter is currently installed; Python 3.13.7 is
  available.
- Required follow-up: Run installation and the test suite under Python 3.12 before
  claiming strict target-runtime validation.

## 2026-12-09: Initial project state

- Status: accepted
- Decision: Phase 0 creates only project structure and documentation. The claim engine
  is deferred until explicit approval to begin Phase 1.
- Rationale: The six phases must proceed independently and must not be implemented
  simultaneously.

## 2026-12-09: Phase 1 bootstrap and CLI transport

- Status: accepted
- Decision: `avcs init` bootstraps the local SQLite database and creates the first
  administrator/project; all operational CLI commands call the REST API using
  `AGENTVCS_SERVER_URL` and `AGENTVCS_TOKEN`.
- Rationale: Agents on different machines must coordinate through one shared ledger.
  Storing the token hash in SQLite and printing the raw token once keeps the server
  from retaining plaintext credentials.

## 2026-12-09: Phase 1 path policies and idempotent claims

- Status: accepted
- Decision: Protected policies support exact paths, directory prefixes, and
  Git-ignore-style patterns. Re-claims that bridge multiple active claims by the
  same agent merge their paths into the oldest claim and mark the superseded claim
  `done`.
- Rationale: These are deterministic implementations of the brief's protected-path
  matching and "extend or merge" re-claim rules without adding another dependency or
  a separate claim hierarchy.

## 2026-12-09: Phase 1 administrator bootstrap scope

- Status: accepted
- Decision: The initial administrator is created through local `avcs init`; Phase 1
  does not expose a public endpoint for creating humans or issuing more tokens.
- Rationale: A public token-issuance endpoint would need its own bootstrap security
  protocol. The one-time local bootstrap keeps the Phase 1 API authenticated by
  default; administrative token management remains future work.
