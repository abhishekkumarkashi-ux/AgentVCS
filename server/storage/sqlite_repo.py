"""SQLite repository with one connection per operation and explicit transactions."""

from collections.abc import Iterator
from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
from typing import Any


class SQLiteRepository:
    def __init__(self, database_path: str | Path) -> None:
        self.database_path = str(database_path)
        if self.database_path != ":memory:":
            Path(self.database_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database_path,
            timeout=30.0,
            isolation_level=None,
            check_same_thread=False,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        return connection

    def initialize(self) -> None:
        migration_directory = Path(__file__).parent / "migrations"
        connection = self._connect()
        try:
            if self.database_path != ":memory:":
                connection.execute("PRAGMA journal_mode = WAL")
            for migration in sorted(migration_directory.glob("[0-9][0-9][0-9]_*.sql")):
                version = migration.stem
                schema_exists = connection.execute(
                    """SELECT 1 FROM sqlite_master
                       WHERE type = 'table' AND name = 'schema_migrations'"""
                ).fetchone()
                if schema_exists is not None and connection.execute(
                    "SELECT 1 FROM schema_migrations WHERE version = ?",
                    (version,),
                ).fetchone():
                    continue
                script = migration.read_text(encoding="utf-8")
                try:
                    connection.executescript(f"BEGIN IMMEDIATE;\n{script}\nCOMMIT;")
                except Exception:
                    connection.rollback()
                    raise
        finally:
            connection.close()
        if os.name == "posix" and self.database_path != ":memory:":
            db_file = Path(self.database_path)
            if db_file.exists() and db_file.stat().st_uid == os.getuid():
                os.chmod(db_file, 0o600)

    @contextmanager
    def transaction(self, *, immediate: bool = False) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
        if os.name == "posix" and self.database_path != ":memory:":
            db_file = Path(self.database_path)
            if db_file.exists() and db_file.stat().st_uid == os.getuid():
                os.chmod(db_file, 0o600)

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            yield connection
        finally:
            connection.close()
        if os.name == "posix" and self.database_path != ":memory:":
            db_file = Path(self.database_path)
            if db_file.exists() and db_file.stat().st_uid == os.getuid():
                os.chmod(db_file, 0o600)
