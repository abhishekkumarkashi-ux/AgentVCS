# AgentVCS Architecture

## Core principle

The ledger stores claims, contracts, notices, decisions, and ordered events. It does
not store project source code.

## Component layout

- `server/api/`: thin FastAPI route handlers.
- `server/services/`: claim, lease, contract, verification, notification, and replay logic.
- `server/storage/`: repository interface, SQLite implementation, and schema migration.
- `server/models/`: Pydantic and database-facing types.
- `server/worker/`: the one-process background analysis worker.
- `server/integrations/`: Git and GitHub integration.
- `cli/`: Typer commands that use the shared service layer.
- `mcp/`: MCP tools and stdio transport.
- `web/`: Jinja2 templates, static assets, and SSE endpoints.

## Data flow

1. REST, MCP, and CLI requests enter their respective interface adapters.
2. Each adapter calls a shared server service.
3. Services use the storage transaction interface for persistence.
4. State-changing services append ordered events in the same transaction.
5. Claim checks, lease expiration, takeover, and writes are coordinated with SQLite
   `BEGIN IMMEDIATE` transactions.
6. SSE and dashboard views consume the ordered event log.

## Phase 1 schema

The initial migration creates:

- `humans`: display name, administrator flag, and unique SHA-256 token hash.
- `projects`: repository metadata and default branch.
- `agents`: human-owned project sessions, uniquely keyed by project/human/tool/label.
- `claims` and `claim_paths`: lease/status metadata and one mode per normalized path.
- `path_policies`: protected path patterns configured by an administrator.
- `notices`: pull-based overlap notices for shared-claim dependents.
- `events`: globally sequential event IDs, project-scoped replay cursor, JSON payload,
  and UTC timestamp.

Foreign keys are enabled for every connection. SQLite WAL and a busy timeout are
enabled for file-backed databases. Schema creation is idempotent and versioned as
`server/storage/migrations/001_initial.sql`.

## Claim lifecycle

`active` claims hold paths until release, expiration, or takeover. Heartbeats renew
only an active claim owned by the authenticated human. Expiration changes active or
pending claims to `stale`; a successful overlapping claim changes stale claims to
`abandoned`. Release changes an active claim to `done` and records its summary.
Protected paths create `pending_approval` claims, which become active only after an
administrator approval that passes a fresh exclusive-conflict check.

Claim paths are normalized to POSIX separators and reject absolute paths and any
`..` segment. Directory paths end in `/`; overlap uses equality and directory-prefix
matching. Exclusive/exclusive overlap contests; mixed modes grant with warnings;
shared/shared grants without warnings. Re-claims by the same agent extend or merge
its active claim.

## Phase 1 API and CLI

Protected REST endpoints use a bearer token. `avcs init` bootstraps the local SQLite
database, first project, and initial administrator token. Operational CLI commands
use `cli/client.py` to call the same REST service used by remote agents. Project
registration and protected-path configuration require an administrator.

Claims are created atomically by the service with `BEGIN IMMEDIATE`; the same
transaction also persists the claim paths, overlap notices, and ordered events.

## Enforcement layers

1. Soft: generated agent instruction files.
2. Cooperative: CLI and MCP claim/check operations.
3. Hard: local Git hooks and GitHub Actions verification.

Local hooks must fail soft when the server is unreachable. CI verification must fail
hard when verification is unavailable.

## Database

SQLite with WAL mode is the initial implementation. Repository interfaces preserve a
future PostgreSQL-compatible architecture.
