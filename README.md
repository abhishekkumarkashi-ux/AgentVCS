# AgentVCS

**Air-traffic control for AI coding agents.**

AgentVCS is a shared claims ledger and enforcement layer for repositories edited by
multiple coding agents. The ledger holds intent; Git holds source code.

## Status

Phase 1 implements project and agent registration, atomic path claims, leases,
protected-path approval, the REST API, a REST-backed CLI, and an ordered event log.
Phase 2 adds an authenticated MCP stdio adapter, coordination notices, interface
change contracts, and project decisions. Phase 3 adds Git-aware verification,
managed pre-commit hooks, GitHub Actions enforcement, signed GitHub webhooks, and
branch reconciliation. Phase 4 adds bounded Python AST analysis, incremental
dependency graphs, interface snapshots and impact notices, authenticated REST/SSE,
and a live coordination dashboard. Phase 5 adds read-only merge forecasting,
event-based reliability evidence, historical state replay, situational briefs, and
dashboard coordination risks. Phase 6 adds a sample service, a scripted MCP
integration demo, a local benchmark runner, and a container deployment starting
point; hosted and Docker validation remain environment-dependent.

## Requirements and installation

Python 3.12 is required by the project brief. The Phase 5 implementation was tested
with Python 3.12.10 in `.venv312`. SQLite is included with Python. Git 2.38 or newer is
recommended for branch merge analysis; Git is required for Phase 3 verification and
hook commands.

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

## Initialize and run

Bootstrap the SQLite database and create an initial project and administrator. The
administrator token is printed once; keep it private.

```powershell
avcs init --project-name chapter-project
$env:AGENTVCS_TOKEN = "<token printed by avcs init>"
$env:AGENTVCS_SERVER_URL = "http://127.0.0.1:8000"
python -m uvicorn server.main:app --host 127.0.0.1 --port 8000
# In another terminal, set the same token/server URL and validate it:
avcs login
```

The server uses `AGENTVCS_DATABASE_URL` (default `sqlite:///./agentvcs.db`). If the
server and bootstrap command run from different directories, set the same database
URL for both. `avcs init --database <path>` can also select the initial database.

For static analysis, configure a server-owned checkout root and place each project's
checkout directly under its project ID (for example
`C:\agentvcs\repositories\p_<id>`). The API accepts no filesystem path from callers:

```powershell
$env:AGENTVCS_REPOSITORIES_ROOT = "C:\agentvcs\repositories"
```

Analysis reads bounded Python source files only. It stores hashes, extracted AST
metadata, dependency graphs, and contract snapshots, not source text.

## CLI examples

Use the project ID printed during initialization. Agent sessions are associated with
the human identified by `AGENTVCS_TOKEN`.

```powershell
avcs agent register --project-id <project-id> --tool codex --label backend
avcs claim src/auth.py --project-id <project-id> --agent-id <agent-id> `
  --intent "Implement token validation"
avcs check src/auth.py --project-id <project-id>
avcs status --project-id <project-id>
avcs heartbeat <claim-id> --agent-id <agent-id> --lease-seconds 1800
avcs release <claim-id> --agent-id <agent-id> --summary "Authentication complete"
avcs events --project-id <project-id> --since 0
```

`avcs claim` and `avcs check` accept multiple paths; pathspec-style patterns are
expanded on the client before sending normalized paths to the server. Claims default
to exclusive mode and a 30-minute lease. A contested claim exits non-zero; a claim
requiring approval remains pending until an administrator approves it.

## Project access

Projects are private to explicitly granted human members. The global administrator
can create a human account with `POST /humans` and receive its bearer token once,
then grant access with `PUT /projects/{project-id}/members/{human-id}`. A newly
created project's administrator is automatically a member. Members can register
their own agent sessions; they cannot add other members. `DELETE` on that membership
route revokes the member and marks their active claims stale. The administrator can
review membership with `GET /projects/{project-id}/members`.

Existing databases are migrated by backfilling humans who already own agent sessions
as members, plus global administrators. Review this initial membership list after
upgrading an existing deployment.

## MCP integration

The MCP adapter uses the existing REST service and SQLite database; it does not
maintain separate claim state. Configure `.avcs/config.yml` using
[the template](templates/config.yml.tmpl), provide `AGENTVCS_TOKEN` privately in the
MCP process environment, and run:

```powershell
python -m agentvcs_mcp.server
```

The adapter exposes `get_ledger`, `claim`, `check`, `declare_interface_change`,
`inbox`, `release`, `log_decision`, `get_brief`, `heartbeat`, `analyze_repository`,
`get_dependencies`, `get_blast_radius`, `get_contract_changes`, `forecast_merge`,
`get_agent_reliability`, `replay_events`, `get_situational_brief`, and
`get_coordination_risks`. Project and agent identity are bound to the authenticated
session at startup. See
[MCP integration documentation](docs/mcp.md) for VS Code Copilot and Claude Code
configuration examples, tool behavior, the two-agent scenario, and limitations.
The MCP stdio integration is verified with the official SDK client; a real
Claude Code or Copilot GUI connection is not verified in this environment.

## Git enforcement

Configure `.avcs/config.yml` in a target repository using the
[configuration template](templates/config.yml.tmpl), and provide
`AGENTVCS_TOKEN` privately in the CLI/hook environment. The authenticated human
must belong to the configured project; configured tool and label identify the
agent whose claims are verified.

```powershell
avcs verify
avcs verify --mode staged
avcs hooks install
avcs git status
avcs git diff
avcs git reconcile --base main
```

By default, unclaimed edits are reported as warnings; active exclusive claims held
by another agent and protected paths without an approved own claim block. Set
`require_claim: true` to block unclaimed edits too. The pre-commit hook preserves and
chains any existing local hook. A reusable pull-request workflow is provided at
`.github/workflows/agentvcs-verify.yml`; signed push, pull-request, and branch-delete
webhooks are available at `/webhooks/github`. See
[Git integration documentation](docs/git-integration.md) for configuration,
authentication, CI secret requirements, webhook setup, and limitations.

## Dashboard and Phase 4 analysis

Start the server with `AGENTVCS_REPOSITORIES_ROOT` set and serve the project's
operator-managed checkout at `<root>\<project-id>`. Open
`http://127.0.0.1:8000/dashboard`, then enter a project ID and bearer token. The
dashboard uses authenticated REST calls and a replayable event-log stream; the token
is held only in the page's memory. It displays claims, agents, notices, event
activity, contract changes, a dependency graph, merge forecasts, recorded
reliability evidence, historical event replay, and coordination risks. Use
**Analyze repository** to create a snapshot; analysis can also be started through MCP.

```powershell
$env:AGENTVCS_REPOSITORIES_ROOT = "C:\agentvcs\repositories"
python -m uvicorn server.main:app --host 127.0.0.1 --port 8000
# Open http://127.0.0.1:8000/dashboard
```

See [Phase 4 analysis documentation](docs/phase4-analysis.md) for API routes,
checkout setup, notifications, SSE replay, analysis limits, and static-analysis
limitations, and [Phase 5 intelligence documentation](docs/phase5-intelligence.md)
for forecast, replay, reliability, and dashboard details.

## REST API

Interactive OpenAPI documentation is available at `/docs`.

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/healthz` | Unauthenticated liveness check |
| `GET` | `/auth/me` | Validate the bearer token and identify its owner |
| `POST` | `/humans` | Create a non-admin human and return its token once (administrator) |
| `POST` | `/projects` | Register a project (administrator) |
| `GET` | `/projects/{id}/members` | List project members (administrator) |
| `PUT` | `/projects/{id}/members/{human_id}` | Grant project membership (administrator) |
| `DELETE` | `/projects/{id}/members/{human_id}` | Revoke membership and stale active claims (administrator) |
| `POST` | `/agents/session` | Register or refresh the caller's agent session |
| `POST` | `/claims` | Atomically claim paths |
| `POST` | `/claims/check` | Check availability without claiming |
| `GET` | `/claims?project_id=...` | List active claims |
| `POST` | `/claims/{id}/heartbeat` | Renew an active lease |
| `POST` | `/claims/{id}/release` | Release with a handoff summary |
| `POST` | `/claims/{id}/approve` | Approve a protected-path claim (administrator) |
| `POST` | `/projects/{id}/protected-paths` | Add a protected path (administrator) |
| `GET` | `/projects/{id}/protected-paths` | List protected paths |
| `GET` | `/ledger?project_id=...&agent_id=...` | Read project coordination state |
| `POST` | `/contracts` | Declare a proposed interface change |
| `GET` | `/inbox?project_id=...&agent_id=...` | Read agent-specific coordination notices |
| `POST` | `/decisions` | Record an attributed project decision |
| `GET` | `/events?project_id=...&since=0` | Replay project events in sequence order |
| `POST` | `/webhooks/github` | Process HMAC-authenticated GitHub push, PR, and delete events |
| `POST` | `/analysis` | Analyze the configured project checkout and save a snapshot |
| `GET` | `/analysis/graph` | Retrieve the latest file/symbol dependency graph |
| `GET` | `/analysis/dependencies` | Inspect direct imports and importers of one file |
| `GET` | `/analysis/contracts` | Retrieve current contract changes and snapshot history |
| `GET` | `/analysis/contracts/inspect` | Inspect the current public symbols for a file or symbol |
| `POST` | `/analysis/blast-radius` | Calculate direct/transitive impacts and active claim owners |
| `GET` | `/dashboard/overview` | Retrieve project-scoped dashboard data |
| `GET` | `/dashboard/activity` | Retrieve sequenced project activity |
| `GET` | `/stream` | Authenticated event-log SSE stream with replay cursor |
| `POST` | `/intelligence/merge-forecasts` | Forecast a merge using the configured checkout |
| `GET` | `/intelligence/merge-forecasts` | List recent project forecasts |
| `GET` | `/intelligence/merge-forecasts/{id}` | Retrieve a stored forecast |
| `GET` | `/intelligence/agents/{id}/reliability` | Summarize bounded event-based evidence |
| `GET` | `/intelligence/agents/{id}/reliability/evidence` | Page through an agent's recorded events |
| `POST` | `/intelligence/verification` | Record an authenticated CLI verification result |
| `POST` | `/intelligence/replay` | Reconstruct historical project state from events |
| `POST` | `/intelligence/brief` | Generate a task-scoped coordination brief |
| `GET` | `/intelligence/coordination-risks` | List active claim and dependency risks |

All endpoints other than `/healthz` and `/webhooks/github` require
`Authorization: Bearer <token>`. The webhook endpoint requires a valid
`X-Hub-Signature-256` HMAC instead. The initial administrator token is generated by
`avcs init`; token hashes, not plaintext tokens, are stored in SQLite.

## Claim behavior

- Paths are repository-relative POSIX paths. Absolute paths and `..` traversal are
  rejected. Directory claims use a trailing slash, such as `src/`.
- A directory prefix overlaps files beneath it. Exact file paths overlap themselves.
- Exclusive/exclusive overlap is contested and writes no claim.
- Exclusive/shared and shared/exclusive overlap is granted with a warning.
- Shared/shared overlap is granted without warning.
- Re-claiming overlapping paths by the same agent renews/merges its active claim.
- Expired leases become `stale`; they do not block new claims. A successful takeover
  marks overlapping stale claims `abandoned`.
- Protected-path claims are stored as `pending_approval` and do not block other
  agents until approved.
- Claims transition to `done` on release; heartbeat and release are owner-checked.

## Database and tests

SQLite runs in WAL mode with foreign keys enabled. Schema initialization and ordered migrations live in
`server/storage/migrations/`. Claim checks, expiration sweeps, claim rows, notices,
and corresponding events are committed together under `BEGIN IMMEDIATE`. Migration
004 adds durable webhook delivery IDs and body digests for deduplication. Migration
005 adds incremental Python analysis cache, dependency/contract snapshots, and
notification deduplication records.

Run the unit, API, CLI, and concurrency tests:

```powershell
python -m pytest
```

## Demo, benchmark, and deployment

Install development dependencies, then run the temporary two-session MCP workflow
with `python -m demo.run_demo`. It uses scripted clients, not autonomous LLM agents,
and copies the sample project before making changes. Run
`python -m demo.benchmark --iterations 500 --warmup 25` for a local authenticated
REST/SQLite read benchmark. See the [Phase 6 runbook](docs/phase6-readiness.md) for
measurement scope, deployment checklist, and unverified Docker/hosted checks.

`docker compose up --build` is provided as a deployment starting point with a
non-root container and persistent SQLite volume. Build and runtime behavior have not
been verified in an environment without Docker.

## Current limitations

Static analysis is Python-only and cannot resolve runtime-generated imports,
dynamic dispatch, or prove that a statically visible import executes. Repository
checkouts are operator-managed under a configured server root; webhooks do not
automatically clone or refresh them. Analysis is bounded to 5,000 Python files,
1 MB per file, and 50 MB of source text per run. GitHub Actions cannot access
repository secrets in ordinary fork pull-request workflows, and AgentVCS does not
yet map GitHub actors to human identities automatically. Remote CI execution and
real Claude Code/Copilot GUI connections require external verification. For a shared
deployment, run the server against a persistent database volume and distribute
human tokens securely.
