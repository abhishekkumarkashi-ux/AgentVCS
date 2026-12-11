# Multi-Agent Coordination Demonstration

This guide describes AgentVCS's end-to-end multi-agent demonstrations and clearly distinguishes scripted simulation, real MCP client sessions, and autonomous LLM collaboration.

## Run the Backend / Frontend Demonstration

```powershell
python -m demo.multi_agent_demo
```

The demo runs inside a disposable temporary directory (never touching your local `agentvcs.db` or Docker volumes):

1. Starts an isolated FastAPI/SQLite AgentVCS server and initializes a temporary Git project (`src/models.py`, `src/api.py`, `src/frontend.py`, `tests/test_integration.py`).
2. Launches **two independent MCP stdio server subprocesses** (`Codex/backend-agent` and `ClaudeCode/frontend-agent`).
3. Both retrieve their task-scoped situational brief (`get_situational_brief`).
4. Backend Agent A claims `src/models.py` and `src/api.py`; Frontend Agent B claims `src/frontend.py` and `tests/test_integration.py`.
5. Frontend Agent B attempts an uncoordinated claim on `src/api.py` and receives a `contested` conflict naming Backend Agent A.
6. AST dependency analysis (`analyze_repository` + `get_blast_radius`) identifies `src/frontend.py` as statically dependent on `src/api.py`.
7. Backend Agent A declares an interface contract (`declare_interface_change`) adding `role` to `get_user_profile`.
8. Frontend Agent B calls `inbox` and receives the `contract_change` notice.
9. Both agents commit their changes on feature branches, run a read-only merge forecast (`forecast_merge`), and release their claims.
10. `pytest` runs against the integrated project and passes.

## Evidence Boundaries (Do Not Conflate These Categories)

| Category | Artifact / Command | What It Proves |
|---|---|---|
| **Scripted Simulation** | `python -m demo.multi_agent_demo`, `python -m demo.run_demo`, `tests/test_multi_agent_demo.py` | Deterministic end-to-end execution across two real MCP stdio subprocesses, REST, SQLite, AST analysis, and Git. Calls are scripted by Python test code, **not** autonomous LLM decisions. |
| **Real MCP Client Integration** | `codex-cli 0.176.0-alpha.10` (`codex exec` two-session test documented in [MCP_SETUP.md](../MCP_SETUP.md)) | Two independent real AI coding-agent client sessions (`Agent A` and `Agent B`) discovering and invoking AgentVCS MCP tools against a live server. |
| **Autonomous LLM Collaboration** | Not claimed as a standalone unattended benchmark | Real LLM agents were given explicit step-by-step tool prompts during Codex verification; unattended multi-agent problem solving remains human-supervised per AgentVCS design principles. |
