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
