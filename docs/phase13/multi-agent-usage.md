# Phase 13 Multi-Agent Onboarding & Usage Guide

## Onboard Three Independent Agents Without Sharing Credentials

Run as the project administrator (`AGENTVCS_TOKEN=<admin-token>`):

```powershell
avcs human create --name "Backend Dev"
avcs human create --name "Frontend Dev"
avcs human create --name "QA Dev"

avcs project add-member --project-id <project-id> --human-id <backend-human-id>
avcs project add-member --project-id <project-id> --human-id <frontend-human-id>
avcs project add-member --project-id <project-id> --human-id <qa-human-id>
avcs project members --project-id <project-id>
```

Each agent terminal/MCP client runs with its **own** environment credentials (never shared across agents):

```powershell
# Backend Agent session
$env:AGENTVCS_SERVER_URL = "http://127.0.0.1:8000"
$env:AGENTVCS_PROJECT_ID = "<project-id>"
$env:AGENTVCS_TOKEN = "<backend-token>"
$env:AGENTVCS_TOOL = "codex"
$env:AGENTVCS_AGENT_LABEL = "backend"
avcs mcp doctor
```

Repeat in isolated shells with `<frontend-token>` (`AGENTVCS_AGENT_LABEL=frontend`) and `<qa-token>` (`AGENTVCS_AGENT_LABEL=qa`). Configure `.codex/config.toml` per [templates/mcp/codex.config.toml](../../templates/mcp/codex.config.toml) so `env_vars` forwards environment tokens without storing secrets on disk.
