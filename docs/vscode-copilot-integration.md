# VS Code & GitHub Copilot Integration Guide

## Transport & Startup

VS Code / GitHub Copilot launches `python -m agentvcs_mcp.server` over **stdio** using either:

1. **Copilot portable format** (`.mcp.json` at repository root or `$COPILOT_HOME/mcp-config.json`): uses top-level `"mcpServers"`. See [templates/mcp/vscode-copilot.mcp.json](../templates/mcp/vscode-copilot.mcp.json).
2. **VS Code workspace format** (`.vscode/mcp.json`): uses top-level `"servers"` and supports masked secret prompts (`${input:agentvcs-token}`). See [templates/mcp/vscode-workspace.mcp.json](../templates/mcp/vscode-workspace.mcp.json).

## Configuration Examples

### Workspace `.vscode/mcp.json` (masked prompt input)

```json
{
  "inputs": [
    {
      "id": "agentvcs-token",
      "type": "promptString",
      "description": "AgentVCS human bearer token (stored in VS Code secret input, not committed)",
      "password": true
    }
  ],
  "servers": {
    "agentvcs": {
      "type": "stdio",
      "command": "${workspaceFolder}/.venv/Scripts/python.exe",
      "args": ["-m", "agentvcs_mcp.server"],
      "env": {
        "AGENTVCS_CONFIG": "${workspaceFolder}/.avcs/config.yml",
        "AGENTVCS_TOKEN": "${input:agentvcs-token}"
      }
    }
  }
}
```

*(On Linux/macOS, change `command` to `${workspaceFolder}/.venv/bin/python`.)*

### Copilot `.mcp.json`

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
      },
      "tools": ["*"]
    }
  }
}
```

## Verify Connection

1. First validate outside the IDE: `avcs mcp doctor`.
2. In VS Code, open Command Palette (`Ctrl+Shift+P`), run **Chat: Open Customizations** (or **MCP: List Servers**), and check the **MCP** output channel (`View > Output > MCP`).

## Troubleshooting

- **Python module not found:** Ensure `command` points to the `.venv` Python 3.12 interpreter where `agentvcs` is installed (`mcp>=1,<2`).
- **401 / 403 errors:** Re-enter your token if using `${input:agentvcs-token}` or verify `AGENTVCS_TOKEN` is exported before launching VS Code.

## Safe Removal

Remove the `"agentvcs"` entry from `.vscode/mcp.json`, `.mcp.json`, or `$COPILOT_HOME/mcp-config.json`, then restart MCP servers in VS Code.

## Verification Status

**Configuration validated; interactive GUI execution unverified:** JSON syntax and `agentvcs_mcp.server` stdio tool discovery/calls are verified via automated MCP SDK tests, and templates follow documented VS Code / Copilot schemas; an interactive VS Code Copilot GUI chat tool call has not been executed in this environment.
