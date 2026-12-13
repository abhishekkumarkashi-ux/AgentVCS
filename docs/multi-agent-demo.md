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

The harness provisions two distinct human identities and bearer tokens, starts two
independent MCP stdio sessions, renews both claim leases with `heartbeat`, and
inspects the final ledger after release. Run it with:

```powershell
python -m demo.multi_agent_demo
```

## Reproduce with two independent MCP clients

For a real shared server, use two human identities and two separate bearer tokens.
An administrator can create each human with `avcs human create --name "Agent A"`
and `avcs human create --name "Agent B"`, then grant both access using
`avcs project add-member --project-id <project-id> --human-id <human-id>`. Each
command displays a new token once; give each token only to its matching agent and
store it in that client's process environment. Do not reuse the administrator's
token for both agents.

Configure each independent MCP client with the same `AGENTVCS_SERVER_URL` and
`AGENTVCS_PROJECT_ID`, but its own `AGENTVCS_TOKEN`, `AGENTVCS_AGENT_LABEL`, and
`AGENTVCS_TOOL`. Starting each MCP server validates the identity and registers or
refreshes its agent session automatically. See [MCP_SETUP.md](../MCP_SETUP.md) for
client configuration and `python -m agentvcs_mcp.server --check` for a safe startup
check.

1. Both agents call `get_ledger` or `get_situational_brief` to inspect current work.
2. Agent A claims `src/api.py`; Agent B claims `src/frontend.py`. Both should receive
   `status: granted` and distinct claim IDs.
3. Agent B attempts to claim `src/api.py`; expect a `contested` response and inspect
   the reported owner before changing work.
4. Agent A calls `declare_interface_change` with its own `claim_id` while Agent B
   still holds its active claim. Agent B calls `inbox` and checks for the
   `contract_change` notice. The inbox route only sends these notices to agents
   holding active claims at declaration time; later arrivals can inspect
   `get_ledger` (`contracts`) instead.
5. Each agent calls `heartbeat` with its own `claim_id` and a lease duration. The
   default lease is 1,800 seconds; renew before expiry during long work. A claim
   expires if it is not renewed.
6. Each agent calls `release` with its claim ID and a handoff summary.
7. Confirm `get_ledger` shows no active claims and inspect ordered history using
   `avcs events --project-id <project-id> --since 0` as an authenticated project
   member.

Keep the two client processes and tokens isolated. A contested claim is an expected
coordination result, not an authorization failure. The included script is a
deterministic integration demo; it does not claim autonomous LLM collaboration.

## Evidence Boundaries (Do Not Conflate These Categories)

| Category | Artifact / Command | What It Proves |
|---|---|---|
| **Scripted Simulation** | `python -m demo.multi_agent_demo`, `python -m demo.run_demo`, `tests/test_multi_agent_demo.py` | Deterministic end-to-end execution across two real MCP stdio subprocesses, REST, SQLite, AST analysis, and Git. Calls are scripted by Python test code, **not** autonomous LLM decisions. |
| **Real MCP Client Integration** | `codex-cli 0.176.0-alpha.10` (`codex exec` two-session test documented in [MCP_SETUP.md](../MCP_SETUP.md)) | Two independent real AI coding-agent client sessions (`Agent A` and `Agent B`) discovering and invoking AgentVCS MCP tools against a live server. |
| **Autonomous LLM Collaboration** | Not claimed as a standalone unattended benchmark | Real LLM agents were given explicit step-by-step tool prompts during Codex verification; unattended multi-agent problem solving remains human-supervised per AgentVCS design principles. |
