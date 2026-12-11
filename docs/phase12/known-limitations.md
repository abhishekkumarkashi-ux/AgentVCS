# Phase 12 Known Limitations & Unverified Items

## External Agent Clients

- **Claude Code (`2.1.345`):** Binary is present locally (`claude --version` succeeds), but `claude auth status` reports `loggedIn: false`. Live autonomous Claude Code multi-agent execution and MCP tool calling remain **UNVERIFIED**. Only MCP template JSON validity (`templates/mcp/claude-code.mcp.json`) was verified.
- **VS Code GitHub Copilot:** Workspace MCP templates (`templates/mcp/vscode-copilot.mcp.json`, `templates/mcp/vscode-workspace.mcp.json`) are valid JSON, but interactive VS Code GUI Copilot Chat agent collaboration remains **UNVERIFIED**.

## Operational & Enforcement Boundaries

- **Turn Orchestration:** In `demo/phase12_codex_validation.py`, human/coordinator review approvals (`POST /orchestration/tasks/{id}/review`) between waves are invoked deterministically by the orchestration harness, matching AgentVCS's human-in-the-loop governance model rather than unattended self-approval.
- **Filesystem Sandboxing:** Claims and task assignments restrict AgentVCS MCP/REST operations and Git verification hooks, not arbitrary local OS writes performed directly outside AgentVCS enforcement paths.
- **Browser UI Environment:** Live headless Chromium CDP validation (`demo/phase12_dashboard_check.mjs`) verified Windows Chrome (`chromium-1248`), whereas CI test runs execute API/CSP/JS-syntax checks without bundling Chromium.
- **License Status:** No `LICENSE` file is committed to the repository; license selection requires repository owner approval.
