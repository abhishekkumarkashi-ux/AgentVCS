"""Runtime configuration loaded from environment variables."""

import os
from pathlib import Path
import re
import sqlite3
from typing import Any
from urllib.parse import urlsplit, urlunsplit


def is_postgres_url(value: str | None) -> bool:
    if not value:
        return False
    lowered = value.strip().lower()
    return lowered.startswith("postgresql://") or lowered.startswith("postgres://")


def _resolve_sqlite_url(database_url: str) -> str:
    if not database_url.startswith("sqlite:///"):
        raise ValueError("AgentVCS sqlite URLs must start with sqlite:///")
    path = database_url[len("sqlite:///"):]
    if not path:
        raise ValueError("AGENTVCS_DATABASE_URL must include a SQLite database path")
    if path == ":memory:":
        return path
    return str(Path(path).expanduser().resolve())


def database_target(database_override: str | None = None) -> tuple[str, str]:
    """Return `(backend, target)` where backend is `'sqlite'` or `'postgresql'`."""
    if database_override:
        if is_postgres_url(database_override):
            return "postgresql", database_override.strip()
        if database_override == ":memory:":
            return "sqlite", ":memory:"
        return "sqlite", str(Path(database_override).expanduser().resolve())

    configured_path = os.environ.get("AGENTVCS_DATABASE_PATH")
    if configured_path:
        if configured_path == ":memory:":
            return "sqlite", ":memory:"
        return "sqlite", str(Path(configured_path).expanduser().resolve())

    database_url = os.environ.get("AGENTVCS_DATABASE_URL", "sqlite:///./agentvcs.db")
    if is_postgres_url(database_url):
        return "postgresql", database_url.strip()
    return "sqlite", _resolve_sqlite_url(database_url)


def database_path() -> str:
    backend, target = database_target()
    if backend != "sqlite":
        raise ValueError(
            "database_path() applies only to SQLite; AGENTVCS_DATABASE_URL points to PostgreSQL"
        )
    return target


def sanitize_url(value: str | None) -> str | None:
    if not value:
        return None
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    if not parsed.scheme or not parsed.hostname:
        return None
    host = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
    netloc = f"{host}:{parsed.port}" if parsed.port is not None else host
    return urlunsplit((parsed.scheme, netloc, parsed.path, "", ""))


def database_diagnostics(database_override: str | None = None) -> dict[str, Any]:
    """Inspect the effective SQLite configuration without creating a DB or exposing secrets."""
    path_env = os.environ.get("AGENTVCS_DATABASE_PATH")
    url_env = os.environ.get("AGENTVCS_DATABASE_URL")
    backend, resolved_target = database_target(database_override)
    if database_override:
        effective = sanitize_url(resolved_target) if backend == "postgresql" else resolved_target
        source = "cli_option"
    elif path_env:
        effective = resolved_target
        source = "AGENTVCS_DATABASE_PATH"
    elif url_env:
        effective = sanitize_url(resolved_target) if backend == "postgresql" else resolved_target
        source = "AGENTVCS_DATABASE_URL"
    else:
        effective = resolved_target
        source = "default"

    conflict = False
    conflict_detail: str | None = None
    if not database_override and path_env and url_env:
        resolved_path_env = ":memory:" if path_env == ":memory:" else str(Path(path_env).expanduser().resolve())
        if is_postgres_url(url_env):
            conflict = True
            conflict_detail = (
                f"AGENTVCS_DATABASE_PATH ({resolved_path_env}) overrides "
                f"AGENTVCS_DATABASE_URL ({sanitize_url(url_env)})"
            )
        else:
            resolved_url_env = _resolve_sqlite_url(url_env)
            if resolved_path_env != resolved_url_env:
                conflict = True
                conflict_detail = (
                    f"AGENTVCS_DATABASE_PATH ({resolved_path_env}) overrides "
                    f"AGENTVCS_DATABASE_URL ({resolved_url_env})"
                )

    exists = False
    size_bytes: int | None = None
    journal_mode: str | None = None
    migrations: list[str] = []
    postgres_driver_available: bool | None = None
    postgres_reachable: bool | None = None
    if backend == "sqlite" and resolved_target != ":memory:":
        db_file = Path(resolved_target)
        exists = db_file.is_file()
        if exists:
            size_bytes = db_file.stat().st_size
            try:
                conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True, timeout=5.0)
                try:
                    journal_mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0])
                    has_migrations = conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
                    ).fetchone()
                    if has_migrations:
                        migrations = [
                            row[0]
                            for row in conn.execute(
                                "SELECT version FROM schema_migrations ORDER BY version"
                            ).fetchall()
                        ]
                finally:
                    conn.close()
            except sqlite3.Error:
                journal_mode = "unavailable"
    elif backend == "postgresql":
        try:
            import psycopg  # type: ignore[import-untyped]

            postgres_driver_available = True
            try:
                with psycopg.connect(resolved_target, connect_timeout=1) as pg_conn:
                    has_mig = pg_conn.execute(
                        "SELECT to_regclass('public.schema_migrations')"
                    ).fetchone()
                    postgres_reachable = True
                    if has_mig and has_mig[0]:
                        exists = True
                        migrations = [
                            row[0]
                            for row in pg_conn.execute(
                                "SELECT version FROM schema_migrations ORDER BY version"
                            ).fetchall()
                        ]
            except Exception:
                postgres_reachable = False
        except ImportError:
            postgres_driver_available = False

    return {
        "backend": backend,
        "effective_database_path": effective,
        "source": source,
        "agentvcs_database_path_set": bool(path_env),
        "agentvcs_database_url_set": bool(url_env),
        "configuration_conflict": conflict,
        "conflict_detail": conflict_detail,
        "exists": exists,
        "size_bytes": size_bytes,
        "journal_mode": journal_mode,
        "applied_migrations": migrations,
        "postgres_driver_available": postgres_driver_available,
        "postgres_reachable": postgres_reachable,
        "server_url": sanitize_url(os.environ.get("AGENTVCS_SERVER_URL", "http://127.0.0.1:8000")),
        "repositories_root_configured": bool(os.environ.get("AGENTVCS_REPOSITORIES_ROOT")),
    }


def server_host() -> str:
    return os.environ.get("AGENTVCS_HOST", "127.0.0.1")


def server_port() -> int:
    return int(os.environ.get("AGENTVCS_PORT", "8000"))


def repository_checkout_path(project_id: str) -> Path:
    """Resolve the operator-managed checkout for one project without accepting paths."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", project_id):
        raise ValueError("invalid project identifier")
    configured_root = os.environ.get("AGENTVCS_REPOSITORIES_ROOT")
    if not configured_root:
        raise RuntimeError("repository analysis is not configured on this server")
    root = Path(configured_root).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise RuntimeError("configured repository root is not a directory")
    candidate = root / project_id
    if candidate.is_symlink():
        raise ValueError("project checkout must not be a symbolic link")
    checkout = candidate.resolve(strict=True)
    if checkout.parent != root or not checkout.is_dir():
        raise ValueError("project checkout is outside the configured repository root")
    return checkout
