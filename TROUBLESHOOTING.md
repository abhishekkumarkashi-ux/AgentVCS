# AgentVCS Troubleshooting Guide

## Quick Unified Diagnostic

Run the unified diagnostic command first to inspect Python/Git versions, database path & migrations, API `/healthz` and `/readyz`, token authentication, and MCP configuration without exposing secrets:

```powershell
avcs doctor
# Exit non-zero if the API is unreachable or token/MCP env is missing:
avcs doctor --strict
```

## Database & Configuration

- **Host CLI and Docker container appear to have different projects/tokens:**
  - Run `avcs db info` on the host and `docker compose exec agentvcs avcs db info` in the container.
  - Ensure `avcs init` was run **inside** the container (`docker compose exec agentvcs avcs init`) if the server runs in Docker, and ensure host operational commands set `AGENTVCS_SERVER_URL=http://127.0.0.1:8000` (they talk to the API, not local `./agentvcs.db`).
- **`configuration_conflict: true` in `avcs db info`:**
  - Both `AGENTVCS_DATABASE_PATH` and `AGENTVCS_DATABASE_URL` are set to different paths. `AGENTVCS_DATABASE_PATH` wins; unset one or point both to the same SQLite file.

## Authentication & Token Recovery

- **HTTP 401 `Invalid bearer token`:**
  - Verify `AGENTVCS_TOKEN` is set in the active shell/process without trailing whitespace or quotes, and has not been revoked (`avcs token list --human-id <id>`).
- **Lost initial administrator token:**
  - Run the trusted local recovery command against the database:
    - Host: `avcs admin recover-token --database <exact-local-db-path> --confirm`
    - Docker: `docker compose exec agentvcs avcs admin recover-token --database /data/agentvcs.db --confirm`
  - `--confirm` requires an explicit `--database`; a local database or `AGENTVCS_SERVER_URL` does not select the remote production database. Production recovery requires a separately approved, backed-up maintenance procedure.
  - Store the printed token immediately; it is shown once and revokes prior admin tokens by default.
- **HTTP 403 `human is not a member of this project`:**
  - Grant membership with an admin token: `avcs project add-member --project-id <project-id> --human-id <human-id>` (or inspect current members via `avcs project members --project-id <project-id>`).
- **HTTP 503 `Database temporarily unavailable` or `/readyz` `not_ready`:**
  - Verify the SQLite file or PostgreSQL instance is online and readable, check `avcs db info` for configuration conflicts, and ensure no other non-WAL exclusive lock holds the database.

## MCP Integration

- **MCP client fails to start AgentVCS:**
  - Run `python -m agentvcs_mcp.server --check` or `avcs mcp doctor` with the same environment variables (`AGENTVCS_TOKEN`, `AGENTVCS_CONFIG` / `AGENTVCS_PROJECT_ID`, `AGENTVCS_SERVER_URL`).
  - Confirm `command` points to the Python 3.12 virtual environment where `agentvcs` is installed (`mcp>=1,<2`).
- **Codex rejects MCP calls in `exec` mode (`MCP tool call requires approval`):**
  - Set `default_tools_approval_mode = "approve"` under `[mcp_servers.agentvcs]` in `config.toml` (see [templates/mcp/codex.config.toml](templates/mcp/codex.config.toml)).
- **Agent B sees empty `inbox` after Agent A calls `declare_interface_change`:**
  - `declare_interface_change` sends `contract_change` notices to other agents who currently hold **active claims** (and narrows recipients using static dependencies if an analysis snapshot exists). Agents without active claims should check `get_brief` or `get_ledger` (`contracts`).

## Docker & Health Checks

- **Container stays `unhealthy` or `/readyz` returns 503:**
  - Inspect `docker compose logs agentvcs`. Ensure the `/data` volume is writable by UID/GID `10001` and no incompatible lock holds `/data/agentvcs.db`.
- **`avcs db backup` or `restore` fails:**
  - Never copy `.db` files manually while the server runs. Use `avcs db backup` (uses SQLite's online backup API). For `restore` onto an existing file, stop the server first and pass `--force --confirm`.

## Analysis & Merge Forecasts

- **HTTP 503 `repository analysis is not configured on this server`:**
  - Set `AGENTVCS_REPOSITORIES_ROOT` and place a checkout directly under `<root>/<project_id>`.
- **Merge forecast returns `status: unknown`:**
  - Confirm Git `2.38+` is installed (`git merge-tree --write-tree`) and both `source_branch` and `target_branch` exist in the operator-managed checkout.
