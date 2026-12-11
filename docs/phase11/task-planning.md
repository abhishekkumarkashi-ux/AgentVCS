# Phase 11 Task Planning & Goal Decomposition

`server/orchestration/planner.py` converts high-level natural-language goals into deterministic, acyclic task graphs (`execution_plans`, `orchestration_tasks`, `task_dependencies`).

## Task Lifecycle State Machine

`TaskStatus` supports nine states enforced via `ALLOWED_TASK_TRANSITIONS`:

- `proposed`
- `ready`
- `assigned`
- `in_progress`
- `blocked`
- `review`
- `completed`
- `failed`
- `cancelled`

`PlanStatus` supports: `draft`, `pending_approval`, `approved`, `active`, `paused`, `completed`, `cancelled`, `failed`.

## Cycle Detection & Bounds

- `validate_task_dag(tasks)` builds an adjacency graph and runs Kahn topological sorting. Any cycle raises `ValueError("dependency cycle detected involving tasks: ...")`, rejecting plan creation cleanly (`422` over REST).
- `ExecutionPlanCreate` bounds `tasks` to at most 50 entries and `goal` length to prevent oversized plan exhaustion.
- Every task includes: title, description, `acceptance_criteria`, `required_capabilities`, `relevant_files`, `dependencies`, `priority`, `estimated_complexity`, `risk_level`, `status`, `assigned_agent_id`, timestamps, and optional lease metadata.

## Deterministic Goal Decomposition

`decompose_goal(goal, known_files=...)` inspects domain keywords (`database`/`schema`/`task`/`priority`, `backend`/`api`, `frontend`/`ui`, `auth`/`security`, `doc`/`readme`, `docker`/`deploy`) and maps matching project files (`backend/schemas.py`, `backend/routes.py`, `frontend/src/types/`, `frontend/src/api/`, `frontend/src/components/`, `tests/`) into ordered layers:

1. `data_models` (priority 90) & optional parallel `frontend_types` (priority 75)
2. `backend_api` (depends on `data_models`)
3. `frontend_ui` (depends on `backend_api` and `frontend_types` with `dependency_kind="contract"`)
4. `integration_tests` (depends on implemented components)
5. Optional `security_review`, `devops_release`, and `documentation` tasks.

Plans always start in `pending_approval` (when `request_approval=True`) or `draft` and never auto-execute without administrator approval.
