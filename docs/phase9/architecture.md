# Phase 9 Multi-Agent Architecture

AgentVCS Phase 9 validates multi-agent coordination on a multi-tier web application (`demo/phase9_task_manager/`) without modifying the existing coordination engine or `demo/sample_project/`.

## System Topology

```text
Human Project Owner
        |
        v
AgentVCS Coordination Server (FastAPI + WAL SQLite)
        |
        +---------------------+---------------------+
        |                     |                     |
        v (MCP stdio)         v (MCP stdio)         v (MCP stdio)
  Backend Agent          Frontend Agent           QA Agent
   (codex-cli)            (codex-cli)            (codex-cli)
        |                     |                     |
        v                     v                     v
  backend/*.py          frontend/src/*.js     Pytest + Node + Vite
        |                     |                     |
        +----------+----------+---------------------+
                   |
                   v
       Shared AgentVCS Ledger (SQLite WAL + Event Log)
                   |
                   v
    Claims / Contracts / Inbox Notices / Decisions / Analysis
                   |
                   v
          Dashboard & SSE Stream (/dashboard, /stream)
```

## Communication & Data Flow

1. **Identity & Authentication:** Each developer/agent receives a separate human account and bearer token (`POST /humans`, `PUT /projects/{project_id}/members/{human_id}`). The MCP stdio wrapper (`python -m agentvcs_mcp.server`) binds one `agent_id` at startup via `POST /agents/session` using `AGENTVCS_TOKEN`, `AGENTVCS_TOOL`, and `AGENTVCS_AGENT_LABEL`.
2. **Claiming & Conflict Prevention:** Agents call `claim` / `check` / `heartbeat` / `release`. AgentVCS normalizes Windows and POSIX paths, enforces directory-to-child overlap (`backend/` and `backend` both overlap `backend/routes.py`), and serializes exclusive vs shared lease conflicts inside immediate SQLite transactions.
3. **Contract Coordination & AST Analysis Boundaries:** Agents call `declare_interface_change` and `inbox`. When `target` resolves to a Python file or symbol inside the latest Python AST snapshot, `blast_radius` routes notices strictly to active claim holders on dependent Python files. Because the static analyzer parses Python files only, cross-language route contracts (e.g. `target="GET /api/tasks"`) rely on conservative project-wide active-claim notification rather than static JS-to-Python edge resolution.
4. **Visibility:** The operator dashboard (`web/templates/dashboard.html` + `web/static/dashboard.js`) displays live agents, claims, contracts, inbox notices, merge forecasts, coordination risks, and a filterable chronological **Collaboration timeline** over `/dashboard/overview` and `/stream`.
