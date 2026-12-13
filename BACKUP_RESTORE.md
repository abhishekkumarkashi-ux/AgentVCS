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

## 3. Independent off-volume copy for Fly.io SQLite

`avcs db backup` uses SQLite's online backup API, so WAL contents are included
consistently while the server is live. Do not use `cp`, `Copy-Item`, or SFTP to
copy `/data/agentvcs.db` directly. The command below first creates a unique,
verified snapshot on `/data/backups` (the Fly volume), then downloads that snapshot
to an access-controlled, BitLocker-encrypted local backup directory. It does not
upload production data to another provider. The selected Machine must already be
started; do not start or restart production just to run this procedure.

```powershell
# Review `flyctl machines list --app agentvcs` and set the ID of its started app Machine.
$machine = "<started-machine-id>"
$backupDir = Join-Path $env:USERPROFILE "AgentVCS-Backups"
New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
$name = "agentvcs-backup-$((Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')).db"
$remotePath = "/data/backups/$name"
$localPath = Join-Path $backupDir $name
$backupCommand = "avcs db backup --database /data/agentvcs.db --output $remotePath"

flyctl ssh console --app agentvcs --machine $machine --command $backupCommand
flyctl ssh sftp get --app agentvcs --machine $machine $remotePath $localPath
avcs db verify-backup $localPath
Get-FileHash -Algorithm SHA256 -LiteralPath $localPath
```

The backup command returns `integrity_check`, `foreign_key_check`, migrations,
record counts, and the source path. Review the migration list against the expected
release schema before accepting the copy. The production baseline verified on
2026-12-13 had migrations `001` through `008`; a future release may add versions.
The verifier prints record counts, so keep its output and the database file private.
The database stores token hashes rather than plaintext bearer tokens, but the file
still contains production identities, claims, and event data and must be treated
as confidential. Store copies only on encrypted, access-controlled media; do not
place them in the repository or a public/cloud destination without approval.

Fly's SFTP `get` command refuses to overwrite an existing local file. Keep multiple
dated copies and periodically test one as described below. The on-volume source
backup may be retained until a verified off-volume copy exists; do not prune or
replace the production backup as part of this procedure.

## 4. Non-Destructive Restore Testing

Always test restoration into a **separate** target database before touching production:

```powershell
avcs db restore C:\backups\agentvcs\agentvcs-backup-20261210T193416Z.db `
  --database C:\temp\restored-check.db `
  --confirm
avcs db verify-backup C:\temp\restored-check.db
avcs db info --database C:\temp\restored-check.db
```

Use a new, empty target path. `restore` verifies the source first, restores through
SQLite's online backup API, enables WAL, applies the migrations in the installed
AgentVCS release, and verifies the result. Compare both the pre- and post-restore
migration lists and expected record counts. Do not use a production database as a
restore test target.

## 5. Production Restore Procedure

Production restore is a controlled, potentially data-replacing operation. Obtain
explicit approval and schedule downtime first. Verify the off-volume backup and
restore it to an isolated target before the maintenance window. Then use a
platform-specific procedure that stops all application writes while keeping the
volume available to a one-shot restore process. Take and verify a fresh backup of
the current production database before replacement. Only then run
`avcs db restore <verified-backup> --database /data/agentvcs.db --force --confirm`
in that stopped-service maintenance process. Never run this command against the
live production database while the API is writing. If the platform cannot provide
an offline maintenance process for the attached volume, stop and design one with
the operator; do not improvise by detaching or reattaching the production volume.

After replacement, verify the database, compare migration versions and record
counts, start the service, and check `/healthz`, `/readyz`, CLI authentication,
dashboard authentication, and live updates. Image rollback does not reverse
database migrations; coordinate schema compatibility separately.

## 6. PostgreSQL Production Backup & Restore (`compose.prod.yaml`)

When running with PostgreSQL 16 (`AGENTVCS_DATABASE_URL`), use `pg_dump` / `pg_restore` in custom archive format (`-Fc`):

```bash
docker compose -f compose.prod.yaml exec -T postgres \
  pg_dump -U "${POSTGRES_USER:-agentvcs}" -Fc "${POSTGRES_DB:-agentvcs}" > agentvcs-pg-backup.dump

# Restore into an isolated verification DB or stopped production target:
docker compose -f compose.prod.yaml exec -T postgres \
  pg_restore -U "${POSTGRES_USER:-agentvcs}" --clean --if-exists -d "${POSTGRES_DB:-agentvcs}" < agentvcs-pg-backup.dump
```
