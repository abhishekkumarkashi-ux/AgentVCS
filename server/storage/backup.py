"""Consistent SQLite online backup, integrity verification, and restore helpers."""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
import tempfile
from typing import Any

from server.storage.sqlite_repo import SQLiteRepository


def default_backup_filename(now: datetime | None = None) -> str:
    ts = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"agentvcs-backup-{ts}.db"


def _reject_symlink(path: Path, label: str) -> None:
    if path.is_symlink():
        raise ValueError(f"{label} must not be a symbolic link")


def verify_sqlite_backup(backup_path: str | Path) -> dict[str, Any]:
    raw = Path(backup_path).expanduser()
    _reject_symlink(raw, "backup path")
    path = raw.resolve()
    if not path.is_file():
        raise FileNotFoundError(f"backup file does not exist: {path}")
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10.0)
    try:
        integrity_rows = connection.execute("PRAGMA integrity_check").fetchall()
        integrity_messages = [row[0] for row in integrity_rows]
        if integrity_messages != ["ok"]:
            raise ValueError(f"SQLite integrity check failed: {', '.join(integrity_messages)}")
        fk_violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        if fk_violations:
            raise ValueError(f"SQLite foreign key check failed with {len(fk_violations)} violation(s)")
        has_migrations = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone()
        if has_migrations is None:
            raise ValueError("backup database is missing schema_migrations table")
        migrations = [
            row[0]
            for row in connection.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            ).fetchall()
        ]
        counts = {}
        for table in ("humans", "human_tokens", "projects", "agents", "claims", "events"):
            exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table,),
            ).fetchone()
            counts[table] = (
                int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                if exists
                else 0
            )
    finally:
        connection.close()
    return {
        "ok": True,
        "backup_path": str(path),
        "size_bytes": path.stat().st_size,
        "integrity_check": "ok",
        "foreign_key_check": "ok",
        "migrations": migrations,
        "record_counts": counts,
    }


def prune_sqlite_backups(backup_directory: str | Path, *, keep: int) -> list[str]:
    """Delete oldest timestamped AgentVCS backups while always preserving at least `keep >= 1`."""
    if keep < 1:
        raise ValueError("keep must be at least 1 so at least one verified backup is always retained")
    directory = Path(backup_directory).expanduser().resolve()
    if not directory.is_dir():
        return []
    candidates = sorted(
        (p for p in directory.glob("agentvcs-backup-*.db") if p.is_file() and not p.is_symlink()),
        key=lambda p: (p.stat().st_mtime, p.name),
        reverse=True,
    )
    removed: list[str] = []
    for old_file in candidates[keep:]:
        old_file.unlink(missing_ok=True)
        removed.append(str(old_file))
    return removed


def create_sqlite_backup(
    source_database: str | Path,
    destination: str | Path | None = None,
    *,
    keep: int | None = None,
) -> dict[str, Any]:
    if keep is not None and keep < 1:
        raise ValueError("keep must be at least 1 so at least one verified backup is always retained")
    raw_source = Path(source_database).expanduser()
    _reject_symlink(raw_source, "source database")
    source = raw_source.resolve()
    if not source.is_file():
        raise FileNotFoundError(f"source database does not exist: {source}")

    if destination is None:
        target = source.parent / "backups" / default_backup_filename()
    else:
        dest_path = Path(destination).expanduser()
        _reject_symlink(dest_path, "backup destination")
        if dest_path.exists() and dest_path.is_dir():
            target = dest_path / default_backup_filename()
        elif str(destination).endswith(("/", "\\")):
            target = dest_path / default_backup_filename()
        else:
            target = dest_path
    target = target.resolve()
    _reject_symlink(target, "backup destination")
    if target == source:
        raise ValueError("backup destination must be different from the active database path")
    if target.exists():
        raise FileExistsError(f"backup destination already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)

    fd, temp_name = tempfile.mkstemp(prefix=".avcs-backup-", suffix=".db", dir=str(target.parent))
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        src_conn = sqlite3.connect(f"file:{source}?mode=ro", uri=True, timeout=30.0)
        dst_conn = sqlite3.connect(str(temp_path), timeout=30.0)
        try:
            src_conn.backup(dst_conn)
            dst_conn.commit()
        finally:
            dst_conn.close()
            src_conn.close()
        os.chmod(temp_path, 0o600)
        os.replace(temp_path, target)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise

    verification = verify_sqlite_backup(target)
    pruned = prune_sqlite_backups(target.parent, keep=keep) if keep is not None else []
    return {
        **verification,
        "source_database": str(source),
        "pruned_backups": pruned,
    }


def restore_sqlite_backup(
    backup_path: str | Path,
    target_database: str | Path,
    *,
    force: bool = False,
) -> dict[str, Any]:
    verification = verify_sqlite_backup(backup_path)
    raw_source = Path(backup_path).expanduser()
    raw_target = Path(target_database).expanduser()
    _reject_symlink(raw_source, "backup path")
    _reject_symlink(raw_target, "target database")
    source = raw_source.resolve()
    target = raw_target.resolve()
    _reject_symlink(target, "target database")
    if source == target:
        raise ValueError("backup source and restore target must be different files")
    if target.exists() and not force:
        raise FileExistsError(
            f"target database already exists at {target}; pass --force to replace it"
        )
    target.parent.mkdir(parents=True, exist_ok=True)

    fd, temp_name = tempfile.mkstemp(prefix=".avcs-restore-", suffix=".db", dir=str(target.parent))
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        src_conn = sqlite3.connect(f"file:{source}?mode=ro", uri=True, timeout=30.0)
        dst_conn = sqlite3.connect(str(temp_path), timeout=30.0)
        try:
            src_conn.backup(dst_conn)
            dst_conn.commit()
        finally:
            dst_conn.close()
            src_conn.close()
        os.chmod(temp_path, 0o600)
        os.replace(temp_path, target)
        for sidecar in (Path(f"{target}-wal"), Path(f"{target}-shm")):
            sidecar.unlink(missing_ok=True)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise

    # Ensure WAL mode and any newer schema migrations apply cleanly on restored DB.
    SQLiteRepository(target)
    post_check = verify_sqlite_backup(target)
    return {
        "ok": True,
        "restored_from": str(source),
        "target_database": str(target),
        "pre_restore_migrations": verification["migrations"],
        "post_restore_migrations": post_check["migrations"],
        "record_counts": post_check["record_counts"],
    }
