# AgentVCS Deployment Guide

## Requirements

- **Python:** `>=3.12,<3.13` (verified locally on Python `3.12.10`).
- **Git:** `2.38+` recommended (required for `git merge-tree --write-tree` merge forecasting and reconciliation).
- **Docker / Compose (optional for containerized deployment):** Verified locally with Docker `29.10.1` and Docker Compose `v5.8.1`.

## Database Path Selection

AgentVCS resolves the SQLite database path in `server/config.py` in this exact order:

1. Explicit CLI `--database` option (on `avcs init`, `avcs admin recover-token`, `avcs db ...`).
2. `AGENTVCS_DATABASE_PATH` environment variable (resolved to an absolute path).
3. `AGENTVCS_DATABASE_URL` environment variable (`sqlite:///...`, resolved to an absolute path).
4. Default: `./agentvcs.db` in the current working directory.

Inspect the effective path without creating a database or exposing secrets:

```powershell
avcs db info
```

`avcs admin recover-token --confirm` requires an explicit `--database` path. Run
recovery in the environment that can access the intended database, after verifying
the path with `avcs db info`; a Windows local database is separate from the Fly.io
volume. Do not point a local command at a guessed production path. On Fly.io, use
`flyctl ssh console --app agentvcs --command "avcs db info"` only while the machine
is already started to inspect its database configuration. Recovery itself changes
token records and must be separately approved and backed up first.

If both `AGENTVCS_DATABASE_PATH` and `AGENTVCS_DATABASE_URL` are set to different targets, `avcs db info` flags `configuration_conflict: true` so you do not accidentally read or initialize a separate database.

## Local Development Setup

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"

$env:AGENTVCS_DATABASE_PATH = (Join-Path $PWD "agentvcs.db")
avcs init --project-name my-project --human-name Administrator
$env:AGENTVCS_TOKEN = "<one-time administrator token printed by avcs init>"
$env:AGENTVCS_SERVER_URL = "http://127.0.0.1:8000"

python -m uvicorn server.main:app --host 127.0.0.1 --port 8000
# In another shell with AGENTVCS_TOKEN and AGENTVCS_SERVER_URL set:
avcs login
```

Optional environment variables:

- `AGENTVCS_ENV`: Startup profile (`development` default, `testing`, or `production`). When set to `production`, `load_and_validate_config()` forbids `:memory:` SQLite, weak/placeholder PostgreSQL passwords, wildcard `*` CORS origins, short webhook secrets (`< 16` chars), and conflicting database variables, while defaulting `AGENTVCS_DISABLE_DOCS=true` and `AGENTVCS_RATE_LIMIT_PER_MINUTE=600`.
- `AGENTVCS_REPOSITORIES_ROOT`: Directory containing operator-managed project checkouts as direct children named `<project_id>`.
- `AGENTVCS_GITHUB_WEBHOOK_SECRET`: High-entropy HMAC secret for `POST /webhooks/github`.
- `AGENTVCS_LOG_LEVEL`: `INFO` (default; `WARNING` in `testing`), `DEBUG`, `WARNING`, `ERROR`, `CRITICAL`.
- `AGENTVCS_DISABLE_DOCS`: `true` disables `/docs`, `/redoc`, and `/openapi.json` (default `true` in `production`, `false` in `development`/`testing`).
- `AGENTVCS_RATE_LIMIT_PER_MINUTE`: Bounded sliding-window per-client request limit returning HTTP `429` (`0` default in `development`/`testing`, `600` in `production`; `/healthz` and `/readyz` bypass limits).
- `AGENTVCS_ALLOWED_ORIGINS`: Comma-separated explicit HTTP(S) CORS origins (`*` rejected in `production`; omitted by default).
- `AGENTVCS_MAX_SSE_CONNECTIONS`: Maximum concurrent `/stream` SSE clients (default `100`).
- `AGENTVCS_DB_POOL_MIN_SIZE` / `AGENTVCS_DB_POOL_MAX_SIZE` / `AGENTVCS_DB_POOL_TIMEOUT`: Optional PostgreSQL `psycopg_pool` sizing and wait timeout in seconds (defaults: `1`, `20`, `5.0`).
- `AGENTVCS_HTTP_TIMEOUT`: Optional CLI / MCP HTTP client read timeout in seconds (default `30.0`s; long-running MCP `submit_task_for_review` validation calls allow up to `90.0`s).

## Production PostgreSQL + HTTPS Reverse Proxy Deployment (`compose.prod.yaml`)

For shared multi-agent production teams, `compose.prod.yaml` provisions PostgreSQL 16 on an internal Docker network, builds the AgentVCS image with `AGENTVCS_EXTRAS="[postgres]"` (`AGENTVCS_ENV=production`), and terminates TLS in front of the API using `caddy:2-alpine` ([`deploy/Caddyfile`](deploy/Caddyfile)):

```powershell
$env:POSTGRES_PASSWORD = "<strong-generated-password>"
$env:AGENTVCS_DOMAIN = "agentvcs.example.com"  # or "localhost" for local TLS testing
docker compose -f compose.prod.yaml up --build -d
docker compose -f compose.prod.yaml exec agentvcs avcs init --project-name prod-team --human-name ProdAdmin
```

## Docker Production Deployment

The provided `Dockerfile` and `compose.yaml` run AgentVCS as non-root UID/GID `10001` (`agentvcs`) with:

- Immutable root filesystem (`read_only: true`) and ephemeral `/tmp` `tmpfs`
- `cap_drop: [ALL]` and `no-new-privileges:true`
- Persistent named volume `agentvcs-data` mounted at `/data` (`AGENTVCS_DATABASE_PATH=/data/agentvcs.db`)
- Loopback port binding (`127.0.0.1:8000:8080`) — place behind TLS / reverse proxy / Tailscale before remote exposure
- Readiness-backed health check (`GET /readyz`) and graceful shutdown (`--timeout-graceful-shutdown 15`)

### 1. Start the container

```powershell
docker compose up --build -d
docker compose ps
```

The local Compose port maps host `127.0.0.1:8000` to the container's port `8080`.
The Fly image and service use container port `8080`; health checks must probe that
container port even when the host-side development URL is `http://127.0.0.1:8000`.

### 2. Initialize the shared Docker database (one-time)

Run `avcs init` **inside** the container so it initializes `/data/agentvcs.db` inside the persistent Docker volume rather than creating a separate `./agentvcs.db` on the host:

```powershell
docker compose exec agentvcs avcs init --project-name prod-project --human-name ProdAdmin
docker compose exec agentvcs avcs db info
```

### 3. Connect host CLI and MCP clients

Host operational CLI commands (`avcs login`, `avcs project`, `avcs claim`, `avcs token`, etc.) and `agentvcs_mcp.server` communicate over HTTP with `AGENTVCS_SERVER_URL` (`http://127.0.0.1:8000`) — they never open SQLite directly, so they automatically share the container's database:

```powershell
$env:AGENTVCS_SERVER_URL = "http://127.0.0.1:8000"
$env:AGENTVCS_TOKEN = "<token>"
avcs login
```

> **Warning:** Never run `docker compose down -v` in production; `-v` deletes the `agentvcs-data` volume. Use `docker compose stop`, `docker compose restart`, or `docker compose down` (without `-v`).

## Monitoring & Health Inspection

| Endpoint / Command | Auth | Purpose |
|---|---|---|
| `GET /` | Public | Redirects to `/dashboard` (HTTP 302) |
| `GET /healthz` | Public | Process liveness (`{"status":"ok"}`) |
| `GET /readyz` | Public | SQLite / PostgreSQL connectivity & `schema_migrations` check (`200 ready` / `503 not_ready`) |
| `GET /metrics` | Admin Bearer | Operational counters, latency stats, active claims/agents, SSE count, DB availability |
| `avcs db info` | Local CLI | Effective DB path, conflict detection, WAL mode, applied migrations |
| `avcs mcp doctor` | Local + Token | Validates MCP config, `/readyz`, `/auth/me`, and `/agents/session` |
| `docker compose logs -f agentvcs` | Local Docker | Structured JSON logs with `correlation_id`, method, path, status, latency |

## CI/CD Workflows

- `.github/workflows/tests.yml`: Runs on `push` and `pull_request` with `contents: read` permission. Installs editable `.[dev]` on Python 3.12, runs `pip check`, `compileall`, CLI version smoke checks, template JSON/YAML checks, `node --check web/static/dashboard.js` and `demo/phase12_dashboard_check.mjs`, Task Manager frontend tests/build, root/sample/Task Manager pytest suites, benchmark smoke test, live PostgreSQL 16 service verification (`postgres-verify`), and Docker Compose/image build + `/healthz` + `/readyz` smoke checks.
- `.github/workflows/agentvcs-verify.yml`: Reusable PR verification workflow (`avcs verify --mode all`). Fork PRs do not receive repository secrets; `pull_request_target` is intentionally avoided.
- `.github/workflows/release.yml`: Manual `workflow_dispatch` release-candidate build, PostgreSQL/SQLite wheel content verification, clean-venv import & `/readyz` check, `SHA256SUMS.txt`, and Docker build. Does **not** automatically publish releases.

## Fly.io deployment and rollback

The production Fly app is `agentvcs` in region `iad`, configured by [`fly.toml`](fly.toml).
The public URLs are `https://agentvcs.fly.dev/` and
`https://agentvcs.fly.dev/dashboard`; liveness and readiness are at `/healthz` and
`/readyz`. The image listens on port `8080`, mounts the persistent `data` volume at
`/data`, and uses `/readyz` as its service check. Production uses SQLite at
`/data/agentvcs.db`; do not initialize a second database or change the attached
volume as part of a code deployment.

Only an explicitly approved operator should deploy production. Before deployment,
review the exact commit and `fly.toml`, verify an off-volume backup, then run:

```powershell
flyctl config validate --config fly.toml
flyctl deploy --app agentvcs --config fly.toml
```

After deployment, verify `/healthz`, `/readyz`, `/dashboard`, CLI authentication,
dashboard authentication, and live updates. Fly image rollback redeploys an older
image; it does not undo database migrations, secrets, or current `fly.toml` settings.
List release images, choose the last known-good image, and deploy that exact image:

```powershell
flyctl releases --app agentvcs --image
flyctl deploy --app agentvcs --image <last-known-good-image-reference>
```

Do not run a rollback image against a schema it cannot read. Review schema changes
and current app configuration separately. See [Fly's rollback guide](https://fly.io/docs/blueprints/rollback-guide/).
