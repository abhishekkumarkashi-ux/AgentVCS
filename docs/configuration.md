# Configuration Reference

## Database Path Selection (`server/config.py`)

AgentVCS resolves SQLite storage in strict priority order:

1. Explicit `--database` CLI option (`avcs init`, `avcs admin recover-token`, `avcs db ...`).
2. `AGENTVCS_DATABASE_PATH` (recommended for production/Docker; resolved to an absolute path).
3. `AGENTVCS_DATABASE_URL` (`sqlite:///...`; resolved to an absolute path).
4. Default: `./agentvcs.db` in the current working directory.

Run `avcs db info` to inspect the active database path and flag `configuration_conflict: true` if both `AGENTVCS_DATABASE_PATH` and `AGENTVCS_DATABASE_URL` point to different locations.

`avcs admin recover-token --confirm` requires an explicit `--database` argument.
Recovery operates directly on that database; `AGENTVCS_SERVER_URL` does not select
or connect it to a remote server.

## Environment Variables

| Variable | Component | Default | Description |
|---|---|---|---|
| `AGENTVCS_DATABASE_PATH` | Server, direct CLI | unset | Direct SQLite file path (overrides `AGENTVCS_DATABASE_URL`) |
| `AGENTVCS_DATABASE_URL` | Server, direct CLI | `sqlite:///./agentvcs.db` | SQLite URL (`sqlite:///...`) |
| `AGENTVCS_HOST` | Server config | `127.0.0.1` | Bind host helper |
| `AGENTVCS_PORT` | Server config | `8000` | Bind port helper |
| `AGENTVCS_SERVER_URL` | CLI, MCP, Git verify | `http://127.0.0.1:8000` | Base URL of the running AgentVCS API |
| `AGENTVCS_TOKEN` | CLI, MCP, Git verify | **required** | Human bearer token (never store in config files) |
| `AGENTVCS_CONFIG` | MCP | `<cwd>/.avcs/config.yml` | Path to YAML project config |
| `AGENTVCS_PROJECT_ID` | MCP, Git verify | from YAML | Project ID override |
| `AGENTVCS_TOOL` | MCP, Git verify | `custom` | Agent tool name (`codex`, `claude_code`, `copilot`, etc.) |
| `AGENTVCS_AGENT_LABEL` | MCP, Git verify | `mcp-agent` (MCP) / `default` (Git) | Stable label identifying the agent session |
| `AGENTVCS_LEASE_SECONDS` | MCP | `1800` | Default lease duration (`1`–`604800`) |
| `AGENTVCS_REPOSITORIES_ROOT` | Server (Phase 4–5) | unset | Directory of operator-managed checkouts (`<root>/<project_id>`) |
| `AGENTVCS_GITHUB_WEBHOOK_SECRET` | Server | unset | High-entropy HMAC secret for `POST /webhooks/github` |
| `AGENTVCS_LOG_LEVEL` | Server | `INFO` | Structured logger threshold (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `AGENTVCS_DISABLE_DOCS` | Server | `false` | Set `true` to disable `/docs`, `/redoc`, `/openapi.json` |
| `AGENTVCS_MAX_SSE_CONNECTIONS` | Server | `100` | Maximum concurrent `/stream` SSE connections |
| `AGENTVCS_REQUIRE_CLAIM` | Git verify | `false` | `true` makes unclaimed file edits a verification violation |
| `AGENTVCS_BASE_BRANCH` | Git reconcile | `main` | Default base branch for `avcs git reconcile` |

## Repository `.avcs/config.yml`

Copy [templates/config.yml.tmpl](../templates/config.yml.tmpl) into `.avcs/config.yml` (never put `AGENTVCS_TOKEN` in this file):

```yaml
server_url: http://127.0.0.1:8000
project_id: "p_0123456789abcdef"
tool: codex
label: "backend-agent"
lease_seconds: 1800
require_claim: false
base_branch: main
```
