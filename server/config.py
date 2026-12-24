"""Runtime configuration loaded and validated from environment variables."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import sqlite3
from typing import Any
from urllib.parse import urlsplit, urlunsplit

_VALID_ENVIRONMENTS = {"development", "testing", "production"}
_VALID_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
_WEAK_PASSWORDS = {
    "",
    "changeme",
    "change-me",
    "password",
    "123456",
    "admin",
    "postgres",
    "agentvcs",
    "agentvcs_dev",
    "agentvcs_ci_password",
    "agentvcs_p13_test",
    "agentvcs_p14_test",
}


@dataclass(frozen=True)
class RuntimeConfig:
    env: str
    database_backend: str
    database_target: str
    sanitized_database: str | None
    host: str
    port: int
    log_level: str
    disable_docs: bool
    max_sse_connections: int
    rate_limit_per_minute: int
    allowed_origins: tuple[str, ...]
    http_timeout: float


def _parse_bool_env(name: str) -> bool | None:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return None
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes"}:
        return True
    if normalized in {"0", "false", "no"}:
        return False
    raise ValueError(f"{name} must be a boolean ('true' or 'false')")


def _parse_allowed_origins(raw: str | None, *, env: str) -> tuple[str, ...]:
    if not raw or not raw.strip():
        return ()
    origins: list[str] = []
    for item in raw.split(","):
        origin = item.strip()
        if not origin:
            continue
        if origin == "*":
            if env == "production":
                raise ValueError("AGENTVCS_ALLOWED_ORIGINS cannot contain wildcard '*' in production")
            origins.append(origin)
            continue
        parsed = urlsplit(origin)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError(f"invalid CORS origin in AGENTVCS_ALLOWED_ORIGINS: {origin!r}")
        origins.append(f"{parsed.scheme}://{parsed.netloc}")
    return tuple(dict.fromkeys(origins))


def load_and_validate_config(database_override: str | None = None) -> RuntimeConfig:
    """Resolve and validate environment settings for development, testing, or production."""
    env = os.environ.get("AGENTVCS_ENV", "development").strip().lower()
    if env not in _VALID_ENVIRONMENTS:
        raise ValueError(f"AGENTVCS_ENV must be one of {sorted(_VALID_ENVIRONMENTS)}, got {env!r}")

    backend, target = database_target(database_override)
    sanitized = sanitize_url(target) if backend == "postgresql" else target

    host = os.environ.get("AGENTVCS_HOST", "127.0.0.1").strip() or "127.0.0.1"
    try:
        port = int(os.environ.get("AGENTVCS_PORT", "8000"))
    except ValueError as exc:
        raise ValueError("AGENTVCS_PORT must be an integer") from exc
    if not (1 <= port <= 65535):
        raise ValueError("AGENTVCS_PORT must be between 1 and 65535")

    default_log = "WARNING" if env == "testing" else "INFO"
    log_level = os.environ.get("AGENTVCS_LOG_LEVEL", default_log).strip().upper()
    if log_level not in _VALID_LOG_LEVELS:
        raise ValueError(f"AGENTVCS_LOG_LEVEL must be one of {sorted(_VALID_LOG_LEVELS)}")

    docs_flag = _parse_bool_env("AGENTVCS_DISABLE_DOCS")
    disable_docs = (env == "production") if docs_flag is None else docs_flag

    try:
        max_sse = int(os.environ.get("AGENTVCS_MAX_SSE_CONNECTIONS", "100"))
    except ValueError as exc:
        raise ValueError("AGENTVCS_MAX_SSE_CONNECTIONS must be an integer") from exc
    if not (1 <= max_sse <= 5000):
        raise ValueError("AGENTVCS_MAX_SSE_CONNECTIONS must be between 1 and 5000")

    default_rate = 600 if env == "production" else 0
    raw_rate = os.environ.get("AGENTVCS_RATE_LIMIT_PER_MINUTE")
    if raw_rate is None or not raw_rate.strip():
        rate_limit = default_rate
    else:
        try:
            rate_limit = int(raw_rate)
        except ValueError as exc:
            raise ValueError("AGENTVCS_RATE_LIMIT_PER_MINUTE must be an integer") from exc
    if rate_limit < 0 or rate_limit > 100000:
        raise ValueError("AGENTVCS_RATE_LIMIT_PER_MINUTE must be between 0 and 100000")

    try:
        http_timeout = float(os.environ.get("AGENTVCS_HTTP_TIMEOUT", "30.0"))
    except ValueError as exc:
        raise ValueError("AGENTVCS_HTTP_TIMEOUT must be numeric") from exc
    if http_timeout < 1.0:
        raise ValueError("AGENTVCS_HTTP_TIMEOUT must be at least 1.0 seconds")

    allowed_origins = _parse_allowed_origins(os.environ.get("AGENTVCS_ALLOWED_ORIGINS"), env=env)

    if env == "production":
        if target == ":memory:":
            raise ValueError("in-memory ':memory:' SQLite databases are not permitted when AGENTVCS_ENV=production")
        path_env = os.environ.get("AGENTVCS_DATABASE_PATH")
        url_env = os.environ.get("AGENTVCS_DATABASE_URL")
        if database_override is None and path_env and url_env:
            resolved_path_env = str(Path(path_env).expanduser().resolve()) if path_env != ":memory:" else ":memory:"
            other = sanitize_url(url_env) if is_postgres_url(url_env) else _resolve_sqlite_url(url_env)
            if resolved_path_env != other:
                raise ValueError(
                    "conflicting AGENTVCS_DATABASE_PATH and AGENTVCS_DATABASE_URL settings in production"
                )
        if backend == "postgresql":
            parsed_pg = urlsplit(target)
            if (parsed_pg.password or "").strip().lower() in _WEAK_PASSWORDS:
                raise ValueError(
                    "PostgreSQL URL must set a strong non-placeholder password when AGENTVCS_ENV=production"
                )
        webhook_secret = os.environ.get("AGENTVCS_GITHUB_WEBHOOK_SECRET")
        if webhook_secret is not None and webhook_secret != "" and len(webhook_secret) < 16:
            raise ValueError("AGENTVCS_GITHUB_WEBHOOK_SECRET must be at least 16 characters in production")

    return RuntimeConfig(
        env=env,
        database_backend=backend,
        database_target=target,
        sanitized_database=sanitized,
        host=host,
        port=port,
        log_level=log_level,
        disable_docs=disable_docs,
        max_sse_connections=max_sse,
        rate_limit_per_minute=rate_limit,
        allowed_origins=allowed_origins,
        http_timeout=http_timeout,
    )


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
        "env": os.environ.get("AGENTVCS_ENV", "development").strip().lower() or "development",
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


def resolved_repositories_root(*, create: bool = False) -> Path:
    """Resolve the server-managed directory holding synced project checkouts."""
    configured = os.environ.get("AGENTVCS_REPOSITORIES_ROOT", "").strip()
    if configured:
        root = Path(configured).expanduser().resolve()
    else:
        backend, target = database_target()
        if backend != "sqlite" or target == ":memory:":
            raise RuntimeError(
                "AGENTVCS_REPOSITORIES_ROOT must be configured on this server to sync repositories"
            )
        root = Path(target).resolve().parent / "repositories"
    if create:
        root.mkdir(parents=True, exist_ok=True)
    return root


def analysis_checkout_path(project_id: str) -> Path:
    """Use the sync location only for read-only analysis and forecasting."""
    return repository_checkout_path(project_id, root=resolved_repositories_root())


def repository_checkout_path(project_id: str, *, root: Path | None = None) -> Path:
    """Resolve the operator-managed checkout for one project without accepting paths."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", project_id):
        raise ValueError("invalid project identifier")
    if root is None:
        configured_root = os.environ.get("AGENTVCS_REPOSITORIES_ROOT")
        if not configured_root:
            raise RuntimeError("repository analysis is not configured on this server")
        root = Path(configured_root).expanduser()
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise RuntimeError("configured repository root is not a directory")
    candidate = root / project_id
    if candidate.is_symlink():
        raise ValueError("project checkout must not be a symbolic link")
    checkout = candidate.resolve(strict=True)
    if checkout.parent != root or not checkout.is_dir():
        raise ValueError("project checkout is outside the configured repository root")
    return checkout
