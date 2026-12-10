# Implementation Log

This log records which implementation steps were executed in each AgentVCS phase.
Entries distinguish verified work from planned or unverified integrations.

## Phase 0 — Project initialization

**Status:** Complete.

- Inspected the initially empty workspace and confirmed Git and Python availability.
- Created the package layout, project metadata, environment example, README, architecture
  overview, and initial decision log.
- Initialized the local Git repository and virtual environment.
- Recorded that the machine has Python 3.13 but not the specified Python 3.12 runtime.

## Phase 1 — Claim engine, database, CLI, and event log

**Status:** Implemented and tested.

- Added SQLite/WAL schema and repository transactions.
- Implemented projects, agent sessions, exclusive/shared claims, path overlap,
  protected-path approval, expiration, heartbeat, release, notices, and sequenced
  events.
- Added authenticated REST endpoints and a REST-backed Typer CLI.
- Added unit, API, CLI, and concurrent-claim tests; the recorded Phase 1 run passed
  all 36 tests, including repeated concurrent-claim runs.
- Pushed the Phase 1 initial commit to `main`.

## Phase 2 — MCP integration and real AI-agent connectivity

### Step 0 — Phase 1 verification

**Status:** Complete; packaging findings recorded.

- Inspected the project tree, project brief, README, architecture, decisions, and
  dependency metadata.
- Re-ran the existing tests: 36 passed.
- Verified the `avcs` CLI help and previously smoke-tested FastAPI health/OpenAPI.
- Confirmed Phase 1 has a notices table but no inbox API, contracts, or decisions.
- Found the installed `mcp` dependency resolved to 2.3.0, whose API removed the
  Phase 1-compatible `FastMCP` import. The project also has a top-level `mcp` package
  name collision with the official SDK.
- Editable installation is blocked on this machine because only Python 3.13.7 is
  installed while the project correctly requires Python 3.12. No system Python was
  installed or project runtime constraint weakened.
- Installed clients found: VS Code 1.149.0 and the Claude Code VS Code extension
  2.1.337. The `claude` command is not installed. Official VS Code and Claude Code MCP
  configuration documentation was consulted; actual client connection remains to be
  verified.

### Implementation steps

**Status:** Implemented; automated MCP stdio integration verified. Real client UI
connection remains unverified.

- **Steps 1–4:** Added `agentvcs_mcp` using official MCP SDK v1 stdio, startup config
  and authenticated session binding, eight requested tools plus explicit heartbeat,
  and delegation to the existing REST/service/database/claim engine. Tools do not
  accept arbitrary project or agent IDs.
- `inbox` returns agent-addressed recent event-log entries alongside notices; the
  project does not add a generic chat/message store.
- **Step 5:** Added VS Code Copilot portable `.mcp.json` and Claude Code stdio
  configuration examples in `docs/mcp.md`, with secrets supplied via process
  environment. VS Code 1.149.0 and Claude Code extension 2.1.337 are installed; the
  `claude` CLI is absent. Official configuration docs were checked, but neither GUI
  client connection could be verified here.
- **Step 6:** Added an automated two-agent stdio scenario against a real Uvicorn
  server and shared SQLite file. Agent A claims `src/auth.py`, declares a contract,
  renews and releases; Agent B sees the conflict, claims another file, receives the
  notice, records a decision, then claims `src/auth.py`. The test also races two MCP
  claim calls and asserts exactly one winner.
- **Step 7:** Added config and MCP integration tests covering tool registration,
  successful and contested claims, checking without claiming, inbox, contract,
  decision, brief, release, heartbeat, rejected expired/released heartbeat, missing
  and invalid credentials, invalid project context, cross-agent release denial, and
  REST visibility of MCP-created state.
- **Step 8:** Updated README, architecture, decisions, and `docs/mcp.md`; documented
  migration 002, tools, authentication, environment variables, leases, client
  configuration, demonstration, troubleshooting, and validation limitations.
- Database migration tracking now applies ordered SQL migrations once and records
  schema version 002.
- Full test suite: **42 passed** under the available Python 3.13 environment.
  The critical MCP stdio/concurrency integration passed as part of this run.
- Direct startup without `AGENTVCS_TOKEN` exits with code 2 and a clear stderr
  message. Python 3.12 editable installation remains unverified because this host
  does not have the project-required 3.12 runtime.

## Audit follow-up — Project access hardening

- Added migration 003 with explicit `project_members`; existing agent owners and
  global administrators are backfilled. New projects include their creating
  administrator as a member.
- Added administrator-only human provisioning (token returned once), membership
  grant/list/revoke endpoints, and claim staling on membership revocation.
- Agent registration, agent-owned operations, availability checks, claims/events
  listing, and protected-path listing now verify the authenticated human's project
  membership.
- Added a Python 3.12 GitHub Actions workflow for editable installation and the full
  test suite. This workspace has only Python 3.13.7, so the remote Python 3.12 job
  cannot be claimed as passed until CI runs.
- The full suite now passes **45 tests** under Python 3.13.7, including project
  membership denial, admin provisioning/grant/revocation, claim staling, migration
  backfill, and the existing Phase 1–2 integration coverage.
- Attempted a VS Code host check using an isolated local database and temporary
  `.mcp.json`; active user input interrupted UI interaction before a tool call could
  be verified. Removed the temporary config and database; no real credential was used.
- The real MCP host/UI limitation and the intentionally deferred Phase 3+ roadmap
  remain outstanding; no Git enforcement or dashboard phase was started.

## Phase 3 — Git enforcement and repository integration

**Status:** Implemented and locally tested; Python 3.12 and remote CI execution remain
unverified.

- **Step 0:** Reused the existing SQLite claim, membership, event, REST, MCP, and CLI
  layers. Preserved all pre-existing uncommitted Phase 2 and access-hardening work.
- **Steps 1 and 4:** Added safe Git repository discovery, branch/revision
  validation, staged/worktree/all and revision-range inspection, NUL-delimited
  rename/copy/new/deleted path handling, and merge-tree reconciliation.
- **Step 2:** Added `avcs verify`; it obtains the current agent identity from the
  authenticated human plus configured project/tool/label, checks branch-aware own
  claims, other-agent exclusive overlaps, and protected paths, and emits JSON with
  documented exit codes. Unclaimed changes warn by default and can be made
  violations through `require_claim`.
- **Step 3:** Added idempotent `avcs hooks install` / `uninstall`. Existing regular
  pre-commit hooks are backed up and chained; modified managed hooks, symlinks, and
  external hook paths are not overwritten. Local hooks visibly allow only ledger
  transport failures; CI is fail-closed.
- **Step 5:** Added a PR and reusable `workflow_call` workflow with Python 3.12,
  configuration validation, GitHub variables/secrets, and base-to-head
  verification. GitHub Actions cannot expose repository secrets to standard fork
  PR workflows; identity mapping from PR author to AgentVCS human is not implemented.
- **Step 6:** Added HMAC-verified `push`, `pull_request`, and `delete` webhooks,
  repository association checks, payload and UUID validation, a durable delivery
  registry (migration 004), and transactional deduplication/events. An optional
  freshness timestamp is not treated as authenticated because GitHub's HMAC covers
  only the raw body.
- **Steps 7 and 8:** Added `avcs git status`, `git diff`, and `git reconcile`; updated
  README, decisions, and `docs/git-integration.md` with configuration, usage,
  workflow/webhook setup, and security limitations.
- **Tests added:** Git parsing/diff/reconciliation, ownership and protected-path
  checks, live pre-commit blocking and transfer, hook preservation, webhook HMAC,
  replay deduplication, and workflow configuration.
- **Validation:** The complete pytest suite passes **66 tests** under the available
  Python 3.13 environment. Targeted Phase 3 tests pass (21 tests); the real local
  Git-hook acceptance scenario blocks a conflicting commit and passes after claim
  transfer. CLI help, Git status/diff smoke checks, and `git diff --check` pass.
- **Limitations:** Python 3.12 is the declared project runtime but is not installed
  on this host. The GitHub Actions workflow is validated locally as YAML/configuration,
  not run on GitHub. No real GitHub webhook delivery or hosted AI-client connection
  was available for end-to-end testing.

## Phase 4 — Static analysis and dashboard

**Status:** Implemented and locally tested; Python 3.12 and remote CI execution remain
unverified.

- Added bounded, non-executing Python AST analysis, incremental content-hash caching,
  dependency graphs, cycle-safe blast-radius reports, public-contract snapshots, and
  contract-change notices. Scans reject direct checkout symlinks, skip nested symlinks,
  enforce file/source/graph limits, and do not persist source text.
- Added authenticated analysis and dashboard APIs, an event-log-backed SSE stream,
  and a dashboard for project activity, dependency/impact views, and contract notices.
  Dashboard and stream payloads redact credential-like fields and sanitize embedded
  repository URLs.
- Added MCP tools for repository analysis, dependencies, blast radius, and contract
  changes; `get_brief` includes analysis context while preserving its existing string
  response shape.
- Added migration 005 and documented analysis limits, endpoints, and design in the
  README, architecture/decision/MCP docs, and `docs/phase4-analysis.md`.
- **Validation:** The complete pytest suite passes **75 tests** under Python 3.13.7.
  Focused analysis and MCP stdio tests pass (10 tests); Python compileall,
  `git diff --check`, and dashboard JavaScript syntax validation pass.
- **Limitations:** The project requires Python 3.12, which is not installed on this
  host. Python 3.12 CI, hosted dashboard operation, and real MCP client UI connections
  remain unverified.

## Phase 5 — Predictive coordination and historical intelligence

**Status:** Implemented and locally tested; hosted CI and external client operation
remain unverified.

- Added read-only merge forecasts using validated refs, merge-base and merge-tree
  evidence, changed-line overlap, dependency/contract risk, active claims, and
  deduplicated claim-drift observations. Reports are bounded and throttled; an
  unavailable forecast is not described as a clean merge.
- Added event schema versioning, bounded weighted reliability reports, event
  evidence paging, and historical replay with an explicit historical/incomplete
  state and a 5,000-event reconstruction limit.
- Added situational briefs and coordination risks to REST/MCP, preserved the
  existing `get_brief` string response, and integrated forecast, reliability,
  replay, and coordination-risk views into the dashboard.
- The CLI records authenticated verification outcomes for runs that inspected
  changed files, providing explicit evidence for reliability reports. These reports
  are self-reported rather than independent server-side verification.
- Added authenticated API tests, rename/dependency/line-overlap forecast tests, and
  focused reliability/replay coverage. Updated README, architecture, decisions, MCP,
  and Phase 5 documentation.
- **Validation:** The complete suite passes **88 tests** on Python 3.12.10 in
  `.venv312`. Python compileall, dashboard JavaScript syntax validation, and
  `git diff --check` pass.
- **Limitations:** Forecasts and static dependency signals are advisory and depend
  on the operator-managed checkout and analysis snapshot. Reliability reflects
  recorded events only; it is not an independent judgment of intent or code quality.
  Hosted CI and real Claude Code/Copilot GUI sessions remain unverified.

## Phase 6 — Demo, benchmark, and deployment readiness

**Status:** Implemented and locally tested. Docker, hosted CI, and external MCP host
validation remain unverified.

- Added `demo/sample_project`, a tested FastAPI user service with an explicit
  dependency chain. Its four tests pass independently from the repository root.
- Expanded the shared MCP stdio integration to copy that fixture into a temporary
  repository, create real divergent Git branches, and connect two independent MCP
  client sessions to one isolated API and SQLite database. The scripted scenario
  verifies claims and conflict handling, analysis, non-unknown merge forecasting,
  authenticated `avcs verify`, REST dashboard access, replay, and releases. It is
  driven by scripted tool calls; it is not represented as autonomous AI agents.
- Added `python -m demo.run_demo` as the reproducible entry point. The documented
  command passed.
- Fixed the reviewed medium-severity prompt-injection issue in situational briefs:
  authored claim, decision, notice, and interface-impact text is marked as untrusted
  in structured data and separated into a labeled JSON data block. The response
  schema now exposes `content_safety`, MCP descriptions warn consumers, and a
  regression test covers instruction-like claim, decision, and contract strings.
- Added configurable `demo.benchmark` for authenticated local REST/SQLite event
  reads. An isolated 80-operation run after 10 warmups measured 1.726040 seconds,
  21.5734 ms average, 20.1643 ms median, 31.3124 ms p95, 46.35 operations/second,
  and zero HTTP errors. This in-process smoke result is not a production capacity
  estimate.
- Added a Python 3.12 non-root Docker image, loopback-only Compose example, persistent
  SQLite volume, health check, security/deployment checklist, troubleshooting,
  changelog, and sample/demo runbook. The Python 3.12 GitHub Actions workflow now
  includes the root test suite, sample tests, and benchmark smoke test.
- **Validation:** The complete root suite passes **89 tests** on Python 3.12.10; the
  sample project independently passes **4 tests**; the documented MCP demo passes;
  changed Python files compile; Compose YAML parses; `git diff --check` passes.
  Pytest reports a pre-existing Starlette/httpx deprecation warning.
- **Limitations:** Docker is not installed here, so image build, container health,
  volume persistence, and Compose startup were not tested. Hosted GitHub Actions,
  external MCP UI sessions, production deployment, and networked load testing were
  not run.
