# Phase 11 Dashboard — Orchestration Center

`web/templates/dashboard.html` and `web/static/dashboard.js` extend the AgentVCS web UI with an integrated `#orchestration-center` panel alongside existing Phase 4–10 controls.

## UI Components

1. **Goal Submission & Plan List (`#orch-plan-form`, `#orchestration-plans`):** Submit goals for task decomposition, inspect plan states (`pending_approval`, `active`, `paused`, `completed`), and trigger plan activation directly after approval.
2. **Task Dependency Graph (`#orchestration-dag`):** Renders parallel waves and dependency edges in a clean SVG diagram using native SVG DOM construction.
3. **Filtered Task Table (`#orchestration-tasks`):** Displays status, priority, risk level, assigned owner, validation status, and downstream blockers.
4. **Capability & Workload Matrix (`#orchestration-capabilities`):** Shows declared skills, active workload vs `max_concurrent_tasks`, availability, and measured historical counts.
5. **Assignment Recommendations (`#orchestration-recommendations`):** Surfaces top-ranked agents with match explanations for ready tasks.
6. **Approval Queue (`#orchestration-approvals`):** Lets administrators approve or reject pending `plan.execute`, `task.recovery`, `task.reassign`, and `git.merge` actions.
7. **Stalled Alerts & Integration Risks (`#orchestration-recovery`, `#orchestration-risks`):** Highlights lease expiry alerts, coordination conflicts, and contract compatibility warnings.

## Filters & Security

Supported UI filters (`#orch-agent-filter`, `#orch-status-filter`, `#orch-priority-filter`, `#orch-risk-filter`, `#orch-language-filter`) filter displayed tasks dynamically by assigned agent, lifecycle state, priority threshold, risk level, and file language (Python, JavaScript, TypeScript/TSX).

All rendering uses `document.createElement` / `document.createElementNS` and `textContent` with zero `innerHTML` or `eval()` calls, compatible with the strict `script-src 'self'` Content Security Policy.
