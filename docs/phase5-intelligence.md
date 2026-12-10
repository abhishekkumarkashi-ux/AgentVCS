# Phase 5: Predictive coordination and historical intelligence

Phase 5 adds project-scoped intelligence using the existing Git checkout, analysis
snapshots, claims, and immutable event log. Forecasts are advisory; the service
never merges branches or changes the checkout.

## Merge forecasts

The server operator configures `AGENTVCS_REPOSITORIES_ROOT` as described in
[Phase 4 analysis](phase4-analysis.md). The API maps a project ID to its managed
checkout; clients cannot provide a filesystem path. A forecast validates both branch
refs, computes their merge base, compares changed paths and line ranges, and uses
`git merge-tree --write-tree` for native conflict detection when supported. Git
analysis errors and missing refs produce an `unknown` report, never a clean result.

Reports distinguish Git-confirmed conflicts from same-file edits, intersecting
changed line ranges, static dependency overlap, active claims, recorded claim drift,
and public-contract changes from the latest analysis snapshot. A clean same-file
merge is not presented as a Git conflict. Rename and copy records retain both paths.
Recommendations and confidence explain the evidence and its limits. Claim drift
means Git found edits outside an active claim's paths; it is not evidence of intent
or dishonesty. Drift observations are deduplicated by claim, branch head, and paths.

Forecasts are stored per project, retained up to 100, and throttled for five seconds
per source/target pair. Branch refs must be present in the operator-managed checkout;
webhooks do not fetch or update it. Git versions without merge-tree support return
an incomplete/unknown forecast rather than modifying the working tree.

## Reliability evidence

Reliability is derived from immutable, attributed project events over a bounded
period (1–3650 days) and an optional event cursor. Evidence is not inferred from
activity absence. The weighted score is:

`100 * positive_weight / (positive_weight + negative_weight)`

Recorded contract declarations count +1 and recorded verification passes +2.
Attributable verification failures count -3, detected claim drift -4, and explicit
unauthorized attempts -5. Ordinary claim contention, lease expiration, and system
failures are neutral. When no scored events exist, the score is `null`, not zero or
100. The report includes positive, negative, and neutral evidence, confidence,
window, formula, and truncation status. These scores summarize recorded evidence;
they are not a judgment of intent, code quality, or agent trustworthiness.

The CLI records a verification result only when it inspected at least one changed
file. The authenticated report is self-reported by the agent's owner; it records
that a verification was run, but is not an independent server-side re-check.
Repeated checks are separate observations.

The reliability evidence endpoint pages through the agent's project events using
the durable sequence ID. Access requires project membership and that the requested
agent belongs to that project.

## Event replay and schema versions

Migration 006 adds an event schema version (existing rows default to version 1) and
new events use version 2. Replay applies supported event versions to a historical
projection of project, agent, claim, notice, contract, and decision state. It accepts
event ID or timestamp boundaries and a bounded page size. Reconstructed state is
explicitly marked historical; malformed payloads and unsupported versions add
warnings and mark the projection incomplete. A single reconstruction is capped at
5,000 events. Replay reads only the authorized project's event log and does not
reconstruct state from current database rows.

## API

All intelligence routes require bearer authentication and project membership.

| Method | Route | Purpose |
|---|---|---|
| `POST` | `/intelligence/merge-forecasts` | Forecast source branch against target/default branch |
| `GET` | `/intelligence/merge-forecasts` | List recent forecasts |
| `GET` | `/intelligence/merge-forecasts/{forecast_id}` | Retrieve a stored report |
| `GET` | `/intelligence/agents/{agent_id}/reliability` | Summarize weighted evidence |
| `GET` | `/intelligence/agents/{agent_id}/reliability/evidence` | Page through recorded evidence |
| `POST` | `/intelligence/verification` | Record an authenticated CLI verification result |
| `POST` | `/intelligence/replay` | Reconstruct historical project state |
| `POST` | `/intelligence/brief` | Produce a detail-level task brief |
| `GET` | `/intelligence/coordination-risks` | List current claim and dependency risks |

Merge request body:

```json
{
  "project_id": "p_example",
  "source_branch": "feature/auth",
  "target_branch": "main"
}
```

Set `target_branch` to `null` or omit it to use the project's default branch.
Replay boundaries and reliability windows are validated by the API models; see
`/docs` for the complete request and response schemas.

## MCP and dashboard

The MCP server binds the project and agent identity to its authenticated session
and exposes `forecast_merge`, `get_agent_reliability`, `replay_events`,
`get_situational_brief`, and `get_coordination_risks`. Existing `get_brief` retains
its string response and uses the detailed situational brief service.

The dashboard adds merge forecasting, recent forecast history, coordination risks,
agent reliability evidence, and historical replay. It keeps the bearer token in
page memory and sends it only in authorization headers. Reliability lookup accepts
an agent ID shown by the agent monitor. Forecasting uses the server-managed checkout
and is read-only.

## Limitations

- Forecasts are only as current as the operator-managed checkout and latest static
  analysis snapshot. The service does not fetch branches or run CI.
- Line-range and dependency overlaps indicate risk, not guaranteed conflicts.
- Reliability evidence depends on events recorded by AgentVCS and is not an
  independent code-quality or intent assessment.
- Replay is bounded, event-version aware, and may be incomplete for malformed or
  unsupported historical records.
- SQLite is the implemented storage backend; forecast retention is bounded.
