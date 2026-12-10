# AgentVCS Project Audit

> Historical snapshot: this audit scores the Phase 1–2 worktree before Phase 3.
> The Phase 3 follow-up and current verification are recorded in the addendum below;
> the original numeric score has not been recalculated.

**Audit date:** 2026-12-09
**Audited snapshot:** Working tree based on commit `94ea870`; Phase 2 and audit
follow-up changes are present locally and uncommitted.
**Initial score:** **6.2 / 10**
**Revised score after follow-up fixes:** **7.0 / 10**
**Implemented Phase 1–2 slice:** **8.0 / 10**

## Executive summary

AgentVCS has a solid prototype foundation: SQLite-backed atomic claims, leases,
path-overlap handling, a REST API and CLI, plus an MCP stdio adapter that delegates
to the same REST service and database. The automated test suite passes, including
MCP client/server integration and concurrent exclusive-claim coverage.

The initial audit identified a project-isolation defect. The follow-up adds explicit
project membership, administrator provisioning and grant/revoke routes, and access
checks across project-scoped reads and agent operations. Regression tests now verify
that non-members are denied and revoked members' active claims become stale. Existing
agent owners are backfilled during migration 003 to preserve prior access, so
administrators must review the migrated membership list.

The score covers the stated project roadmap, not only the implemented Phase 1–2
slice. Git enforcement, CI integration, live dashboard/SSE, semantic blast-radius
analysis, and the later forecasting/replay features remain unimplemented roadmap
work. Python 3.12 packaging and a real MCP client connection also remain unverified.

## Scorecard

| Area | Weight | Score | Basis |
|---|---:|---:|---|
| Core claim behavior | 20% | 8.5/10 | Atomic transactions, leases, protected paths, overlap handling, and concurrency test |
| Authorization and data isolation | 20% | 7.0/10 | Membership is now required; migrated memberships require administrator review |
| Test coverage and verification | 15% | 9.0/10 | 45 passing tests, including API, CLI, migration, and MCP stdio integration |
| Architecture and maintainability | 10% | 7.5/10 | Service/repository separation, versioned SQLite migrations, MCP reuses REST |
| Documentation and setup | 10% | 7.5/10 | Membership provisioning and phase/runtime/client limitations documented |
| Runtime and operations | 10% | 5.5/10 | Python 3.12 CI added but not run; real client and SQLite deployment limits remain |
| Full-roadmap completeness | 15% | 3.0/10 | Phase 1–2 implemented; later enforcement, dashboard, analysis, and wow features remain |
| **Weighted total** | **100%** | **7.0/10** | **Stronger prototype; Python 3.12/host validation and later roadmap phases remain** |

Scores are a reviewer rubric, not a standardized benchmark. The lower full-roadmap
score reflects unfinished phases rather than a claim that those phases were part of
the current Phase 2 implementation request.

## Findings

### A-01 — High at initial audit; addressed in the current working tree

**Original evidence:** Agent registration and project-scoped read handlers did not
enforce human membership. An isolated local check returned HTTP 200 for claims,
events, and protected paths to a human without a project agent, and HTTP 201 when
that human registered one.

**Fix:** Migration 003 adds `project_members`; project creators are members
automatically, and a global administrator provisions humans and grants or revokes
membership. Membership is checked for agent registration, agent-owned operations,
availability checks, claims/events listing, and protected-path listing. Revocation
stales the member's active and pending claims. See
[core.py](../server/services/core.py),
[routes.py](../server/api/routes.py),
[003_project_members.sql](../server/storage/migrations/003_project_members.sql).

**Verification:** API tests now assert non-members receive 403, members can register,
and revocation denies subsequent claims while staling existing claims. Existing
agent owners and global administrators are backfilled for compatibility; an
administrator should inspect `GET /projects/{id}/members` after upgrading because
the old database cannot distinguish invited agents from self-registered agents.

### A-02 — Medium: target Python runtime has not been validated

The package requires Python `>=3.12,<3.13`, while the available environment has only
Python 3.13.7. A Python 3.12 GitHub Actions job now installs the project and runs the
suite, but no CI result is available yet. See [pyproject.toml](../pyproject.toml),
[tests.yml](../.github/workflows/tests.yml), and [mcp.md](mcp.md).

**Recommendation:** Add a Python 3.12 CI job that performs editable installation,
imports the installed entry points, runs the test suite, and verifies MCP stdio
startup.

### A-03 — Medium: real MCP host integration remains unverified

The MCP tools are exercised through the official SDK's stdio client and server, but
the documented VS Code Copilot and Claude Code configurations have not been tested
from their actual host applications. An isolated VS Code attempt was interrupted by
active UI use before a tool call could be verified; its temporary configuration and
database were removed. The documentation accurately discloses this limitation in
[mcp.md](mcp.md).

**Recommendation:** Before advertising client support, verify one supported host
end-to-end, including token environment propagation, tool approval, and a claim /
release round trip. Keep the current limitation visible until then.

### A-04 — Roadmap: implementation is intentionally incomplete versus the full brief

The current scope includes Phase 1 and Phase 2 work. The project brief still calls
for later enforcement and broader product work, including local/CI Git verification,
GitHub webhook synchronization, live dashboard/SSE, semantic contract blast-radius
analysis, forecast/replay features, and a full real-agent hackathon rehearsal. These
are not represented as delivered in this audit.

**Recommendation:** Continue by the documented phase order, without treating this
Phase 1–2 score as a score for the full roadmap.

## Verified strengths

- The complete test suite passed: **45 passed in 21.57 seconds** under Python 3.13.7.
- Claim operations use SQLite transactions and the suite includes concurrent claim
  coverage.
- MCP tools bind the configured project and authenticated agent session, then call
  the existing REST service rather than introducing a second claim store.
- The MCP integration test checks the two-agent workflow and that MCP-created state
  is visible through REST against the same SQLite database.
- Configuration keeps the bearer token in the process environment; the SDK major
  version is constrained to the API the adapter uses.
- Migration tracking and phase-by-phase implementation notes are present.

## Verification scope and limitations

This was a static review of the project brief, README, architecture, MCP guide,
package metadata, API routes, core service access checks, and tests, plus a full
pytest run and isolated local authorization checks. Follow-up code, migration, test,
documentation, and CI changes were made for A-01 and Python 3.12 CI coverage. This
was not a third-party penetration test, a dependency vulnerability scan, a production
load test, or a real GUI-client validation.

## Phase 3 follow-up

The later Phase 3 implementation adds Git diff verification, managed pre-commit
hooks, a pull-request/reusable GitHub Actions workflow, HMAC-authenticated GitHub
webhooks, and branch reconciliation. The current complete suite passes 66 tests on
the available Python 3.13 runtime. Python 3.12 CI and hosted GitHub workflow execution
remain unverified; webhook delivery and real AI-client integrations have not been
tested against external services. This addendum is not a new independent security
audit or a recalculation of the historical score.

## Current audit — Phase 5

**Audit date:** 2026-12-10

**Audited snapshot:** Local `main` at `97e980b` (`Implement Phase 5 intelligence
features`); worktree was clean during inspection. This commit is one commit ahead of
`origin/main` and has not been pushed.

**Current implementation-maturity score:** **8.1 / 10**

**Test verification:** **88 passed** on Python 3.12.10 (`.venv312`).

### Executive summary

The implementation log now documents Phases 1–5 as implemented, including claims
and access control, MCP, Git enforcement, Python static analysis, a dashboard, and
Phase 5 forecasting/replay/reliability features. The full test suite passed on the
project's declared Python 3.12 runtime during this audit. Phase 5 also has focused
tests for merge conflicts and rename/dependency risks, replay, reliability, API
authorization, and MCP integration.

This is a strong, locally verified implementation, not a production-readiness
certification. Hosted CI and real external MCP/GitHub integrations remain
unverified. Reliability reports include authenticated but self-reported CLI
verification outcomes, and should not be used as objective trust or access-control
decisions.

### Current scorecard

| Area | Weight | Score | Basis |
|---|---:|---:|---|
| Feature and roadmap implementation | 20% | 8.5/10 | All five implementation phases are represented in code, tests, and docs; some hosting/external validation is outstanding |
| Authorization and data isolation | 20% | 8.5/10 | Membership and agent ownership checks are implemented and API-tested; this audit was not a penetration test |
| Correctness and test verification | 15% | 9.0/10 | 88 tests passed on Python 3.12.10, including API, CLI, MCP, Git and intelligence coverage |
| Architecture and data integrity | 15% | 8.0/10 | Shared service layer, ordered migrations, versioned events, and bounded replay/forecast storage |
| Analysis and forecast transparency | 10% | 7.5/10 | Confirmed Git conflicts are separated from advisory signals; forecasts depend on checkout and analysis freshness |
| Documentation and usability | 10% | 8.0/10 | Phase-specific docs, API references, setup instructions, and limitations are maintained |
| Operations and external validation | 10% | 6.0/10 | Python 3.12 is locally verified; hosted CI, real MCP host sessions, and production/load behavior are not |
| **Weighted total** | **100%** | **8.1/10** | **Mature, locally verified implementation with external and trust-evidence limitations** |

This is a reviewer rubric, not a standardized benchmark. The score rates
implementation maturity, not production readiness, security certification, or
individual agent quality.

### Current findings

#### A-05 — Medium: Verification evidence is authenticated but self-reported

The CLI posts its verification outcome to `/intelligence/verification`; the service
checks that the authenticated human owns the project agent and records the result.
The server does not independently reproduce the target repository's local
verification. An authorized agent owner can therefore submit a misleading result,
and repeated runs create separate observations.

This limitation is disclosed in [Phase 5 documentation](phase5-intelligence.md).
Treat reliability scores as summaries of recorded coordination evidence only; do
not use them for authorization, personnel decisions, or claims of intent. If scores
will drive consequential decisions, replace self-reported outcomes with
independently verifiable CI attestations and deduplicate equivalent verification
runs.

#### A-06 — Medium: Hosted and real-client validation remains outstanding

The 88-test suite passes locally on Python 3.12.10, but the hosted GitHub Actions
workflow and real VS Code Copilot/Claude Code MCP sessions have not been verified.
GitHub webhook delivery and deployment behavior against an external service are
also outside this run.

**Recommendation:** Run the configured CI workflow and perform a documented
end-to-end MCP and webhook check in a controlled environment before making external
support or deployment guarantees.

#### A-07 — Low/medium: Forecast and static-analysis evidence is bounded and advisory

Merge forecasts use operator-managed refs; they do not fetch branches, run CI, or
merge. Dependency and line-overlap findings are risk signals, not proof of a
semantic conflict. The documented scan limits and the 5,000-event replay ceiling
bound resource use but also limit coverage.

**Recommendation:** Keep checkout freshness visible to operators and use CI/tests as
the final integration gate.

### Verification performed for this update

- Read the Phase 0–5 implementation history, existing historical audit, current
  Phase 5 documentation, README, and Python runtime constraints.
- Re-ran the complete suite: **88 passed** on Python 3.12.10. Pytest emitted one
  Starlette deprecation warning concerning its `httpx` test client integration.
- Confirmed the repository was clean at commit `97e980b`; local `main` is one commit
  ahead of `origin/main`.
- This review was not a third-party security assessment, dependency audit, external
  integration test, load test, or production deployment review.

## Phase 7 production-readiness audit - initial pre-implementation report

**Audit date:** 2026-12-11
**Audited snapshot:** Local `main` at `bd2f732` (`Complete Phase 6 demo and deployment
readiness`); the worktree was clean at the start of this audit.
**Scope:** Repository structure, project brief, Phase 1-6 documentation, package
metadata, SQLite migrations and initialization, authentication, Docker and Compose,
MCP configuration, GitHub Actions, Git state, full tests, compilation, Docker build,
startup, health, and isolated restart/persistence behavior.

### Verification results

- The repository is clean on `main` and synchronized with `origin/main`.
- Python 3.12.10 is available in `.venv312`.
- The complete root test suite passes: **89 passed**, with one existing Starlette
  test-client deprecation warning.
- Python source, test, CLI, MCP, demo, and action modules compile successfully.
- Docker 29.10.1 and Docker Compose 5.8.1 are available and the Docker daemon is
  running.
- `docker compose config` resolves one loopback-bound API service, one persistent
  named volume, and a non-root UID/GID 10001 container.
- `docker compose up --build -d` successfully built the image and started the
  container.
- The Compose container reached Docker **healthy** status and
  `GET /healthz` returned `{"status":"ok"}`.
- An isolated Docker volume test initialized one administrator and two projects,
  stopped and restarted the container, and retrieved both projects through the
  authenticated `/projects/{project_id}/members` API after restart. The test
  container and isolated named volume were removed afterward.
- Docker logs show normal FastAPI startup and health requests.
- GitHub Actions, external MCP host/UI sessions, real GitHub webhook delivery, and
  real hosted Docker deployment cannot yet be claimed because this audit inspected
  local configuration only.

### Authentication and token lifecycle

**Critical gap: P7-A01 - No administrative token rotation or revocation lifecycle**

The current schema stores one `token_hash` per human, and `avcs init` plus
`POST /humans` generate random high-entropy bearer tokens. The plaintext token is
returned once and is not persisted in application data. However, there is no API or
CLI operation to rotate a human token, revoke a compromised token, or list/reconcile
token records. Revoking a project member also does not remove its bearer credential.
There is no recovery operation for a lost original administrator token beyond
replacing or editing the database manually.

Required implementation:

- Add explicit token lifecycle records or an atomically replaceable current credential
  for each human.
- Implement administrator-only rotation and revocation.
- Record token-created/revoked events without persisting plaintext tokens.
- Add a trusted local recovery command for the initial/lost administrator credential.
- Keep recovery outside unauthenticated HTTP routes and protect it from accidental use.

**Medium gap: P7-A02 - Token fingerprint uses unsalted SHA-256**

Bearer tokens have 32-byte `secrets.token_urlsafe` entropy, so SHA-256 lookup is not
vulnerable to ordinary low-entropy password guessing. It remains preferable to use a
purpose-built password-hash function or keyed credential table for future
compatibility and revocation metadata. Existing behavior must remain compatible
during migration.

### Database and Docker consistency

**High gap: P7-D01 - Host and container database selection is not diagnosed**

`AGENTVCS_DATABASE_PATH` takes precedence over `AGENTVCS_DATABASE_URL`.
The Compose service consistently sets `/data/agentvcs.db`, while host tools use
the URL-based default `sqlite:///./agentvcs.db` unless environment variables are
aligned. No diagnostic command reports the effective database path or whether
host/container configuration is shared. A mismatch can silently create separate
ledger databases.

Required implementation:

- Add an effective database-location diagnostic command.
- Reject or clearly report conflicting host/container configuration.
- Document one canonical Docker path and one canonical host path selection.
- Preserve existing database data and migration behavior.

**Strength: P7-D02 - Migration and restart behavior are sound for the audited case**

`SQLiteRepository.initialize()` creates missing directories, enables WAL, and applies
ordered migrations exactly once using `schema_migrations`. The Compose named volume
survived the isolated stop/start test. The Docker image uses Python 3.12 and runs
as UID/GID 10001.

### MCP and external clients

**Medium gap: P7-M01 - Real external MCP clients remain unverified**

The official MCP SDK stdio integration is locally verified with 89 tests, including
two independently connected scripted sessions. VS Code and Claude Code configuration
examples exist, but this audit did not perform a real VS Code/Copilot or Claude Code
GUI tool call. MCP startup uses the process environment for credentials and binds
project/agent identity at startup, which is suitable for continued verification.

### GitHub CI/CD

**Medium gap: P7-C01 - Hosted CI and Docker validation are locally unverified**

The Python 3.12 tests workflow installs the editable package and runs root tests plus
the sample tests and benchmark smoke test. It does not currently validate:

- Python compilation,
- dashboard JavaScript syntax,
- Docker build or Compose startup,
- configuration/package validation beyond pytest,
- a real hosted GitHub Actions result,
- external MCP clients or real webhook delivery.

The pull-request workflow uses `pull_request` and `workflow_call`, minimum
`contents: read` permissions, and does not use `pull_request_target`. Standard fork
PR behavior and missing repository secrets must remain explicitly documented.

### Operations and security

**High gap: P7-O01 - Readiness, database diagnostics, metrics, and correlation are absent**

`GET /healthz` is liveness-only and does not verify SQLite availability or configured
repository state. There is no `/readyz` or readiness-style endpoint, structured
application logger, request correlation ID, MCP diagnostic endpoint, or basic metrics
endpoint. Operational logs currently rely on framework logging and do not expose
claim-conflict, lease-expiration, API-latency, or database-health counters.

**High gap: P7-O02 - Backup and restore commands are absent**

No SQLite backup/restore implementation or CLI is present. The project should use
SQLite's backup API, integrity verification, timestamped independent test databases,
and documented non-destructive restore steps.

**Medium gaps**

- `GET /dashboard` is public HTML, but its API calls are bearer-authenticated and the
  dashboard requires a token to be entered manually.
- SSE authentication and project membership are implemented, but close/reconnect
  behavior and connection metrics are not observable.
- Error handling does not consistently add correlation identifiers.
- FastAPI/OpenAPI documentation is enabled in its default form; this is acceptable
  for a loopback/internal deployment but should be constrained in internet deployments.
- The HTTP service has no built-in TLS, reverse-proxy/Tailscale requirement, rate
  limiting, or token rotation controls.
- The existing static-analysis and Git limits are documented, but backup,
  disk-growth, log-retention, and supported-workload policies are incomplete.
- No dependency vulnerability scan or third-party penetration test was performed.
- The project uses a one-process SQLite architecture and must not claim horizontal
  scalability.

### Strengths preserved

- Atomic `BEGIN IMMEDIATE` claims and 30-minute leases.
- Project membership allowlists and agent ownership checks.
- SHA-256 token lookup with high-entropy generated bearer tokens.
- Ordered SQLite migrations and migration backfill for legacy membership.
- Official MCP SDK transport and shared REST/storage implementation.
- Git hooks, signed GitHub webhook handling, replay protection, and project isolation.
- Python AST analysis, merge forecast, replay, dashboard/SSE, and bounded histories.
- Non-root Docker image, persistent volume, loopback Compose port, and health check.
- A clean 89-test baseline on the declared Python 3.12 runtime.

### Known limitations to carry forward

- Real VS Code/Copilot and Claude Code GUI sessions are unverified.
- Hosted GitHub Actions and real GitHub webhook delivery are unverified.
- External deployment, TLS, backup, load testing, formal security review, and
  penetration testing remain outstanding.
- Forecasts and static analysis depend on operator-managed checkout freshness.
- Reliability evidence is authenticated and recorded but self-reported.
- SQLite is suitable for the documented single-process deployment, not horizontal
  scaling.

### Recommended implementation order

1. Implement the secure token lifecycle, trusted recovery, and database-location
   diagnostic.
2. Implement readiness, structured operational logs, correlation IDs, and bounded
   metrics.
3. Implement SQLite backup/restore and integrity verification.
4. Extend CI to cover compilation, JavaScript syntax, Docker build/start/persistence,
   package/config validation, and hosted verification.
5. Complete external MCP, webhook, Docker restart, and acceptance verification.
6. Complete release/security documentation and release-candidate review.

## Phase 7 post-implementation verification addendum

- **Authentication & token lifecycle:** Implemented in `007_phase7_tokens_and_audit.sql`,
  `CoreService`, `routes.py`, and `cli/main.py` (`avcs human`, `avcs token`,
  `avcs admin recover-token`). Verified by `tests/test_token_lifecycle.py`.
- **Database & Docker consistency:** Implemented `database_diagnostics()` and
  `avcs db info`. Verified host CLI + Docker volume persistence across stop/restart
  and full container rebuilds in isolated Compose runs.
- **Real MCP client integration:** Verified two real independent **Codex CLI
  (`0.176.0-alpha.10`)** MCP stdio sessions end-to-end against a live local AgentVCS
  server (`get_brief`, `claim`, `declare_interface_change`, contested `claim`, `inbox`,
  `get_ledger`, `release`, follow-up `claim`). Verified Claude Code (`2.1.341`) CLI
  registration (`claude mcp add/list/get`); Claude interactive LLM and VS Code Copilot
  GUI sessions remain externally unverified.
- **Security & observability:** Fixed `OSError` filesystem-path disclosure on
  analysis/forecast routes, added global 500 handler, security headers, `/dashboard`
  CSP, `AGENTVCS_DISABLE_DOCS`, `/events` credential sanitization, `/readyz`,
  admin-only `/metrics`, correlation IDs, structured JSON logging, and SSE caps.
- **Backup & restore:** Implemented `avcs db backup`, `avcs db verify-backup`, and
  `avcs db restore` using SQLite's online `backup()` API and integrity checks.
- **Docker hardening:** Verified `read_only: true`, `cap_drop: [ALL]`,
  `no-new-privileges:true`, non-root `10001:10001`, `/readyz` healthcheck, in-container
  backup, graceful stop, and persistence across restarts.
- **CI/CD:** Extended `.github/workflows/tests.yml` and added manual
  `.github/workflows/release.yml` (no auto-publish). Hosted GitHub Actions execution
  remains unverified until pushed/triggered on GitHub.
- **Acceptance & documentation:** Added `tests/test_acceptance_e2e.py` (16-step E2E
  acceptance test on `demo/sample_project`) and complete Phase 7 root docs.
