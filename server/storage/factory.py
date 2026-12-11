"""Storage backend factory selecting SQLite (default) or optional PostgreSQL."""

from __future__ import annotations

from pathlib import Path

from server.config import database_target, is_postgres_url
from server.storage.interfaces import Repository
from server.storage.sqlite_repo import SQLiteRepository


def create_repository(database: str | Path | None = None) -> Repository:
    """Instantiate SQLiteRepository (default) or PostgresRepository based on configuration."""
    if database is not None:
        raw = str(database)
        if is_postgres_url(raw):
            from server.storage.postgres_repo import PostgresRepository

            return PostgresRepository(raw)
        return SQLiteRepository(database)
    backend, target = database_target()
    if backend == "postgresql":
        from server.storage.postgres_repo import PostgresRepository

        return PostgresRepository(target)
    return SQLiteRepository(target)
