# AgentVCS

**Air-traffic control for AI coding agents.**

**Git holds code. AgentVCS holds intent.**

AgentVCS is a coordination service for repositories worked on by multiple AI coding agents or developers. It tracks intended work, detects overlapping claims, records interface changes, and provides a shared, replayable project history.

Git stores source history and detects textual merge conflicts. It does not reserve work before edits begin or provide a shared lease and handoff protocol. AgentVCS adds those coordination signals alongside Git; it does not replace Git, code review, or tests.

It is for teams running multiple coding agents, maintainers coordinating parallel changes, and developers who want a common coordination workflow across CLI, MCP, hooks, and CI.

[![Tests](https://github.com/abhishekkumarkashi-ux/AgentVCS/actions/workflows/tests.yml/badge.svg)](https://github.com/abhishekkumarkashi-ux/AgentVCS/actions/workflows/tests.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/API-FastAPI-009688)](https://fastapi.tiangolo.com/)
[![MCP](https://img.shields.io/badge/integration-MCP-6f42c1)](https://modelcontextprotocol.io/)

> Hosted service: [agentvcs.fly.dev](https://agentvcs.fly.dev/). The current production deployment is release v4; the dashboard is served at /dashboard.

## Contents

- [What AgentVCS does](#what-agentvcs-does)
- [Features](#features)
- [Architecture](#architecture)
- [Coordination workflow](#coordination-workflow)
- [Technology](#technology)
- [Install and run locally](#install-and-run-locally)
- [Configuration](#configuration)
- [Administrator and token management](#administrator-and-token-management)
- [CLI reference](#cli-reference)
- [MCP integration](#mcp-integration)
- [Dashboard](#dashboard)
- [Static analysis and intelligence](#static-analysis-and-intelligence)
- [HTTP API](#http-api)
- [Docker and production](#docker-and-production)
- [Security and data handling](#security-and-data-handling)
- [Development and tests](#development-and-tests)
- [Documentation](#documentation)
- [Limitations](#limitations)

## What AgentVCS does

When several agents edit the same repository, they can unknowingly choose the same files, make incompatible assumptions about an interface, or lose coordination context between sessions. Git helps resolve code changes after they happen, but it does not coordinate intent before work starts.

AgentVCS provides a shared claims ledger. Agents register a session, claim paths with an intent and lease, inspect other work, and publish handoffs and interface changes. The service checks claims atomically and records activity for clients and humans to inspect.

Claims coordinate cooperating clients. They are not filesystem locks and cannot stop a person or process from editing a file outside the AgentVCS workflow.

## Features

| Capability | Description | Availability |
|---|---|---|
| Atomic claims | File and directory-prefix claims in exclusive or shared mode, overlap checks, lease expiry, heartbeats, and owner-checked release | Core |
| Conflict handling | Conflicting exclusive claims are contested; shared/exclusive combinations report coordination warnings | Core |
| Protected paths | Administrators can protect path patterns; claims can wait for administrator approval | Core |
| Identity and membership | Human accounts, agent sessions, project membership, role checks, and agent ownership validation | Core |
| Interface contracts | Claim-associated interface change declarations, contract snapshots, and notices to project members | Core |
| Event history | Ordered events, inbox notices, decisions, ledger reads, and historical replay | Core |
| Git integration | Change verification, pre-commit hook installation, Git reconciliation, and a reusable GitHub Actions workflow | Optional integration |
| MCP integration | Stdio MCP server backed by the same authenticated HTTP service | Optional integration |
| Static analysis | Bounded dependency and API-contract analysis across supported languages | Optional; static/heuristic |
| Coordination intelligence | Briefs, risk summaries, merge forecasts, and event-based reliability evidence | Optional; informational |
| Task orchestration | Plans, dependency-gated tasks, assignment, approvals, progress, review, and allowlisted validation | Optional; human oversight recommended |
| Storage | SQLite by default; PostgreSQL backend via the postgres extra | PostgreSQL optional |

Core coordination and identity capabilities are part of the service. Analysis, intelligence, orchestration, and integrations are additional capabilities and need the relevant project, checkout, or client configuration. Analysis and forecasts provide evidence, not proof of runtime behavior or merge safety. The demos are scripted rather than autonomous-agent benchmarks.

## Architecture

~~~mermaid
flowchart TD
    H[Developer or AI coding agent]
    H --> I[Agent instructions and project config]
    H --> C[avcs CLI]
    H --> M[MCP stdio server]
    H --> G[Git hooks and CI]
    I --> C
    I --> M
    C --> API[FastAPI API]
    M --> API
    G --> API
    API --> S[Coordination and orchestration services]
    S --> DB[Storage interface]
    DB --> SQ[SQLite]
    DB --> PG[PostgreSQL optional]
    S --> A[Static analysis and intelligence]
    API --> D[Dashboard and authenticated SSE updates]
    A --> D
~~~

The CLI, MCP adapter, hooks, and CI use the same API and ledger. FastAPI routes enforce authentication and project access. Service modules implement coordination and analysis. The storage interface selects SQLite or PostgreSQL. The analysis engine reads a server-managed checkout, and the dashboard displays project data and subscribes to live events.

## Coordination workflow

1. Authenticate with a human bearer token and register an agent session.
2. Inspect the ledger, inbox, or a task-scoped coordination brief.
3. Check and claim the files before editing.
4. The service atomically compares the requested paths with active claims.
5. Work in the repository and renew longer leases with heartbeats.
6. Declare interface changes or decisions that affect other work.
7. Run configured verification before handoff.
8. Release the claim with a summary.

After setting AGENTVCS_SERVER_URL and AGENTVCS_TOKEN, a CLI session looks like this:

~~~bash
avcs login
avcs agent register --project-id <project-id> --tool codex --label api-agent
# Use the agent ID returned by registration.
avcs check src/api.py --project-id <project-id> --agent-id <agent-id>
avcs claim src/api.py --project-id <project-id> --agent-id <agent-id> --intent "Add pagination"
avcs status --project-id <project-id>
avcs heartbeat <claim-id> --agent-id <agent-id> --lease-seconds 1800
avcs release <claim-id> --agent-id <agent-id> --summary "Pagination is ready for review"
~~~

A contested claim exits with a failure status. Protected paths can require administrator approval. Claims describe intended ownership; use Git for source history and conflict resolution.

## Technology

- Python >=3.12,<3.13
- FastAPI, Pydantic, Uvicorn, Typer, HTTPX, and the MCP Python SDK
- SQLite WAL and foreign keys; optional PostgreSQL using Psycopg
- Python ast and Tree-sitter JavaScript/TypeScript parsers
- JavaScript dashboard with server-sent events
- Docker / Docker Compose and Fly.io deployment configuration
- Pytest; Node 22 in frontend and JavaScript CI checks

## Install and run locally

### Requirements

Install Python 3.12 and Git 2.38 or later. SQLite is included with Python. Git 2.38+ is recommended for merge-tree based reconciliation.

Clone the repository and install the development extra.

**Windows PowerShell**

~~~powershell
git clone https://github.com/abhishekkumarkashi-ux/AgentVCS.git
cd AgentVCS
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
avcs --version
~~~

**Linux or macOS**

~~~bash
git clone https://github.com/abhishekkumarkashi-ux/AgentVCS.git
cd AgentVCS
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
avcs --version
~~~

Initialize a local database. This creates the database, initial administrator, and first project. The command prints the project ID and administrator token once; store the token securely.

**Windows PowerShell**

~~~powershell
$env:AGENTVCS_DATABASE_PATH = (Join-Path $PWD "agentvcs.db")
avcs init --project-name example-project --human-name Administrator
avcs db info
~~~

**Linux or macOS**

~~~bash
export AGENTVCS_DATABASE_PATH="$PWD/agentvcs.db"
avcs init --project-name example-project --human-name Administrator
avcs db info
~~~

Start the server with the same database path that was used for initialization:

~~~powershell
$env:AGENTVCS_DATABASE_PATH = (Join-Path $PWD "agentvcs.db")
python -m uvicorn server.main:app --host 127.0.0.1 --port 8000
~~~

In another terminal, set the database path and enter the token through a prompt before running avcs login.

PowerShell:

~~~powershell
$env:AGENTVCS_DATABASE_PATH = (Join-Path $PWD "agentvcs.db")
$secureToken = Read-Host "Paste administrator token" -AsSecureString
$env:AGENTVCS_TOKEN = [Net.NetworkCredential]::new("", $secureToken).Password
$env:AGENTVCS_SERVER_URL = "http://127.0.0.1:8000"
~~~

Linux or macOS:

~~~bash
export AGENTVCS_DATABASE_PATH="$PWD/agentvcs.db"
read -rsp "Paste administrator token: " AGENTVCS_TOKEN
export AGENTVCS_TOKEN
printf '\n'
export AGENTVCS_SERVER_URL="http://127.0.0.1:8000"
avcs login
curl -fsS http://127.0.0.1:8000/healthz
curl -fsS http://127.0.0.1:8000/readyz
~~~

Use the same absolute database path for initialization and server processes. A relative SQLite database path is resolved from the process working directory and can otherwise create separate local databases.

## Configuration

### Server settings

Defaults below come from server/config.py. Deployment files may set explicit values.

| Variable | Default | Required | Purpose and security notes |
|---|---|---|---|
| AGENTVCS_ENV | development | No | development, testing, or production. Production applies stricter validation and turns API docs off by default. |
| AGENTVCS_DATABASE_PATH | Unset | No | Direct SQLite file path; takes precedence over AGENTVCS_DATABASE_URL. Use persistent storage in deployments. |
| AGENTVCS_DATABASE_URL | sqlite:///./agentvcs.db | No | SQLite URL or PostgreSQL URL. Keep database passwords out of committed configuration. |
| AGENTVCS_HOST | 127.0.0.1 | No | Runtime bind-host setting; the documented Uvicorn command specifies the address explicitly. |
| AGENTVCS_PORT | 8000 | No | Runtime port setting; the documented Uvicorn command specifies the port explicitly. |
| AGENTVCS_LOG_LEVEL | INFO; WARNING in testing | No | Structured logger level. Do not put credentials or tokens in log messages. |
| AGENTVCS_DISABLE_DOCS | true in production; false otherwise | No | Disables /docs, /redoc, and /openapi.json when true. |
| AGENTVCS_ALLOWED_ORIGINS | Unset (empty) | No | Comma-separated HTTP(S) CORS origins. Wildcard is rejected in production. |
| AGENTVCS_RATE_LIMIT_PER_MINUTE | 600 in production; 0 otherwise | No | Per-process rate limit; 0 disables it. Not shared between machines. |
| AGENTVCS_MAX_SSE_CONNECTIONS | 100 | No | Maximum concurrent event streams per application process. |
| AGENTVCS_HTTP_TIMEOUT | 30.0 seconds | No | CLI HTTP timeout; minimum is one second. |
| AGENTVCS_REPOSITORIES_ROOT | Unset | No | Checkout root. File-backed SQLite defaults to a sibling `repositories` directory for sync and analysis. |
| AGENTVCS_GITHUB_WEBHOOK_SECRET | Unset | No | HMAC secret for GitHub webhooks. Production requires at least 16 characters when set. |
| AGENTVCS_DB_POOL_MIN_SIZE | 1 | No | PostgreSQL connection-pool minimum. |
| AGENTVCS_DB_POOL_MAX_SIZE | 20 | No | PostgreSQL connection-pool maximum. |
| AGENTVCS_DB_POOL_TIMEOUT | 5.0 seconds | No | PostgreSQL pool wait timeout. |

### Client settings

| Variable | Default | Required | Purpose |
|---|---|---|---|
| AGENTVCS_SERVER_URL | http://127.0.0.1:8000 | For remote use | Base URL used by CLI, MCP, and Git verification. |
| AGENTVCS_TOKEN | Unset | For authenticated clients | Human bearer token. Inject through the process environment or a secret manager; never commit it. |
| AGENTVCS_CONFIG | <cwd>/.avcs/config.yml | No | MCP YAML configuration path. |
| AGENTVCS_PROJECT_ID | From MCP YAML or Git configuration | For MCP/Git operations | Existing project ID, not its display name. |
| AGENTVCS_TOOL | custom | No | MCP/Git agent tool name. |
| AGENTVCS_AGENT_LABEL | mcp-agent in MCP; default in Git | No | Stable human-readable session label. |
| AGENTVCS_LEASE_SECONDS | 1800 | No | MCP default lease duration, from 1 to 604800 seconds. |
| AGENTVCS_REQUIRE_CLAIM | false | No | Git verification fails unclaimed edits when true. |
| AGENTVCS_BASE_BRANCH | main | No | Default base branch for avcs git reconcile. |

Git configuration lives in .avcs/config.yml. Start from [templates/config.yml.tmpl](templates/config.yml.tmpl); do not put tokens in it. The server database target priority is explicit database option, AGENTVCS_DATABASE_PATH, AGENTVCS_DATABASE_URL, then ./agentvcs.db. Use avcs db info to inspect the resolved target without creating a database.

## Administrator and token management

Run avcs init against the database the server will use. On a shared service, provision separate human accounts and grant each human project membership. Register each agent session using that human's token.

~~~bash
avcs human create --name "Backend developer"
avcs project add-member --project-id <project-id> --human-id <human-id>
avcs token create --human-id <human-id> --label laptop
avcs token list --human-id <human-id>
avcs token audit
~~~

avcs login validates the current token. Token creation displays plaintext once; token list shows metadata. Rotation revokes the human's active tokens and issues a replacement. Revocation affects a single token. Lifecycle actions are audited.

avcs admin recover-token acts directly on the selected local SQLite or PostgreSQL database; it is not a remote API reset. Non-interactive recovery with --confirm requires an explicit --database target. Verify the target and follow the production maintenance and backup procedure before recovering a production credential.

## CLI reference

The executable entry point is avcs. Run avcs --help or avcs <command> --help for command options.

| Command | Purpose |
|---|---|
| avcs init | Initialize the database, administrator, and first project. |
| avcs login | Validate the token against the configured API. |
| avcs human create, avcs human list | Create and list human accounts. |
| avcs connect | Connect a GitHub repository in one step (create or open project, sync checkout, and analyze). |
| avcs project list | List projects accessible to the authenticated human. |
| avcs project sync | Re-sync a project's GitHub repository checkout and optionally run analysis. |
| avcs project register | Register a project. |
| avcs project members, add-member, remove-member | Manage project membership. |
| avcs agent register | Register or refresh an agent session. |
| avcs claim, check, status, heartbeat, release, events | Claim paths, check availability, and inspect project activity. |
| avcs verify | Verify worktree, staged changes, or a Git revision range against claims. |
| avcs hooks install, uninstall | Manage the AgentVCS pre-commit hook while preserving an existing hook. |
| avcs git status, diff, reconcile | Inspect changes and compare a branch with its base. |
| avcs db info, backup, verify-backup, restore | Diagnose and manage SQLite storage and backups. |
| avcs token list, create, rotate, revoke, audit | Manage human bearer tokens. |
| avcs admin recover-token | Perform trusted local database token recovery. |
| avcs mcp doctor | Diagnose MCP configuration, API authentication, and agent binding. |
| avcs doctor | Run local, database, API, auth, and MCP checks; --strict requires configured services. |

In the dashboard at `/dashboard`, paste your bearer token and a GitHub URL (or `owner/repo`) to open, sync, and analyze a project in one step.

## MCP integration

AgentVCS provides an MCP server over stdio. It uses the same authenticated HTTP API as the CLI. Configure project details in .avcs/config.yml and provide AGENTVCS_TOKEN privately in the MCP process environment.

~~~yaml
server_url: https://agentvcs.fly.dev
project_id: "your-existing-project-id"
tool: codex
label: "backend-agent"
lease_seconds: 1800
~~~

Then validate the setup:

~~~powershell
avcs mcp doctor
python -m agentvcs_mcp.server --check
~~~

The registered tools cover ledger reads, claims/checks, interface changes, inbox, release and heartbeat, decisions, briefs, repository analysis, dependencies and blast radius, contract changes, merge forecasts, reliability evidence, event replay, coordination risks, and task orchestration. See [MCP_SETUP.md](MCP_SETUP.md) and the [MCP templates](templates/mcp/).

Real-client end-to-end verification is documented for Codex CLI. Claude Code and VS Code/Copilot templates are provided, but interactive sessions for those clients are not claimed as verified: [Codex](docs/codex-integration.md), [Claude Code](docs/claude-code-integration.md), [VS Code/Copilot](docs/vscode-copilot-integration.md).

## Dashboard

- Website: [https://agentvcs.fly.dev/](https://agentvcs.fly.dev/)
- Dashboard: [https://agentvcs.fly.dev/dashboard](https://agentvcs.fly.dev/dashboard)
- Local: [http://127.0.0.1:8000/dashboard](http://127.0.0.1:8000/dashboard)

Open `/dashboard` with your AgentVCS bearer token. Choose **Browse my projects**, enter an existing project ID, or connect a public GitHub repository. Opening a GitHub URL requests a checkout sync and static analysis.

| Page | Use |
|---|---|
| `/dashboard` | Find claims by path, agent or intent, check leases and review protected claims as an administrator |
| `/dashboard/analysis` | Inspect the dependency graph, API consumers, contract changes, blast radius and inbox |
| `/dashboard/forecast` | Compare branch pairs, select a matrix cell to prefill a forecast, and filter risks |
| `/dashboard/tasks` | Create plans, review approvals and track task dependencies |
| `/dashboard/history` | Search the 20 most recent events, select a replay point or enter an event ID, and inspect agent reliability |

[Preview the entry page](docs/dashboard-entry.png) or [view the overview with sample data](docs/dashboard-overview.png).

Navigation uses separate HTML documents. Share a page with `?project=<project-id>` to open the same project after authentication. Project membership is checked on the server. The browser exchanges the token for a one-hour session. Sign out on shared machines. Restarting the FastAPI process clears its sessions.

For file-backed SQLite, sync, analysis and forecasts default to a `repositories` directory beside the configured database. Set `AGENTVCS_REPOSITORIES_ROOT` to override this location or when using PostgreSQL or in-memory SQLite. Each checkout lives under its project ID. Forecasts require available Git refs and sufficient history. A shallow, single-branch checkout may lack the requested branch or merge base. The matrix uses the last ten recorded forecasts and never performs a merge.

For an optional local browser check, install Playwright and Chromium in the development environment, then run `python -m demo.dashboard_smoke`. Set `CHROME_PATH` to use an existing Chromium executable. The check creates a temporary database and Git repository and binds a server to loopback.

## Static analysis and intelligence

Supported inputs are Python (.py), JavaScript (.js, .mjs, .cjs), JSX (.jsx), TypeScript (.ts), TSX (.tsx), and OpenAPI 3.x JSON/YAML documents.

The dependency graph includes language imports, selected re-exports and component usage, statically recognizable HTTP calls, FastAPI routes, Pydantic schemas, and OpenAPI endpoint/schema relationships. API-consumer analysis connects frontend requests to declared endpoints. Contract comparison classifies selected endpoint and schema changes. Blast-radius analysis reports related direct/transitive dependencies and claims.

The analyzer does not execute source. Dynamic imports, computed URLs, reflection, generated code, runtime routing, and indirect dependencies may be unresolved. A missing edge does not prove components are independent; a reported edge does not prove runtime use. Analysis is limited to 5,000 files, 1 MB per file, and 50 MB per run. Briefs, merge forecasts, and reliability summaries are heuristics, not guarantees of merge success or agent quality.

## HTTP API

CLI and MCP requests use `Authorization: Bearer <token>`. Dashboard requests can use a restricted browser session. Project endpoints enforce membership and administrator routes require an administrator. The GitHub webhook instead validates its configured HMAC signature. /healthz, /readyz, /, /dashboard, and /static/* are public. OpenAPI docs at /docs and /openapi.json are disabled by default in production and available in development unless disabled.

| Area | Representative routes |
|---|---|
| Health and dashboard | GET /healthz, GET /readyz, GET /dashboard, GET /dashboard/overview, GET /dashboard/activity, GET /stream |
| Identity and access | GET /auth/me, GET /auth/audit, POST /humans, GET /humans, POST /projects, /projects/{id}/members/*, token lifecycle routes |
| Coordination | POST /agents/session, GET /ledger, POST /claims, POST /claims/check, GET /claims, claim heartbeat/release/approval, /contracts, /inbox, /decisions, /events |
| Analysis | POST /analysis, /analysis/graph, /analysis/dependencies, /analysis/api-consumers, /analysis/contracts/*, POST /analysis/blast-radius |
| Intelligence | /intelligence/brief, /intelligence/pre-claim-context, /intelligence/coordination-risks, /intelligence/replay, /intelligence/merge-forecasts, agent reliability routes |
| Orchestration | /orchestration/plans, /orchestration/tasks/*, /orchestration/approvals, /orchestration/risks, /orchestration/recovery |
| Operations and integration | GET /metrics (administrator), POST /webhooks/github (HMAC signature) |

See the route implementations in [server/api](server/api/), the schemas in [server/models/schemas.py](server/models/schemas.py), and the [architecture guide](docs/architecture.md).

## Docker and production

### Docker Compose

The default Compose service binds to host loopback port 8000, listens on container port 8080, stores SQLite in a named persistent volume at /data, and checks /readyz.

~~~bash
docker compose up --build -d
docker compose exec agentvcs avcs init --project-name example-project --human-name Administrator
docker compose exec agentvcs avcs db info
~~~

The image runs as non-root UID/GID 10001 with a read-only root filesystem and dropped capabilities. Initialize the volume once, preserve it across machine replacement, and verify backups.

For the optional PostgreSQL Compose stack, export POSTGRES_PASSWORD through a secret manager or protected environment before starting; the value is intentionally omitted from this example command. Review [compose.prod.yaml](compose.prod.yaml) and [DEPLOYMENT.md](DEPLOYMENT.md) before network exposure. Do not commit database credentials.

### Fly.io

The repository contains fly.toml for the hosted Fly.io deployment. It routes HTTPS to port 8080 and mounts persistent storage at /data; the SQLite database is /data/agentvcs.db. Use the deployment and rollback runbook in [DEPLOYMENT.md](DEPLOYMENT.md). Rolling an image back does not reverse database migrations.

### Backup and recovery

avcs db backup uses SQLite's online backup API; avcs db verify-backup checks a backup. Test restores against a separate database before any production recovery. Keep an encrypted off-volume copy because a backup on the same volume does not protect against volume loss. For PostgreSQL, use PostgreSQL-native dump/restore tools. Follow [BACKUP_RESTORE.md](BACKUP_RESTORE.md) and the [Phase 14 deployment guide](docs/phase14/deployment-guide.md). Never restore over a live database without an approved maintenance procedure.

## Security and data handling

- **Authentication:** High-entropy bearer tokens are issued once. The database stores token hashes and non-secret metadata, not plaintext tokens.
- **Authorization:** Project membership gates project data and actions. Administrator operations require an administrator identity, and agent actions are bound to their authenticated owner.
- **Stored data:** Human/project/agent identities, membership, claims and leases, contracts, decisions, events, analysis metadata/snapshots, and orchestration records.
- **Source code:** Checkouts are operator-managed on the server. Analysis reads source to extract metadata but does not import or execute it; the service stores analysis results, not a Git mirror or source checkout. Webhooks do not clone or refresh repositories.
- **Secrets:** Keep tokens, database URLs with passwords, webhook secrets, and backups out of Git. Inject secrets through process environments or a secret manager and restrict CI/host access.
- **Backups:** Database files include identities, token hashes, claims, and event data. Treat them as confidential and encrypt off-volume copies.
- **Network:** Operators are responsible for TLS termination, access controls, monitoring, persistent storage, and backups.

See [SECURITY.md](SECURITY.md) for the security model and audit summary.

## Development and tests

Install development dependencies and run the full Python suite:

~~~bash
python -m pip install -e ".[dev]"
python -m pytest
~~~

The suite covers API and CLI behavior, claims and concurrency, authentication, database configuration and backups, MCP, Git verification and hooks, webhooks, analysis, intelligence, orchestration, security, and release hardening.

CI also checks Python imports and configuration, JavaScript syntax, the Phase 9 frontend tests/build, sample applications, a benchmark smoke run, PostgreSQL integration (PostgreSQL 16), Docker Compose configuration, image build, and container health/readiness. See [the test workflow](.github/workflows/tests.yml).

## Documentation

- [Getting started](docs/getting-started.md)
- [Installation](docs/installation.md)
- [Configuration](docs/configuration.md)
- [Architecture](docs/architecture.md)
- [Deployment and rollback](DEPLOYMENT.md)
- [Backup and restore](BACKUP_RESTORE.md)
- [Security policy](SECURITY.md)
- [MCP setup](MCP_SETUP.md)
- [Git integration](docs/git-integration.md)
- [Cross-language analysis](docs/phase10/cross-language-analysis.md)
- [OpenAPI contract mapping](docs/phase10/openapi-contract-mapping.md)
- [Intelligence](docs/phase5-intelligence.md)
- [Orchestration](docs/phase11/architecture.md)
- [Codex integration](docs/codex-integration.md)
- [Claude Code integration](docs/claude-code-integration.md)
- [VS Code and Copilot integration](docs/vscode-copilot-integration.md)
- [Multi-agent demo](docs/multi-agent-demo.md)
- [Production verification report](docs/production_verification_report.md)
- [Release process](docs/release-process.md)
- [Known limitations](docs/phase14/known-limitations.md)

## Limitations

- Claims coordinate cooperating users and clients; they do not block direct file edits or replace Git conflict resolution.
- Static analysis is bounded and may miss runtime or dynamic relationships.
- Intelligence results are heuristic evidence, not guarantees or agent-quality scores.
- Rate limiting is in-process and not shared across multiple machines.
- SQLite is the default for single-node persistent deployments; use the PostgreSQL extra for supported multi-process shared storage.
- AgentVCS does not automatically clone repositories or map GitHub actors to human identities.
- GitHub Actions does not provide repository secrets to ordinary fork pull-request workflows.
- Codex has documented real-client verification. Interactive Claude Code and VS Code/Copilot sessions remain unverified; demos use scripted clients.
- No LICENSE file is committed. Select and add a license before external redistribution.

---

AgentVCS coordinates intent around a repository. Git remains the source of truth for code and history.