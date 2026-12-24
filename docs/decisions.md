# Decision Log

## 2026-12-09: Python runtime in this workspace

- Status: locally resolved; hosted CI remains unverified
- Decision: The project manifest targets only Python 3.12, as required by the fixed
  stack. This implementation was executed under Python 3.13.7 because 3.12 is absent.
- Initial evidence: Python 3.12 was not installed during the initial implementation;
  that historical validation used Python 3.13.7.
- Follow-up: A Python 3.12 GitHub Actions job now installs the package and runs tests.
  Python 3.12.10 is now available in `.venv312`, and the Phase 5 test run validates
  the target runtime locally. The hosted GitHub Actions job still needs an external
  run.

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

## 2026-12-09: Phase 2 MCP transport and identity

- Status: accepted
- Decision: Use the official Python MCP SDK v1 API over stdio, with `mcp>=1,<2`.
  Name the application package `agentvcs_mcp` so it cannot shadow the SDK's `mcp`
  package.
- Rationale: The current adapter uses `FastMCP`, which is not available in the
  observed SDK 2.3.0 API. MCP tools delegate to the authenticated REST API to retain
  one database and one claim engine.
- Security: Bind project and agent session at server startup using a human bearer
  token. Tool inputs cannot supply agent or project IDs; credentials are read from
  process environment, not committed configuration.

## 2026-12-09: Phase 2 coordination records

- Status: accepted
- Decision: Persist interface contracts and decisions in migration 002, and use the
  existing project notice table to deliver proposed contract changes to other agents
  with active claims.
- Rationale: This adds the required coordination workflow without creating a second
  messaging or claim system. Contract impact remains advisory; semantic dependency
  analysis is deferred to Phase 4.

## 2026-12-09: Project membership authorization

- Status: accepted
- Decision: Projects use an explicit human membership allowlist. Project creators
  are members automatically; a global administrator provisions human tokens and
  grants or revokes project access.
- Rationale: A valid human token or an opaque project ID is not sufficient evidence
  of project authorization. All project-scoped reads, agent registration, and
  agent-owned operations require membership.
- Migration: Existing agent owners and global administrators are backfilled as
  members to preserve established access. Administrators can review and revoke
  membership after upgrading.
- Revocation: Active and pending claims belonging to the removed human become stale
  in the same transaction, so they stop blocking paths immediately.

## Phase 3 Git enforcement and repository integration

- Status: accepted
- Decision: Git inspection uses argv-based Git subprocesses and NUL-delimited
  machine-readable path output. Verification registers the current authenticated
  human's agent session from project/tool/label configuration; callers cannot
  supply an arbitrary agent ID.
- Enforcement: Unclaimed changes warn by default and can be made violations with
  `require_claim`; another agent's active exclusive overlap and protected paths
  without an approved own claim are violations. Local hooks allow only a ledger
  transport outage with an explicit warning; CI remains fail-closed.
- Hooks: Preserve an existing regular pre-commit hook by backing it up and chaining
  it before AgentVCS verification. Refuse external `core.hooksPath` directories,
  symlinks, and modified managed hooks rather than overwriting them.
- Webhooks: Validate GitHub's raw-body `X-Hub-Signature-256` HMAC, supported event
  payloads, repository/project association, and delivery UUID. Persist delivery IDs
  and payload digests transactionally for idempotency/replay deduplication.
- Timestamp: GitHub's signature authenticates the body, not a delivery timestamp.
  `X-AgentVCS-Timestamp` is an optional freshness check only and is not considered
  authenticated. Durable delivery deduplication is the replay defense.
- CI limitation: The configured token/tool/label identify a single verifier
  identity. AgentVCS does not map GitHub PR actors to human tokens; fork PRs also do
  not receive repository secrets in standard `pull_request` workflows.
- Merge analysis: Use `git merge-tree --write-tree` where available (Git 2.38+);
  report it as unavailable instead of modifying the worktree when unsupported.

## Phase 4 static analysis and dashboard

- Status: accepted
- Repository mapping: The server operator configures
  `AGENTVCS_REPOSITORIES_ROOT`; each project's trusted checkout is a direct child
  named by project ID. Analysis endpoints do not accept filesystem paths. Git clone
  and freshness management remain operator responsibilities.
- Analysis: Use the Python standard-library AST and `tokenize` only. Never import or
  execute analyzed modules. Bound scans by file count and source size, ignore common
  generated/build/environment directories, and allow additional repository-relative
  exclusions.
- Incrementality: Persist content hashes plus per-file AST results and rebuild the
  dependency graph from current cached records. Retain at most 50 project snapshots;
  source text is not stored.
- Contract semantics: Compare only public AST symbols; first analysis establishes
  the baseline. Breaking status is deterministic and advisory, and rename matching
  is a static signature heuristic.
- Realtime: SSE polls the existing sequenced event table and uses event IDs for
  reconnection/replay; do not create an in-memory queue or secondary event store.
- Dashboard: Serve a lightweight Jinja2 page and local SVG graph without a build
  pipeline. The UI holds its bearer token in memory only and sends it in request
  headers, not URLs or persistent browser storage.

## Phase 5 predictive coordination and historical intelligence

- Status: accepted
- Forecasting: Use only the operator-managed checkout and argv-based Git commands.
  `merge-tree` is advisory and must not mutate the checkout. Unknown refs or
  unsupported Git behavior must not be reported as a clean merge.
- Risk evidence: Separate confirmed Git conflicts from line, dependency, contract,
  active-claim, and claim-drift signals. A drift observation means an edit fell
  outside a recorded claim; it is not an inference about intent.
- Reliability: Compute a bounded, transparent score from attributed events, report
  neutral events separately, and return no score when there is no scored evidence.
- Replay: Reconstruct historical state from versioned immutable events, cap the
  replay work, and surface malformed or unsupported records as incomplete history.
- Integration: Reuse the same service for REST, MCP, and the dashboard. Do not add a
  separate claim system, persistent event store, or unbounded forecast history.

## Phase 7 production readiness, real MCP integration, and release engineering

- Status: accepted
- Token lifecycle: Migration `007_phase7_tokens_and_audit` adds `human_tokens` and
  `auth_audit_events`, backfilling existing `humans.token_hash` values so existing
  credentials remain valid. Bearer tokens retain 32-byte random entropy with SHA-256
  hash lookup (`human_tokens.revoked_at IS NULL`) and an 8-character non-secret prefix.
  Administrators manage additional tokens, atomic rotation, revocation, and audit logs.
- Admin token recovery: Trusted local recovery (`avcs admin recover-token --confirm`)
  operates directly on the SQLite database and refuses to create an empty database if
  the file is absent; no unauthenticated HTTP reset route or default password exists.
- Database consistency: `AGENTVCS_DATABASE_PATH` overrides `AGENTVCS_DATABASE_URL`,
  resolved to an absolute path. `avcs db info` reports conflicts read-only without
  creating a database or exposing secrets.
- Observability & backups: `/readyz` checks SQLite connectivity and migrations;
  admin-only `/metrics` exposes bounded operational counters; `X-Correlation-ID` and
  JSON logs exclude tokens and payloads. Backups use SQLite's online `backup()` API
  with integrity and foreign-key verification.
- Container hardening: `compose.yaml` uses `read_only: true`, `cap_drop: [ALL]`,
  `no-new-privileges:true`, `/tmp` `tmpfs`, UID/GID `10001`, and `/readyz` healthchecks.

## Multi-page coordination dashboard

- Keep the existing FastAPI process, Jinja2 and local SVG/JavaScript. Native modules let each page load its own controls without adding a build pipeline or relaxing CSP.
- Use an opaque, one-hour browser session to preserve authentication across full document loads. Sessions are process-local. Deploy with one worker or sticky routing. A shared session store would be needed for seamless failover.
- Keep a pending protected extension independent of the agent's active lease. Reuse an identical pending request or an explicitly approved identical request. Changed scope requires a fresh review.
- Separate read-only checkout discovery from task execution. The SQLite sync default is available for analysis and forecasts. Validation retains the explicit checkout configuration requirement.
