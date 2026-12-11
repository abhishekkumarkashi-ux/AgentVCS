# Phase 11 Dependency-Aware Execution Scheduler

The execution scheduler in `server/orchestration/service.py` and `server/orchestration/planner.py` coordinates multi-wave execution while preserving plan governance, dependency ordering, and project isolation.

## Parallel Waves & Execution Preview

`GET /orchestration/plans/{plan_id}/preview` returns a read-only schedule before or during execution:

- **Parallel waves:** Computed via `compute_parallel_waves()`, grouping dependency-free tasks into topological waves sorted by descending priority and title.
- **Recommended owners:** Preloads `list_agent_capabilities()` once per plan preview to score tasks in $O(\text{tasks} + \text{agents})$ DB sweeps instead of nested $N^2$ scans.
- **Blocking dependencies & integration checkpoints:** Identifies downstream consumers anchored on `contract` or `integration` edges.
- **Honest timing:** Explicitly omits wall-clock duration estimates unless derived from historical task completion metrics.

## Scheduling Guarantees

- `_sync_plan_readiness()` promotes `proposed` tasks to `ready` only once their plan is `active` and every `depends_on_task_id` has status `completed`.
- Attempting to assign a task whose upstream dependencies are incomplete raises `ConflictError` (`409`).
- **Plan controls:** Administrators or project members can pause (`POST /orchestration/plans/{plan_id}/pause`), resume (`POST /orchestration/plans/{plan_id}/resume`), or cancel (`POST /orchestration/plans/{plan_id}/cancel`) an active plan. Pausing blocks ready-task listing for dispatch and prevents new task assignments (`409`) until resumed.
- **Completion propagation:** When every task in a plan reaches `completed` (or terminal states), plan status transitions automatically to `completed`.
