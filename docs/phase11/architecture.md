# Phase 11 Architecture — Autonomous Multi-Agent Orchestration

Phase 11 extends AgentVCS from a passive claims ledger and cross-language dependency intelligence engine into an explicit, approval-gated multi-agent orchestration platform without duplicating existing claims, Git verification, or database storage layers.

## Architectural Principles

1. **Reuse Core Primitives:** `OrchestrationService` (`server/orchestration/service.py`) delegates file locking, agent authentication, notices, and project ACLs to `CoreService`, static/OpenAPI dependency analysis to `AnalysisService`, and coordination risk / reliability scoring to `IntelligenceService`.
2. **Task Assignment Is Not File Ownership:** Assigning an orchestration task never creates or bypasses exclusive file claims in `claims` / `claim_paths`. Agents must still acquire explicit claims before modifying shared files.
3. **Human Governance Before Autonomous Execution:** Execution plans default to `pending_approval` and require an administrator-approved, digest-bound `approval_requests` decision (`action_type="plan.execute"`) before activation or assignment.
4. **Dual-Backend Transactional Integrity:** Migrations `008_phase11_orchestration.sql` (SQLite) and `002_phase11_orchestration.sql` (PostgreSQL) define identical normalized schemas across both backends using `repository.transaction(immediate=True)` and compare-and-swap (CAS) SQL updates.

## Core Modules

| Component | Module | Responsibility |
| --- | --- | --- |
| Schemas & State Machine | `server/orchestration/schemas.py` | Task/plan enums, `ALLOWED_TASK_TRANSITIONS`, bounded Pydantic request models |
| DAG Planner | `server/orchestration/planner.py` | Deterministic goal decomposition, Kahn cycle detection, parallel wave computation |
| Validation Sandbox | `server/orchestration/validation.py` | Allowlisted non-shell subprocess runner with secret stripping & output redaction |
| Orchestration Engine | `server/orchestration/service.py` | Capabilities, recommendations, CAS assignment, scheduler, recovery, approvals |
| REST API | `server/api/orchestration_routes.py` | 26 project-scoped endpoints mounted under `/orchestration` |
| MCP Tools | `agentvcs_mcp/server.py` | 16 identity-bound orchestration tools exposing Phase 11 to MCP clients |
| Dashboard UI | `web/templates/dashboard.html`, `web/static/dashboard.js` | Orchestration Center panel, DAG SVG view, filters, approvals, recovery |

## Database Schema Extension

Added in `server/storage/migrations/008_phase11_orchestration.sql` and `server/storage/migrations_postgres/002_phase11_orchestration.sql`:

- `agent_capabilities`
- `execution_plans`
- `orchestration_tasks`
- `task_dependencies`
- `task_assignments`
- `task_progress_events`
- `approval_requests`
- `validation_runs`
- `orchestration_events`
