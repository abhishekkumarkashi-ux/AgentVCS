# AgentVCS Backup and Restore Guide

AgentVCS uses SQLite in WAL mode. **Never copy an active database file directly with `cp` or `Copy-Item`** while the server is running, as WAL/SHM sidecar state can produce a corrupt or incomplete snapshot.

All commands below use SQLite's native online `sqlite3.Connection.backup()` API.

## 1. Create a Timestamped Backup

On the host (pointing to the configured database):

```powershell
avcs db backup
# Or specify an explicit directory or file path:
avcs db backup --output C:\backups\agentvcs\
# Optional retention (keeps at least 1 newest verified backup):
avcs db backup --output C:\backups\agentvcs\ --keep 7
```

Inside Docker Compose (writes to `/data/backups/agentvcs-backup-<UTC>.db` on the persistent volume, or pass a mounted backup path):

```powershell
docker compose exec agentvcs avcs db backup
```

`avcs db backup` automatically:

1. Streams a consistent snapshot via SQLite's online backup API to a temporary file.
2. Restricts file permissions (`0o600` on POSIX) and atomically moves it to the timestamped destination.
3. Runs `PRAGMA integrity_check`, `PRAGMA foreign_key_check`, and `schema_migrations` validation.
4. Never overwrites an existing backup file or deletes older backups automatically.

## 2. Verify a Backup Independently

```powershell
avcs db verify-backup C:\backups\agentvcs\agentvcs-backup-20261210T193416Z.db
```

This checks SQLite page integrity, foreign-key integrity, migration table presence, and prints record counts for `humans`, `human_tokens`, `projects`, `agents`, `claims`, and `events`.

## 3. Non-Destructive Restore Testing

Always test restoration into a **separate** target database before touching production:

```powershell
avcs db restore C:\backups\agentvcs\agentvcs-backup-20261210T193416Z.db `
  --database C:\temp\restored-check.db `
  --confirm
avcs db info --database C:\temp\restored-check.db
```

## 4. Production Restore Procedure

1. Stop the AgentVCS server so no writes occur during replacement:
   ```powershell
   docker compose stop agentvcs
   ```
2. Take a safety backup of the current database (if readable) before overwriting:
   ```powershell
   avcs db backup --database <current-db> --output <safe-archive-dir>
   ```
3. Restore the verified backup (`--force` is required to overwrite an existing database file):
   ```powershell
   avcs db restore <verified-backup.db> --database <target-db> --force --confirm
   ```
   (For Docker Compose named volumes, run via a one-off container with the backup directory mounted, e.g. `docker compose run --rm -v C:\backups:/backups:ro agentvcs avcs db restore /backups/<file>.db --force --confirm`.)
4. Restart the service and verify `/readyz`:
   ```powershell
   docker compose start agentvcs
   curl.exe http://127.0.0.1:8000/readyz
   ```

`restore` automatically opens the restored file through `SQLiteRepository`, ensuring WAL mode is enabled and any newer schema migrations apply cleanly if restoring an older backup. All existing human tokens, token hashes, revocation state, projects, agents, claims, and event history remain valid.

## 5. PostgreSQL Production Backup & Restore (`compose.prod.yaml`)

When running with PostgreSQL 16 (`AGENTVCS_DATABASE_URL`), use `pg_dump` / `pg_restore` in custom archive format (`-Fc`):

```bash
docker compose -f compose.prod.yaml exec -T postgres \
  pg_dump -U "${POSTGRES_USER:-agentvcs}" -Fc "${POSTGRES_DB:-agentvcs}" > agentvcs-pg-backup.dump

# Restore into an isolated verification DB or stopped production target:
docker compose -f compose.prod.yaml exec -T postgres \
  pg_restore -U "${POSTGRES_USER:-agentvcs}" --clean --if-exists -d "${POSTGRES_DB:-agentvcs}" < agentvcs-pg-backup.dump
```
