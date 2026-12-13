# PostgreSQL Setup Guide

AgentVCS preserves SQLite as its default backend (`sqlite:///./agentvcs.db` / `AGENTVCS_DATABASE_PATH`). PostgreSQL is enabled optionally via `agentvcs[postgres]` and `AGENTVCS_DATABASE_URL`.

## 1. Install PostgreSQL Extras

```bash
pip install -e ".[postgres]"
```

On Windows PowerShell:

```powershell
.\.venv312\Scripts\python.exe -m pip install -e ".[postgres]"
```

## 2. Configure Database Target

Unset `AGENTVCS_DATABASE_PATH` (if set, it takes precedence and triggers a diagnostic conflict warning) and set `AGENTVCS_DATABASE_URL`:

```bash
export AGENTVCS_DATABASE_URL="postgresql://agentvcs:strong-password@127.0.0.1:5432/agentvcs"
```

```powershell
$env:AGENTVCS_DATABASE_URL = "postgresql://agentvcs:strong-password@127.0.0.1:5432/agentvcs"
```

Inspect resolved configuration without exposing credentials:

```bash
avcs db info
```

`avcs db info` prints sanitized output (`"backend": "postgresql"`, `"effective_database_path": "postgresql://127.0.0.1:5432/agentvcs"`) with username/password removed.

## 3. Initialize Schema & Bootstrap Admin

```bash
avcs init --project-name team-project --human-name Administrator
```

`PostgresRepository` automatically runs idempotent DDL migrations from `server/storage/migrations_postgres/001_all.sql` under advisory lock protection. Store the generated administrator token securely; it is shown once.

## 4. Backup & Recovery

`avcs db backup` / `avcs db restore` explicitly reject `postgresql://` DSNs. Use standard PostgreSQL tooling (`pg_dump` / `pg_restore`) against your database instance:

```bash
pg_dump --format=custom --file=agentvcs-backup.dump "$AGENTVCS_DATABASE_URL"
pg_restore --clean --if-exists --dbname="$AGENTVCS_DATABASE_URL" agentvcs-backup.dump
```

Admin token recovery against PostgreSQL works via:

```bash
avcs admin recover-token --database "$AGENTVCS_DATABASE_URL" --confirm
```
