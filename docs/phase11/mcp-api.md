# Phase 11 REST API & MCP Tool Integration

Phase 11 adds 26 REST endpoints (`server/api/orchestration_routes.py`) and 16 MCP stdio tools (`agentvcs_mcp/server.py`, bringing total discoverable MCP tools to 38).

## REST Endpoints (`/orchestration/...`)

- **Plans:** `POST /orchestration/plans`, `GET /orchestration/plans`, `GET /orchestration/plans/{plan_id}`, `GET /orchestration/plans/{plan_id}/preview`, `POST /orchestration/plans/{plan_id}/activate` (admin), `POST /orchestration/plans/{plan_id}/pause`, `POST /orchestration/plans/{plan_id}/resume`, `POST /orchestration/plans/{plan_id}/cancel`
- **Tasks & Scheduling:** `GET /orchestration/tasks/ready`, `GET /orchestration/tasks/{task_id}`, `GET /orchestration/tasks/{task_id}/recommend`, `POST /orchestration/tasks/{task_id}/assign`, `POST /orchestration/tasks/{task_id}/reject`, `POST /orchestration/tasks/{task_id}/progress`, `POST /orchestration/tasks/{task_id}/validate`, `POST /orchestration/tasks/{task_id}/submit-review`, `POST /orchestration/tasks/{task_id}/review`
- **Capabilities:** `GET /orchestration/capabilities`, `PUT /orchestration/agents/{agent_id}/capabilities`, `GET /orchestration/agents/{agent_id}/capabilities`
- **Recovery & Risks:** `GET /orchestration/recovery`, `POST /orchestration/tasks/{task_id}/recover`, `GET /orchestration/risks`
- **Approvals:** `POST /orchestration/approvals`, `GET /orchestration/approvals`, `POST /orchestration/approvals/{approval_id}/decide` (admin)

## MCP Tools

1. `create_execution_plan`
2. `get_execution_plan`
3. `preview_execution_plan`
4. `approve_execution_plan`
5. `pause_execution_plan`
6. `resume_execution_plan`
7. `cancel_execution_plan`
8. `get_ready_tasks`
9. `get_task_status`
10. `report_task_progress`
11. `submit_task_for_review`
12. `get_agent_capabilities`
13. `recommend_task_assignment`
14. `assign_task`
15. `get_orchestration_risks`
16. `get_recovery_recommendations`

All MCP tools bind `project_id` and `agent_id` from authenticated server startup configuration (`settings.project_id` and registered `agent_id`). Calling `report_task_progress` or `submit_task_for_review` omits `agent_id` and `project_id` from client input schemas to prevent agent impersonation.
