# OpenAI Codex CLI Integration Guide

## Transport & Startup

Codex launches `python -m agentvcs_mcp.server` over **stdio** using `[mcp_servers.agentvcs]` in `~/.codex/config.toml` or project `.codex/config.toml`. Credentials are forwarded via `env_vars` from your active shell environment and are never written to `config.toml`.

## Configuration Example

Template: [templates/mcp/codex.config.toml](../templates/mcp/codex.config.toml)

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

Or register via the Codex CLI:

```powershell
codex mcp add agentvcs -- C:\path\to\.venv\Scripts\python.exe -m agentvcs_mcp.server
# Then add env_vars and default_tools_approval_mode = "approve" in config.toml
codex mcp get agentvcs
```

## Identity & Authentication

1. Provision a human account (`avcs human create --name "Codex Dev"`) and grant project membership (`PUT /projects/{project_id}/members/{human_id}`).
2. Set `AGENTVCS_TOKEN` in your shell before running `codex`.
3. Set `AGENTVCS_PROJECT_ID`, `AGENTVCS_TOOL="codex"`, and a unique `AGENTVCS_AGENT_LABEL` (or configure `.avcs/config.yml`).

## Verify Connection

```powershell
$env:AGENTVCS_TOKEN = "<human bearer token>"
$env:AGENTVCS_SERVER_URL = "http://127.0.0.1:8000"
$env:AGENTVCS_PROJECT_ID = "<project-id>"
$env:AGENTVCS_TOOL = "codex"
$env:AGENTVCS_AGENT_LABEL = "codex-a"
avcs mcp doctor
codex mcp list
```

In non-interactive mode (`codex exec`), pass `approval_policy = "never"` (with `default_tools_approval_mode = "approve"` in `config.toml`) and pipe the prompt via stdin if needed.

## Troubleshooting

- **`MCP tool call requires approval, but approval policy is never`:** Add `default_tools_approval_mode = "approve"` under `[mcp_servers.agentvcs]`.
- **`AGENTVCS_TOKEN must be set`:** Ensure `AGENTVCS_TOKEN` is listed in `env_vars` AND exported in the shell launching `codex`.
- **HTTP 403 on startup:** Confirm the token owner is a member of `AGENTVCS_PROJECT_ID`.

## Safe Removal

```powershell
codex mcp remove agentvcs
```

## Verification Status

**Verified end-to-end (real AI client):** Tested with `codex-cli 0.176.0-alpha.10` using two independent isolated Codex sessions (`Agent A` and `Agent B`) against a live local AgentVCS server, executing `get_brief`, `claim`, `declare_interface_change`, contested `claim`, `inbox`, `get_ledger`, `release`, and follow-up `claim` (12 events recorded on the server).
