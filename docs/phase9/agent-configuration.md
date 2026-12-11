# Phase 9 Agent Configuration & Client Matrix

Each AI agent runs with an independent human identity, separate bearer token, distinct `AGENTVCS_AGENT_LABEL`, and isolated MCP stdio session.

## MCP Server Configuration (No Hardcoded Tokens)

In each agent's isolated `CODEX_HOME/config.toml` (generated at runtime by `demo/phase9_codex_collab.py`):

```toml
approval_policy = "never"

[mcp_servers.agentvcs]
command = "C:\\path\\to\\.venv312\\Scripts\\python.exe"
args = ["-m", "agentvcs_mcp.server"]
env_vars = [
  "AGENTVCS_TOKEN",
  "AGENTVCS_SERVER_URL",
  "AGENTVCS_PROJECT_ID",
  "AGENTVCS_TOOL",
  "AGENTVCS_AGENT_LABEL",
]
default_tools_approval_mode = "approve"
```

Tokens remain in each agent process environment (`AGENTVCS_TOKEN`) and are never written to `config.toml` or committed files.

## Client Verification Status

| Client | Binary / Version | Transport | Verification Status | Honest Limitations |
|---|---|---|---|---|
| OpenAI Codex CLI | `codex-cli 0.176.0-alpha.10` | MCP stdio | **Verified live** with 3 independent agent identities (`p9-backend`, `p9-frontend`, `p9-qa`) | ChatGPT auth already active in user `~/.codex/auth.json`; headless `codex exec` requires `approval_policy = "never"` and `default_tools_approval_mode = "approve"`. |
| Claude Code | `claude 2.1.341` | MCP stdio | **Not verified live (unauthenticated)** | `claude auth status` reports `loggedIn: false`, `authMethod: none`; configuration pattern matches `docs/claude-code-integration.md`. |
| VS Code Copilot | VS Code GUI / Copilot shim | MCP stdio | **Not verified live (GUI/CLI unavailable)** | Headless verification environment has no signed-in VS Code Copilot GUI chat session; config matches `docs/vscode-copilot-integration.md`. |
