# AgentVCS Architecture

## Core principle

The ledger stores claims, contracts, notices, decisions, and ordered events. It does
not store project source code.

## Component layout

- `server/api/`: thin FastAPI route handlers.
- `server/services/`: claim, lease, contract, verification, notification, and replay logic.
- `server/storage/`: repository interface, SQLite implementation, and schema migration.
- `server/models/`: Pydantic and database-facing types.
- `server/analysis/`: non-executing Python AST extraction, dependency resolution,
  contract diffing, and blast-radius reporting.
- `server/intelligence/`: project-scoped forecasts, event-derived reliability,
  historical projection, situational briefs, and coordination risks.
- `server/worker/`: the one-process background analysis worker.
- `server/integrations/`: Git and GitHub integration.
- `cli/`: Typer commands that use the shared service layer.
- `agentvcs_mcp/`: official MCP SDK tools and stdio transport, calling the
  authenticated REST API rather than opening a second repository connection.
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
- `project_members`: administrator-granted project access for humans. Existing agent
  owners and global administrators are backfilled during migration 003.
- `claims` and `claim_paths`: lease/status metadata and one mode per normalized path.
- `path_policies`: protected path patterns configured by an administrator.
- `notices`: pull-based overlap notices for shared-claim dependents.
- `events`: globally sequential event IDs, project-scoped replay cursor, JSON payload,
  and UTC timestamp.

Foreign keys are enabled for every connection. SQLite WAL and a busy timeout are
enabled for file-backed databases. Schema creation is idempotent and versioned as
`server/storage/migrations/001_initial.sql` and
`server/storage/migrations/002_phase2_coordination.sql`. Phase 2 adds persisted
interface contracts and project decisions; notices continue using the existing
notice table. Migration 003 adds project membership; migration 004 adds the
transactional GitHub webhook delivery registry. Migration 005 adds the incremental
AST cache, contract/dependency snapshots, and per-snapshot notice deduplication.
Migration 006 adds versioned event payloads, bounded merge forecast reports, and
deduplicated intelligence observations.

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

## Phase 2 MCP and coordination

The MCP server binds one project and agent session at startup using a human bearer
token and the existing `POST /agents/session` endpoint. Agent registration requires
an explicit project membership. Project creators are members automatically; global
administrators can provision human tokens, grant/revoke membership, and review the
member list. Revoking membership makes the user's active claims stale. Tools do not
accept caller-supplied project or agent identity. Subsequent requests go through the same
authenticated REST routes, service validation, SQLite schema, and claim transaction
as REST clients. The stdio process has no separate claim state.

MCP calls can read the ledger/inbox, create and check claims, renew or release owned
leases, declare interface contracts, record decisions, and generate a deterministic
situational brief. MCP analysis tools call the same authenticated REST service.
Analysis-based notifications narrow recipients to active claim owners of statically
affected files.

## Phase 3 Git integration

The Git adapter uses the Git CLI through argument arrays and parses NUL-delimited
name/status records. It discovers the target repository independently from the
AgentVCS server checkout and inspects staged, unstaged, untracked, and revision-range
changes. The CLI verifier authenticates with the configured human token, registers
the configured project/tool/label agent session, and reads claims and protected
paths through the existing REST API. It does not accept a caller-supplied agent ID.
Unclaimed edits warn by default; exclusive conflicts and unauthorized protected-path
edits fail verification.

Managed pre-commit hooks preserve and chain a pre-existing regular hook. They run
staged-change verification and fail open only for ledger transport outages; CI
verification fails closed. GitHub webhooks authenticate raw bodies with HMAC,
validate event and repository context, and record delivery IDs/body digests and
resulting state changes in the same SQLite transaction. Git branch reconciliation
uses `merge-base` and `merge-tree --write-tree` for reports only; it never changes
the worktree or performs a merge.

## Enforcement layers

1. Soft: generated agent instruction files.
2. Cooperative: CLI and MCP claim/check operations.
3. Hard: local Git hooks and GitHub Actions verification.

Local hooks must fail soft when the server is unreachable. CI verification must fail
hard when verification is unavailable.

## Database

SQLite with WAL mode is the initial implementation. Repository interfaces preserve a
future PostgreSQL-compatible architecture.

## Phase 4 static analysis and dashboard

The server operator configures `AGENTVCS_REPOSITORIES_ROOT`; a project's checkout is
the direct child named for that project ID. The API accepts no caller-supplied local
path. After membership validation, analysis reads bounded `.py` files in a worker
thread, hashes content, reuses unchanged per-file AST metadata, and persists the
latest graph and contract snapshots. Source text is never persisted. VCS directories,
virtual environments, generated output, build output, and symlinks are skipped.

The AST analyzer does not execute modules. The dependency graph links file and
symbol nodes with import, definition, call, and inheritance edges. Import resolution
records resolved, partially resolved, or unresolved status and a confidence value;
runtime-generated behavior is outside the static model. Public-symbol snapshots
detect interface changes independently of body-only changes. Blast-radius reports
walk reverse import edges with a depth cap and cycle protection. Relevant notices
use the existing notice and event tables and deduplicate by snapshot/agent.

The FastAPI page router renders a shared Jinja2 layout plus the selected page template. The page key comes from a fixed registry. The shared browser script handles authentication, project selection, setup snippets and live updates. Each page loads its own JavaScript module and receives the latest overview through its render function. Ordinary links load complete documents and carry only the project ID.

The authenticated SSE reader resumes with `Last-Event-ID`. Events arriving during a refresh queue a follow-up read. The board also refreshes once per minute while visible. Its countdown is advisory. Server time determines lease validity. The overview reports pending protected claims separately from active leases.

## Phase 5 predictive coordination and replay

The intelligence service composes project membership, the existing AST graph and
contract snapshots, active claims, the operator-managed Git checkout, and immutable
events. Merge analysis resolves refs and uses `merge-base`, `merge-tree`, and
zero-context diffs without checking out or merging branches. Git-confirmed conflicts
are distinguished from line, dependency, contract, and claim risks. Reports are
retained with a per-pair throttle, and drift evidence is deduplicated by claim, head,
and paths.

Reliability is a bounded weighted summary of attributed event evidence; neutral
events and no-evidence scores are explicit. Historical replay reduces versioned
events into a projection rather than querying current state. Unsupported event
versions and malformed payloads produce warnings and an incomplete-state flag.
The projection is capped at 5,000 events. The dashboard and MCP tools are adapters
to these same services and do not create a second ledger or event store.

## Phase 6 deployment and trust boundary

Situational briefs keep project- and agent-authored prose in a marked untrusted data
block. Their structured response exposes `content_safety` and marks relevant
authored records with `content_trust`; consumers must not interpret those values as
instructions. The scripted Phase 6 demo runs two independent MCP stdio clients
against an isolated API and SQLite database, but does not use autonomous LLM agents.

The Docker image runs as a dedicated non-root user and expects persistent SQLite
storage at `/data/agentvcs.db`. Compose binds the service to loopback by default.
TLS, access control for shared deployments, backups, monitoring, and repository
checkout provisioning remain operator responsibilities. The container and external
deployment must be verified in the target environment.
