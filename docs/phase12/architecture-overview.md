# Phase 12 Validation Architecture Overview

Phase 12 validates the completed Phase 1–11 AgentVCS product against real independent AI agent sessions, isolated Task Manager git checkouts, live headless Chromium UI checks, and fault-injection recovery experiments without altering production data or duplicating core architecture.

## Validated System Components

- **Control Plane:** FastAPI REST API (`server/main.py`, `server/api/routes.py`, `server/api/orchestration_routes.py`) running over SQLite WAL (`001`–`008` migrations) or optional PostgreSQL (`001`–`002`).
- **Orchestration Core:** `OrchestrationService` (`server/orchestration/service.py`), deterministic goal decomposer & Kahn DAG planner (`server/orchestration/planner.py`), and allowlisted subprocess validation sandbox (`server/orchestration/validation.py`).
- **MCP Adapter:** `agentvcs_mcp/server.py` (38 stdio MCP tools binding session `project_id`, `human_id`, and `agent_id` from verified startup configuration).
- **Dashboard:** `web/templates/dashboard.html` and `web/static/dashboard.js` enforcing `script-src 'self'` CSP and pure DOM/SVG rendering.

## Targeted Fixes Identified During Validation

1. **Plan Parallel Wave Metadata in List Queries (`server/orchestration/service.py`):** During headless Chromium dashboard inspection, `list_execution_plans()` returned plans without computed `"waves"`, causing the dashboard plan list to display `0 wave(s)`. Fixed `list_execution_plans()` to compute and return `"waves"` consistently with `get_execution_plan()`.
2. **Task Assignment & Wave Visibility (`web/static/dashboard.js`):** Added agent label resolution (`Assigned: <label> (<tool>)`) and wave counts (`N wave(s)`) to `#orchestration-plans` and `#orchestration-tasks` cards.
