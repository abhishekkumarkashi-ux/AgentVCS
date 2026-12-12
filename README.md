# AgentVCS

**Air-traffic control for AI coding agents.**

AgentVCS is a shared claims ledger and enforcement layer for repositories edited by
multiple coding agents. The ledger holds intent; Git holds source code.

## Status

Phases 1–14 are implemented (current package version `0.1.0`):

- **Phases 1–3:** Atomic claims/leases, protected paths, REST API, `avcs` CLI, ordered event log, authenticated MCP stdio server, Git ownership verification, pre-commit hooks, GitHub Actions enforcement, and signed webhooks.
- **Phases 4–6:** Bounded Python AST analysis, incremental dependency graphs, contract impact notices, authenticated dashboard/SSE, read-only merge forecasting, reliability evidence, historical replay, situational briefs, sample project, scripted demo, and benchmark tools.
- **Phases 7–8:** Multi-token administrative lifecycle (creation, rotation, revocation, audit log, and trusted local admin recovery), database consistency diagnostics (`avcs db info`), real Codex CLI MCP stdio verification, hardened CI/CD workflows, security headers/CSP, `/readyz` + `/metrics` + structured JSON logs + correlation IDs, online SQLite backup/restore (`avcs db backup`/`restore`), hardened Docker Compose deployment, centralized SemVer (`server/version.py`), and unified `avcs doctor`.
- **Phases 9–14:** Multi-language Tree-sitter static analysis (Python/JS/JSX/TS/TSX) + OpenAPI contract mapping, optional PostgreSQL backend (`agentvcs[postgres]`), autonomous orchestration engine + Orchestration Center dashboard, real 3-agent Codex CLI & Task Manager validation, team project membership CLI (`avcs project members`/`add-member`/`remove-member`), sanitized HTTP `503` DB outage/pool-timeout protection, PostgreSQL `/readyz` & `migrations_postgres/*.sql` wheel packaging, symlink-hardened backups, ASGI shutdown cleanup, and release verification documentation ([`docs/phase14/final-validation-report.md`](docs/phase14/final-validation-report.md)).

See the documentation index:
[Getting Started](docs/getting-started.md) · [Installation](docs/installation.md) · [Configuration](docs/configuration.md) · [ARCHITECTURE.md](ARCHITECTURE.md) · [DEPLOYMENT.md](DEPLOYMENT.md) · [SECURITY.md](SECURITY.md) · [BACKUP_RESTORE.md](BACKUP_RESTORE.md) · [MCP_SETUP.md](MCP_SETUP.md) · [Multi-Agent Demo](docs/multi-agent-demo.md) · [Release Process](docs/release-process.md) · [CHANGELOG.md](CHANGELOG.md) · [CONTRIBUTING.md](CONTRIBUTING.md) · [RELEASE_NOTES.md](RELEASE_NOTES.md) · [TROUBLESHOOTING.md](TROUBLESHOOTING.md)

## Public service URLs

- Website: <https://agentvcs.fly.dev/>. The root route redirects to `/dashboard` after the root-redirect change is deployed.
- Dashboard: <https://agentvcs.fly.dev/dashboard>.
- Liveness: <https://agentvcs.fly.dev/healthz>.
- Readiness: <https://agentvcs.fly.dev/readyz> (checks the configured database).

The production app is served over HTTPS. The current production release must be
updated separately before the new root redirect is live; see [deployment and
rollback](DEPLOYMENT.md#flyio-deployment-and-rollback). Do not send bearer tokens
to the public health endpoints.

## Requirements and installation

Python `>=3.12,<3.13` is required (verified on Python `3.12.10`). SQLite is included with Python. Git `2.38` or newer is recommended for `git merge-tree --write-tree` merge analysis and required for Git verification/hooks.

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

The server resolves SQLite in order: `AGENTVCS_DATABASE_PATH` (used by Docker at
`/data/agentvcs.db`), then `AGENTVCS_DATABASE_URL` (default `sqlite:///./agentvcs.db`),
normalized to an absolute path. Run `avcs db info` to inspect the resolved path and
detect conflicting environment settings without creating a database or exposing secrets.
If the administrator token is lost, recovery must run where the target database is
available. For a local database, pass its exact path, for example
`avcs admin recover-token --database .\agentvcs.db --confirm`. `--confirm` now
requires an explicit `--database` so an environment default cannot silently select
the wrong database. A locally generated token is not accepted by a remote server
unless it was recorded in that server's database.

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
MCP process environment, and run `avcs mcp doctor` (or `python -m agentvcs_mcp.server --check`)
before starting `python -m agentvcs_mcp.server`.

The adapter exposes `get_ledger`, `claim`, `check`, `declare_interface_change`,
`inbox`, `release`, `log_decision`, `get_brief`, `heartbeat`, `analyze_repository`,
`get_dependencies`, `get_blast_radius`, `get_contract_changes`, `forecast_merge`,
`get_agent_reliability`, `replay_events`, `get_situational_brief`, and
`get_coordination_risks`. Project and agent identity are bound to the authenticated
session at startup. See [MCP_SETUP.md](MCP_SETUP.md) and
[templates/mcp/](templates/mcp) for Codex, Claude Code, and VS Code Copilot templates
and verification scope (two real Codex CLI `0.176.0-alpha.10` stdio sessions verified
end-to-end; Claude Code interactive LLM and VS Code Copilot GUI sessions remain
externally unverified).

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
| `GET` | `/readyz` | Unauthenticated SQLite readiness check |
| `GET` | `/metrics` | Bounded operational metrics (administrator) |
| `GET` | `/auth/me` | Validate the bearer token and identify its owner |
| `GET` | `/auth/audit` | List token lifecycle audit events (administrator) |
| `POST` | `/humans` | Create a non-admin human and return its token once (administrator) |
| `GET` | `/humans` | List human accounts without exposing hashes (administrator) |
| `GET` | `/humans/{id}/tokens` | List token metadata for a human (administrator) |
| `POST` | `/humans/{id}/tokens` | Create an additional token for a human (administrator) |
| `POST` | `/humans/{id}/tokens/rotate` | Rotate all active tokens for a human atomically (administrator) |
| `POST` | `/tokens/{id}/revoke` | Revoke a specific token (administrator) |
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
| `GET` | `/analysis/graph` | Retrieve the filtered/paginated cross-language dependency graph |
| `GET` | `/analysis/api-consumers` | List OpenAPI/FastAPI endpoints and cross-language consumers |
| `GET` | `/analysis/contract-compatibility` | Inspect breaking vs compatible API/schema contract changes |
| `GET` | `/analysis/dependencies` | Inspect direct imports and importers of one file |
| `GET` | `/analysis/contracts` | Retrieve current contract changes and snapshot history |
| `GET` | `/analysis/contracts/inspect` | Inspect the current public symbols for a file or symbol |
| `POST` | `/analysis/blast-radius` | Calculate cross-language direct/transitive impacts and claims |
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
| `POST` | `/intelligence/pre-claim-context` | Read-only ownership, dependency, and contract context before claiming |
| `GET` | `/intelligence/coordination-risks` | List active claim, contract compatibility, and dependency risks |

All endpoints other than `/healthz`, `/readyz`, `/dashboard`, `/static/*`, and `/webhooks/github` require
`Authorization: Bearer <token>`. The webhook endpoint requires a valid
`X-Hub-Signature-256` HMAC instead. The initial administrator token is generated by
`avcs init`; token hashes, not plaintext tokens, are stored in SQLite (`human_tokens`).

## Claim behavior

- Paths are repository-relative POSIX paths. Absolute paths and `..` traversal are
  rejected. Windows separators (`\`) are normalized to `/`, and directory paths
  (`src/` or `src`) consistently overlap descendant files beneath them.
- A directory prefix overlaps files beneath it (whether or not a trailing slash is
  present). Sibling prefixes such as `backend` and `backend_v2/routes.py` do not collide.
- Exclusive/exclusive overlap is contested and writes no claim.
- Exclusive/shared and shared/exclusive overlap is granted with a warning.
- Shared/shared overlap is granted without warning.
- Re-claiming overlapping paths by the same agent renews/merges its active claim.
- Expired leases become `stale`; they do not block new claims. A successful takeover
  marks overlapping stale claims `abandoned`.
- Protected-path claims are stored as `pending_approval` and do not block other
  agents until approved.
- Claims transition to `done` on release; heartbeat and release are owner-checked.

## Database, backups, and tests

SQLite runs in WAL mode with foreign keys enabled. Schema initialization and ordered migrations live in
`server/storage/migrations/` (`001`–`008`). Claim checks, expiration sweeps, claim rows, notices,
and corresponding events are committed together under `BEGIN IMMEDIATE`. Migration
004 adds durable webhook delivery IDs and body digests for deduplication; 005 adds
incremental Python analysis cache and snapshots; 006 adds event versioning and intelligence
tables; 007 adds `human_tokens` and `auth_audit_events`; 008 adds Phase 11 execution plans,
tasks, dependencies, capability profiles, assignments, progress telemetry, bound approvals,
and validation runs. Use `avcs db backup`,
`avcs db verify-backup`, and `avcs db restore` for safe online SQLite backups (see
[BACKUP_RESTORE.md](BACKUP_RESTORE.md)).

Run the unit, API, CLI, concurrency, security, and acceptance tests:

```powershell
python -m pytest
```

## Demo, benchmark, and deployment

Install development dependencies, then run the temporary two-session MCP workflows:
- `python -m demo.multi_agent_demo` (backend/frontend contract, conflict, AST blast-radius, forecast, release, and project tests)
- `python -m demo.run_demo` (sample project acceptance script)

Both use scripted MCP stdio clients, not autonomous LLM agents, and operate on isolated temporary copies. Run
`python -m demo.benchmark --iterations 200 --warmup 20 --suite extended` for local
latency, concurrency, replay, and analysis measurements.

### Phase 9 real-world validation & multi-agent collaboration

- Validation application: `demo/phase9_task_manager/` (FastAPI + SQLite backend, React + Vite frontend)
- Reproducible multi-agent Codex CLI runner: `python -m demo.phase9_codex_collab`
- Conflict, contract-change, E2E, recovery & security suite: `python -m demo.phase9_experiments`
- Concurrency (2/4/8/16 workers) & coordination benchmark: `python -m demo.phase9_benchmark`
- Full Phase 9 architecture, experiment findings, and verification evidence: [`docs/phase9/results.md`](docs/phase9/results.md)

### Phase 10 cross-language intelligence & scalability

- Multi-language static analysis via Tree-sitter (`python`, `javascript`, `jsx`, `typescript`, `tsx`, `openapi`)
- Reproducible breaking contract experiment: `python -m demo.phase10_experiments`
- SQLite WAL & PostgreSQL multi-backend benchmark (2–64 workers): `python -m demo.phase10_benchmark`
- Optional PostgreSQL backend guide: [`docs/phase10/postgresql-setup.md`](docs/phase10/postgresql-setup.md)
- Complete Phase 10 architecture & results: [`docs/phase10/results.md`](docs/phase10/results.md)

### Phase 11 autonomous orchestration & task execution

- Goal decomposition, dependency-gated wave scheduling, explainable capability matching, atomic compare-and-swap assignment, stalled recovery, bound approvals, and allowlisted sandboxed validation (`server/orchestration/`)
- Reproducible two-session MCP + QA demo: `python -m demo.phase11_orchestration_demo`
- Orchestration benchmark suite (2–32 agents): `python -m demo.phase11_benchmark`
- Dashboard Orchestration Center (`#orchestration-center`) and 16 identity-bound MCP tools
- Architecture, security, benchmark & verification docs: [`docs/phase11/results.md`](docs/phase11/results.md)

### Phase 12–13 real-world deployment & validation

- Clean-slate developer onboarding CLI: `avcs init`, `avcs human create`, `avcs project add-member`, `avcs project members`, `avcs agent register`, `avcs doctor --strict`
- Live 3-agent Codex CLI (`0.177.0-alpha.2.1`) Task Manager validation: `python -m demo.phase12_codex_validation`
- Reproducible end-to-end deployment acceptance suite (onboarding, 3 simultaneous MCP stdio agents, restart persistence, DB-unavailable `503` handling, security & recovery): `python -m demo.phase13_acceptance`
- Live headless Chromium dashboard check: `node demo/phase12_dashboard_check.mjs`
- Phase 12 & 13 validation reports and setup guides: [`docs/phase12/final-validation-report.md`](docs/phase12/final-validation-report.md), [`docs/phase13/results.md`](docs/phase13/results.md)

### Phase 14 production release & open-source readiness

- PostgreSQL `/readyz` readiness probing (`to_regclass('public.schema_migrations')`), configurable fast-fail `AGENTVCS_DB_POOL_TIMEOUT` (`5.0`s default), ASGI `lifespan` repository close on shutdown, and read-only PostgreSQL `avcs db info` / `avcs doctor` checks
- `pyproject.toml` wheel package-data fix bundling `migrations_postgres/*.sql` alongside SQLite migrations, plus backup/restore symlink rejection (`server/storage/backup.py`)
- Security, pool exhaustion, interrupted orchestration recovery, SQLite/Postgres benchmark results, and release runbooks under [`docs/phase14/`](docs/phase14/final-validation-report.md): [`architecture.md`](docs/phase14/architecture.md), [`security-audit.md`](docs/phase14/security-audit.md), [`reliability-results.md`](docs/phase14/reliability-results.md), [`deployment-guide.md`](docs/phase14/deployment-guide.md), [`release-process.md`](docs/phase14/release-process.md), [`performance-results.md`](docs/phase14/performance-results.md), and [`known-limitations.md`](docs/phase14/known-limitations.md)

`docker compose up --build -d` runs a hardened non-root (`10001:10001`), read-only
root container with `/readyz` health checks and a persistent `agentvcs-data` SQLite
volume at `/data/agentvcs.db`. Initialize the container DB with
`docker compose exec agentvcs avcs init`. See [DEPLOYMENT.md](DEPLOYMENT.md).

## Current limitations & license status

Static analysis covers Python, JavaScript, JSX, TypeScript, TSX, and OpenAPI 3.x documents
without executing source files, and marks dynamic imports, dynamic HTTP URLs, and missing
relative targets explicitly as unresolved rather than guessing runtime dispatch. Repository
checkouts are operator-managed under a configured server root; webhooks do not
automatically clone or refresh them. Analysis is bounded to 5,000 source files,
1 MB per file, and 50 MB of source text per run. Single-node WAL SQLite remains the default
and must not run across multi-writer network filesystems; optional PostgreSQL (`agentvcs[postgres]`)
supports multi-process shared coordination serialized by an advisory write lock.
GitHub Actions cannot access repository secrets in ordinary fork pull-request
workflows, and AgentVCS does not map GitHub actors to human identities automatically.
Real GitHub webhook delivery, Claude Code interactive LLM sessions, VS Code Copilot GUI
sessions, and third-party penetration testing remain external verification items. For
shared deployments, place TLS and access control in front of the service, configure
backups, and distribute human tokens securely.

**License status:** No `LICENSE` file is currently committed to this repository; maintainers should add an explicit license before public distribution.
