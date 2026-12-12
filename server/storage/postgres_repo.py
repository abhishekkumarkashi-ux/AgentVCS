"""Optional PostgreSQL repository backend implementing the storage Repository protocol."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
import os
import re
from typing import Any

from server.storage.interfaces import DatabaseIntegrityError

_ADVISORY_WRITE_LOCK_KEY = 74219831

_SINGLE_QUOTED_OR_IDENT = re.compile(r"'(?:''|[^'])*'")


class HybridRow(dict):
    """Row supporting both column-name subscript (`row['id']`) and positional indexing (`row[0]`)."""

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


class PostgresCursor:
    """Adapter around psycopg cursor exposing sqlite-compatible `.lastrowid`, `.rowcount`, and fetch methods."""

    def __init__(self, cursor: Any, *, returned_id: int | None = None) -> None:
        self._cursor = cursor
        self.lastrowid = returned_id if returned_id is not None else 0
        self.rowcount = cursor.rowcount

    def fetchone(self) -> HybridRow | None:
        row = self._cursor.fetchone()
        if row is None:
            return None
        return HybridRow(row)

    def fetchall(self) -> list[HybridRow]:
        return [HybridRow(row) for row in self._cursor.fetchall()]


def _transform_outside_literals(sql: str, fn) -> str:
    """Apply transform function `fn` only outside SQL single-quoted string literals."""
    out: list[str] = []
    pos = 0
    for match in _SINGLE_QUOTED_OR_IDENT.finditer(sql):
        out.append(fn(sql[pos : match.start()]))
        out.append(match.group(0))
        pos = match.end()
    out.append(fn(sql[pos:]))
    return "".join(out)


def translate_sqlite_sql_to_postgres(sql: str) -> tuple[str, str | None]:
    """Translate parameterized SQLite queries used by core services into PostgreSQL SQL."""
    returning_col: str | None = None

    def _rewrite_segment(seg: str) -> str:
        seg = seg.replace("?", "%s")
        seg = re.sub(r"\bINSERT\s+OR\s+IGNORE\s+INTO\b", "INSERT INTO", seg, flags=re.IGNORECASE)
        seg = re.sub(r"\browid\b", "ctid", seg, flags=re.IGNORECASE)
        return seg

    rewritten = _transform_outside_literals(sql, _rewrite_segment)

    if re.search(r"\bINSERT\s+OR\s+IGNORE\b", sql, flags=re.IGNORECASE):
        if "ON CONFLICT" not in rewritten.upper():
            rewritten = rewritten.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"

    rewritten = re.sub(
        r"SELECT\s+1\s+FROM\s+sqlite_master\s+WHERE\s+type\s*=\s*'table'\s+AND\s+name\s*=\s*'([^']+)'",
        r"SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = '\1'",
        rewritten,
        flags=re.IGNORECASE,
    )
    rewritten = re.sub(
        r"SELECT\s+1\s+FROM\s+sqlite_master\s+WHERE\s+type\s*=\s*'table'\s+AND\s+name\s*=\s*%s",
        "SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = %s",
        rewritten,
        flags=re.IGNORECASE,
    )

    if re.match(r"^\s*INSERT\s+INTO\s+events\b", rewritten, flags=re.IGNORECASE) and "RETURNING" not in rewritten.upper():
        rewritten = rewritten.rstrip().rstrip(";") + " RETURNING seq"
        returning_col = "seq"
    elif re.match(r"^\s*INSERT\s+INTO\s+auth_audit_events\b", rewritten, flags=re.IGNORECASE) and "RETURNING" not in rewritten.upper():
        rewritten = rewritten.rstrip().rstrip(";") + " RETURNING id"
        returning_col = "id"
    elif re.match(r"^\s*INSERT\s+INTO\s+orchestration_events\b", rewritten, flags=re.IGNORECASE) and "RETURNING" not in rewritten.upper():
        rewritten = rewritten.rstrip().rstrip(";") + " RETURNING id"
        returning_col = "id"

    return rewritten, returning_col


class PostgresTransaction:
    """Connection-scoped transaction adapter implementing the `Transaction` protocol."""

    def __init__(self, connection: Any, integrity_error_cls: type[Exception] | None = None) -> None:
        self._conn = connection
        self._integrity_error_cls = integrity_error_cls

    def execute(self, sql: str, parameters: tuple[Any, ...] = ()) -> PostgresCursor:
        pg_sql, returning_col = translate_sqlite_sql_to_postgres(sql)
        try:
            cursor = self._conn.execute(pg_sql, parameters or None)
        except Exception as exc:
            if self._integrity_error_cls is not None and isinstance(exc, self._integrity_error_cls):
                raise DatabaseIntegrityError(str(exc)) from exc
            raise
        returned_id: int | None = None
        if returning_col is not None:
            row = cursor.fetchone()
            if row is not None:
                returned_id = int(row[returning_col])
        return PostgresCursor(cursor, returned_id=returned_id)

    def executemany(self, sql: str, parameters: Any) -> PostgresCursor:
        pg_sql, _ = translate_sqlite_sql_to_postgres(sql)
        cur = self._conn.cursor()
        try:
            cur.executemany(pg_sql, parameters)
        except Exception as exc:
            if self._integrity_error_cls is not None and isinstance(exc, self._integrity_error_cls):
                raise DatabaseIntegrityError(str(exc)) from exc
            raise
        return PostgresCursor(cur)


class PostgresRepository:
    """Pooled PostgreSQL repository backend supporting atomic multi-process exclusive claims."""

    dialect = "postgresql"

    def __init__(
        self,
        dsn: str,
        *,
        min_size: int | None = None,
        max_size: int | None = None,
        pool_timeout: float | None = None,
    ) -> None:
        try:
            import psycopg
            from psycopg.rows import dict_row
            from psycopg_pool import ConnectionPool
        except ImportError as exc:
            raise RuntimeError(
                "PostgreSQL support requires optional packages: pip install 'agentvcs[postgres]'"
            ) from exc

        resolved_min = (
            min_size
            if min_size is not None
            else int(os.environ.get("AGENTVCS_DB_POOL_MIN_SIZE", "1"))
        )
        resolved_max = (
            max_size
            if max_size is not None
            else int(os.environ.get("AGENTVCS_DB_POOL_MAX_SIZE", "20"))
        )
        resolved_timeout = (
            pool_timeout
            if pool_timeout is not None
            else float(os.environ.get("AGENTVCS_DB_POOL_TIMEOUT", "5.0"))
        )
        resolved_min = max(1, resolved_min)
        resolved_max = max(resolved_min, resolved_max)
        resolved_timeout = max(0.2, resolved_timeout)

        self._psycopg = psycopg
        self._dict_row = dict_row
        self.dsn = dsn
        self._pool = ConnectionPool(
            conninfo=dsn,
            min_size=resolved_min,
            max_size=resolved_max,
            timeout=resolved_timeout,
            kwargs={"row_factory": dict_row, "autocommit": False},
            open=True,
        )
        self.initialize()

    def initialize(self) -> None:
        migration_directory = Path(__file__).parent / "migrations_postgres"
        with self._pool.connection() as conn:
            with conn.transaction():
                conn.execute(f"SELECT pg_advisory_xact_lock({_ADVISORY_WRITE_LOCK_KEY})")
                for migration in sorted(migration_directory.glob("[0-9][0-9][0-9]_*.sql")):
                    script = migration.read_text(encoding="utf-8")
                    conn.execute(script)

    @contextmanager
    def transaction(self, *, immediate: bool = False) -> Iterator[PostgresTransaction]:
        with self._pool.connection() as conn:
            with conn.transaction():
                if immediate:
                    conn.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                    conn.execute(f"SELECT pg_advisory_xact_lock({_ADVISORY_WRITE_LOCK_KEY})")
                yield PostgresTransaction(conn, self._psycopg.IntegrityError)

    @contextmanager
    def read(self) -> Iterator[PostgresTransaction]:
        with self._pool.connection() as conn:
            with conn.transaction():
                conn.execute("SET TRANSACTION READ ONLY")
                yield PostgresTransaction(conn, self._psycopg.IntegrityError)

    def close(self) -> None:
        self._pool.close()
