# Claude Code Integration Guide

## Transport & Startup

Claude Code starts `python -m agentvcs_mcp.server` over **stdio** via `.mcp.json` (project scope) or `~/.claude.json` (user scope). `AGENTVCS_TOKEN` is supplied via process environment variables and never hardcoded in `.mcp.json`.

## Configuration Example

Template: [templates/mcp/claude-code.mcp.json](../templates/mcp/claude-code.mcp.json)

```json
{
  "mcpServers": {
    "agentvcs": {
      "type": "stdio",
      "command": "${AGENTVCS_PYTHON}",
      "args": ["-m", "agentvcs_mcp.server"],
      "env": {
        "AGENTVCS_CONFIG": "${AGENTVCS_CONFIG}",
        "AGENTVCS_TOKEN": "${AGENTVCS_TOKEN}"
      }
    }
  }
}
```

Or register using the Claude Code CLI:

```powershell
$env:AGENTVCS_TOKEN = "<human bearer token>"
$env:AGENTVCS_CONFIG = (Resolve-Path .avcs\config.yml).Path
$python = (Resolve-Path .venv\Scripts\python.exe).Path
claude mcp add --transport stdio --scope project agentvcs -- $python -m agentvcs_mcp.server
claude mcp list
```

## Identity & Authentication

- Create a human token (`avcs human create`) and add the human to your project (`PUT /projects/{project_id}/members/{human_id}`).
- Set `AGENTVCS_TOKEN` in the terminal environment before starting Claude Code, and configure `project_id`, `tool: claude_code`, and `label` in `.avcs/config.yml` (or env overrides).

## Verify Connection

```powershell
avcs mcp doctor
claude mcp get agentvcs
```

When prompted in an interactive Claude Code session, approve the project-scoped `.mcp.json` server from a trusted workspace.

## Troubleshooting

- **`Pending approval` or `Not checked (folder not trusted)`:** Open `claude` in the workspace and trust the project folder, then approve the `agentvcs` MCP server.
- **Startup fails with exit code 2:** Run `python -m agentvcs_mcp.server --check` in the same environment to inspect config/auth errors without starting stdio.

## Safe Removal

```powershell
claude mcp remove agentvcs
# Or specify scope: claude mcp remove agentvcs -s project
```

## Verification Status

**Config registration verified; live LLM tool execution unverified:** `claude mcp add`, `claude mcp list`, and `claude mcp get` were executed against `Claude Code 2.1.341`. Because `claude auth status` reported `loggedIn: false` (`authMethod: none`) in this environment, an interactive authenticated Claude Code LLM tool session has not been executed here.
