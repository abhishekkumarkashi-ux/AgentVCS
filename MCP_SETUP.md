# AgentVCS MCP Client Setup & Integration Guide

`agentvcs_mcp.server` exposes AgentVCS over **stdio** using the official MCP Python SDK (`mcp>=1,<2`). At startup, it reads configuration, authenticates to the AgentVCS REST API using `AGENTVCS_TOKEN`, and binds one project and agent session (`POST /agents/session`). Tool calls never accept caller-supplied `project_id` or `agent_id`.

## Prerequisites

1. A running AgentVCS server (local `uvicorn` or `docker compose up -d`).
2. A provisioned human account granted membership in the target project (`POST /humans` + `PUT /projects/{project_id}/members/{human_id}`).
3. Configuration via environment variables or optional `.avcs/config.yml` (copied from [templates/config.yml.tmpl](templates/config.yml.tmpl) if working from a repo clone; **not required** when all `AGENTVCS_*` environment variables are exported directly, which is recommended for clean `pip install git+...` setups because `templates/` is not packaged inside the wheel):
   - `AGENTVCS_TOKEN` (**required in process environment; never hardcode in config files**)
   - `AGENTVCS_SERVER_URL` (default `http://127.0.0.1:8000`)
   - `AGENTVCS_PROJECT_ID`
   - `AGENTVCS_TOOL` (e.g. `claude_code`, `codex`, `copilot`, `custom`)
   - `AGENTVCS_AGENT_LABEL` (unique per developer/workstation session, e.g. `agent-a`)

> **Important `inbox` Contract Note:** `declare_interface_change` writes `contract_change` notices into `inbox` specifically for other agents holding **active claims** at declaration time (narrowed by static dependencies when analyzed). Agents joining later or holding no active claim must inspect `get_ledger` (`contracts`) or `get_brief` to read declared interface changes.

## Verify Startup Before Connecting a Client

```powershell
$env:AGENTVCS_TOKEN = "<human bearer token>"
$env:AGENTVCS_CONFIG = (Resolve-Path .avcs\config.yml).Path
python -m agentvcs_mcp.server --check
# Or via the CLI:
avcs mcp doctor
```

This validates configuration, `/readyz`, `/auth/me`, and `/agents/session` without printing your bearer token or entering the stdio loop.

## Client Configurations (Templates in `templates/mcp/`)

### 1. OpenAI Codex (`~/.codex/config.toml` or `.codex/config.toml`)

Template: [templates/mcp/codex.config.toml](templates/mcp/codex.config.toml)

```toml
[mcp_servers.agentvcs]
command = "C:\\path\\to\\.venv\\Scripts\\python.exe"
args = ["-m", "agentvcs_mcp.server"]
env_vars = [
  "AGENTVCS_TOKEN",
  "AGENTVCS_CONFIG",
  "AGENTVCS_SERVER_URL",
  "AGENTVCS_PROJECT_ID",
  "AGENTVCS_TOOL",
  "AGENTVCS_AGENT_LABEL",
]
default_tools_approval_mode = "approve"
```

Using `env_vars` instructs Codex to forward `AGENTVCS_TOKEN` from your shell environment into the MCP subprocess without storing credentials in `config.toml`.

### 2. Claude Code (`.mcp.json` / `claude mcp add`)

Template: [templates/mcp/claude-code.mcp.json](templates/mcp/claude-code.mcp.json)

```powershell
$env:AGENTVCS_TOKEN = "<human bearer token>"
$env:AGENTVCS_CONFIG = (Resolve-Path .avcs\config.yml).Path
$python = (Resolve-Path .venv\Scripts\python.exe).Path
claude mcp add --transport stdio --scope project agentvcs -- $python -m agentvcs_mcp.server
claude mcp list
```

### 3. VS Code / GitHub Copilot

- **Copilot portable `.mcp.json` or `$COPILOT_HOME/mcp-config.json`:** see [templates/mcp/vscode-copilot.mcp.json](templates/mcp/vscode-copilot.mcp.json) (top-level `mcpServers` key).
- **VS Code workspace `.vscode/mcp.json`:** see [templates/mcp/vscode-workspace.mcp.json](templates/mcp/vscode-workspace.mcp.json) (uses `servers` + masked `promptString` `${input:agentvcs-token}` so tokens are never committed to Git).

## Client Compatibility Matrix

| Client Name | Configuration Method | Transport | Connection Verified | Tool Execution Verified | Limitations |
|---|---|---|---|---|---|
| **OpenAI Codex CLI (`0.176.0-alpha.10` / `0.177.0-alpha.2.1` / `0.177.1`)** | `~/.codex/config.toml` or `.codex/config.toml` (`env_vars`, `default_tools_approval_mode = "approve"`) | `stdio` | Yes (two- and three-session isolated MCP runs) | Yes (`get_brief`, `claim`, `declare_interface_change`, `inbox`, `get_ledger`, `release`, plus orchestration tools) | Non-interactive `codex exec` requires `approval_policy = "never"` + `default_tools_approval_mode = "approve"` |
| **Claude Code (`2.1.345`)** | `.mcp.json` or `claude mcp add --transport stdio` | `stdio` | Template JSON verified | No (unauthenticated LLM in local env) | `claude auth status` reported `loggedIn: false`; interactive workspace trust & live LLM tool calls unverified |
| **VS Code / GitHub Copilot** | `.mcp.json` (`mcpServers`), `$COPILOT_HOME/mcp-config.json`, or `.vscode/mcp.json` (`servers` + `${input:...}`) | `stdio` | Config templates validated | No (GUI chat session not run) | Interactive VS Code Copilot UI session requires manual GUI testing |
| **Official Python MCP SDK (`mcp>=1,<2`)** | `StdioServerParameters` launching `python -m agentvcs_mcp.server` | `stdio` | Yes (automated suites) | Yes (all 38 tools discoverable and tested) | Scripted SDK client, not an autonomous LLM |

Dedicated client guides:
- [OpenAI Codex CLI Integration](docs/codex-integration.md)
- [Claude Code Integration](docs/claude-code-integration.md)
- [VS Code & GitHub Copilot Integration](docs/vscode-copilot-integration.md)

## Verification Status (Distinguished by Evidence Type)

| Verification Type | Scope & Client | Observed Status |
|---|---|---|
| **Real AI Agent Client Sessions** | **OpenAI Codex CLI (`0.176.0-alpha.10`, `0.177.0-alpha.2.1`, `0.177.1`)** — independent real Codex sessions against live AgentVCS servers | **Verified:** Tested two-session (`Agent A` / `Agent B`) and three-session workflows executing `get_brief`, shared & exclusive `claim`, `contested` rejection, `declare_interface_change`, `inbox` *(when holding an active claim)*, `get_ledger`, `release`, and orchestration plan/task/review calls. |
| **Client CLI Registration Check** | **Claude Code (`2.1.341`)** (`claude mcp add/list/get`) | **Config Verified; LLM Session Not Run:** `claude` is not logged in (`authMethod: none`) in this environment, so live LLM tool execution in Claude Code remains externally unverified. |
| **GUI Chat Session** | **VS Code Copilot UI** | **Not Run:** Interactive VS Code Copilot GUI tool execution was not performed in this environment. |
| **Automated MCP Integration Tests** | Official MCP SDK `stdio_client` (`tests/test_mcp_stdio.py`, `tests/test_acceptance_e2e.py`) | **Verified:** Two independent stdio sessions, tool schema isolation, auth failures, claims, notices, AST analysis, Git verify, forecast, replay, dashboard/SSE, and restart persistence pass. |
| **Scripted Demo** | `python -m demo.run_demo` | **Verified:** Scripted client runner over the sample project (not autonomous LLM agents). |
