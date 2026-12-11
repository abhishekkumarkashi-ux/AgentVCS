# Phase 11 Agent Capability Profiles & Assignment Engine

`OrchestrationService` separates self-declared skills from experimentally measured execution telemetry and ranks eligible agents transparently before atomic task assignment.

## Agent Capability Profiles

Registered per `(project_id, agent_id)` via `PUT /orchestration/agents/{agent_id}/capabilities`:

- **Declared metadata:** `declared_skills`, `max_concurrent_tasks`, `availability_status`, `metadata`.
- **Measured metrics:**
  - `current_workload`: active tasks (`assigned`, `in_progress`, `review`)
  - `active_claims`: open file claims held by the agent
  - `historical_completed_tasks` & `historical_failed_tasks`
  - `task_failure_rate` (`None` until tasks have reached `completed` or `failed`)
  - `avg_task_completion_seconds` (`None` until completed tasks exist)
  - `verification_reliability_score` & `verification_confidence` from `IntelligenceService.reliability_report`.

Unmeasured scores remain `None` rather than synthetic defaults.

## Explainable Assignment Recommendations

`GET /orchestration/tasks/{task_id}/recommend` evaluates every project agent and returns ranked candidates with an explicit rationale:

- `matched_capabilities` vs `missing_capabilities`
- `capability_match_ratio`, `workload_headroom`, and `availability_status`
- File claim conflicts against `IntelligenceService.pre_claim_context` (`other_claim_conflicts`, `own_held_paths`)
- Cross-language dependency / contract risk context
- Historical reliability contribution and remaining `uncertainties`.

## Concurrency-Safe Atomic Assignment

`assign_task()` runs inside `repository.transaction(immediate=True)` and enforces:

1. Plan must be `approved` or `active` and all upstream dependencies must be `completed`.
2. Agent must belong to the project, not be `unavailable`/`offline`, and have `current_workload < max_concurrent_tasks`.
3. Task `relevant_files` must not overlap an active exclusive claim held by a different agent.
4. Normal assignment uses a compare-and-swap SQL update (`WHERE id = ? AND status = 'ready' AND assigned_agent_id IS NULL`), ensuring simultaneous multi-process workers racing for the same task produce strictly one winner and `ConflictError` (`409`) for all others.
5. Reassigning an already `assigned` task to a different agent requires an approved `task.reassign` approval or an explicit `release_to_ready` recovery action.
6. Assigning a task does **not** grant file claims; agents must call `claim` separately.
