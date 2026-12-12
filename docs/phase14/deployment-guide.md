# Phase 14 Production Deployment Guide

This guide summarizes verified single-host SQLite and multi-process PostgreSQL deployment paths. Detailed environment variables and token operations live in [DEPLOYMENT.md](../../DEPLOYMENT.md), [BACKUP_RESTORE.md](../../BACKUP_RESTORE.md), and [MCP_SETUP.md](../../MCP_SETUP.md).

## 1. Clean Python 3.12 Deployment (SQLite WAL — Default)

```powershell
# Windows PowerShell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install .

$env:AGENTVCS_DATABASE_PATH = (Join-Path $PWD "agentvcs.db")
avcs init --project-name prod-team --human-name LeadAdmin
# Save the one-time Administrator token safely!
$env:AGENTVCS_TOKEN = "<admin-token>"
$env:AGENTVCS_SERVER_URL = "http://127.0.0.1:8000"
python -m uvicorn server.main:app --host 127.0.0.1 --port 8000
```

```bash
# Linux
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install .

export AGENTVCS_DATABASE_PATH="$PWD/agentvcs.db"
avcs init --project-name prod-team --human-name LeadAdmin
export AGENTVCS_TOKEN="<admin-token>"
export AGENTVCS_SERVER_URL="http://127.0.0.1:8000"
python -m uvicorn server.main:app --host 127.0.0.1 --port 8000
```

Verify readiness and local health:

```powershell
avcs db info
avcs doctor --strict
```

## 2. Hardened Docker Compose Deployment

`compose.yaml` binds loopback `127.0.0.1:8000`, mounts persistent `agentvcs-data:/data`, drops all Linux capabilities (`cap_drop: [ALL]`), enables `read_only: true`, uses UID/GID `10001`, and checks `GET /readyz`.

```bash
docker compose up --build -d
docker compose exec agentvcs avcs init --project-name team-repo --human-name LeadAdmin
curl -fsS http://127.0.0.1:8000/healthz
curl -fsS http://127.0.0.1:8000/readyz
```

For multi-process / shared PostgreSQL deployments, install `agentvcs[postgres]` (and unset `AGENTVCS_DATABASE_PATH`), configure `AGENTVCS_DATABASE_URL=postgresql://...`, and optionally tune `AGENTVCS_DB_POOL_MIN_SIZE` (`1`), `AGENTVCS_DB_POOL_MAX_SIZE` (`20`), and `AGENTVCS_DB_POOL_TIMEOUT` (`5.0`s).

## 3. Backups & Non-Destructive Restores

```powershell
avcs db backup --database "$PWD\agentvcs.db"
avcs db verify-backup .\backups\agentvcs-backup-<timestamp>.db
avcs db restore .\backups\agentvcs-backup-<timestamp>.db --database "$PWD\agentvcs-restored.db" --confirm
```
