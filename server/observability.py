"""Structured logging, correlation IDs, readiness checks, and bounded runtime metrics."""

from __future__ import annotations

from collections import defaultdict, deque
from datetime import datetime, timezone
import json
import logging
import os
import re
import sqlite3
import threading
import time
from typing import Any
from uuid import uuid4

from server.storage.interfaces import Repository

_CORRELATION_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_MAX_TRACKED_CLIENTS = 4096


class SlidingWindowRateLimiter:
    """Bounded per-client fixed-window-free 60s request rate limiter."""

    def __init__(self, limit_per_minute: int, *, window_seconds: float = 60.0) -> None:
        self.limit = limit_per_minute
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, client_key: str, now: float | None = None) -> tuple[bool, int]:
        if self.limit <= 0:
            return True, 0
        current = time.monotonic() if now is None else now
        cutoff = current - self.window_seconds
        with self._lock:
            if client_key not in self._buckets and len(self._buckets) >= _MAX_TRACKED_CLIENTS:
                # Evict expired buckets first, then oldest seen bucket to keep memory bounded
                expired_keys = [
                    k for k, q in self._buckets.items() if not q or q[-1] <= cutoff
                ]
                for k in expired_keys:
                    del self._buckets[k]
                if len(self._buckets) >= _MAX_TRACKED_CLIENTS:
                    oldest_key = min(self._buckets, key=lambda k: self._buckets[k][-1] if self._buckets[k] else 0.0)
                    del self._buckets[oldest_key]
            bucket = self._buckets[client_key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.limit:
                retry_after = max(1, int((bucket[0] + self.window_seconds) - current) + 1)
                return False, retry_after
            bucket.append(current)
            return True, 0


def configure_logging() -> logging.Logger:
    logger = logging.getLogger("agentvcs")
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
    level_name = os.environ.get("AGENTVCS_LOG_LEVEL", "INFO").upper()
    logger.setLevel(getattr(logging, level_name, logging.INFO))
    logger.propagate = False
    return logger


def log_structured(logger: logging.Logger, level: int, event: str, **fields: Any) -> None:
    record = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "level": logging.getLevelName(level),
        "event": event,
        **fields,
    }
    logger.log(level, json.dumps(record, default=str, separators=(",", ":")))


def resolve_correlation_id(header_value: str | None) -> str:
    if header_value and _CORRELATION_PATTERN.fullmatch(header_value.strip()):
        return header_value.strip()
    return uuid4().hex


class MetricsRegistry:
    """Thread-safe, bounded in-process operational metrics."""

    def __init__(self, max_latency_samples: int = 1000) -> None:
        self._lock = threading.Lock()
        self._started_monotonic = time.monotonic()
        self.api_requests_total = 0
        self.api_errors_4xx = 0
        self.api_errors_5xx = 0
        self.mcp_requests_total = 0
        self.mcp_tool_errors_total = 0
        self.sse_connections_active = 0
        self.sse_connections_total = 0
        self._latencies_ms: deque[float] = deque(maxlen=max_latency_samples)

    def record_request(self, status_code: int, latency_ms: float, *, is_mcp: bool) -> None:
        with self._lock:
            self.api_requests_total += 1
            if 400 <= status_code < 500:
                self.api_errors_4xx += 1
            elif status_code >= 500:
                self.api_errors_5xx += 1
            if is_mcp:
                self.mcp_requests_total += 1
                if status_code >= 400:
                    self.mcp_tool_errors_total += 1
            self._latencies_ms.append(round(latency_ms, 3))

    def record_mcp_tool_error(self) -> None:
        with self._lock:
            self.mcp_tool_errors_total += 1

    def try_acquire_sse(self, max_connections: int) -> bool:
        with self._lock:
            if self.sse_connections_active >= max_connections:
                return False
            self.sse_connections_active += 1
            self.sse_connections_total += 1
            return True

    def release_sse(self) -> None:
        with self._lock:
            if self.sse_connections_active > 0:
                self.sse_connections_active -= 1

    def snapshot(self, repository: Repository) -> dict[str, Any]:
        with self._lock:
            samples = list(self._latencies_ms)
            uptime_seconds = round(time.monotonic() - self._started_monotonic, 2)
            base = {
                "uptime_seconds": uptime_seconds,
                "api_requests_total": self.api_requests_total,
                "api_errors_total": self.api_errors_4xx + self.api_errors_5xx,
                "api_errors_4xx": self.api_errors_4xx,
                "api_errors_5xx": self.api_errors_5xx,
                "mcp_requests_total": self.mcp_requests_total,
                "mcp_tool_errors_total": self.mcp_tool_errors_total,
                "sse_connections_active": self.sse_connections_active,
                "sse_connections_total": self.sse_connections_total,
                "request_latency_ms": {
                    "sample_count": len(samples),
                    "average": round(sum(samples) / len(samples), 3) if samples else 0.0,
                    "max": round(max(samples), 3) if samples else 0.0,
                },
            }

        db_stats = query_database_metrics(repository)
        return {**base, **db_stats}


def check_readiness(repository: Repository) -> tuple[bool, dict[str, str]]:
    dialect = getattr(repository, "dialect", "sqlite")
    try:
        with repository.read() as connection:
            connection.execute("SELECT 1").fetchone()
            if dialect == "postgresql":
                row = connection.execute(
                    "SELECT to_regclass('public.schema_migrations') AS table_name"
                ).fetchone()
                migrations_table = row["table_name"] if row is not None else None
            else:
                migrations_table = connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
                ).fetchone()
            if migrations_table is None:
                return False, {"status": "not_ready", "database": "uninitialized"}
        return True, {"status": "ready", "database": "ok"}
    except Exception as exc:
        if isinstance(exc, (sqlite3.Error, OSError, RuntimeError)) or type(exc).__module__.startswith("psycopg"):
            return False, {"status": "not_ready", "database": "unavailable"}
        raise


def query_database_metrics(repository: Repository) -> dict[str, Any]:
    now_iso = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    five_min_ago = datetime.fromtimestamp(
        datetime.now(timezone.utc).timestamp() - 300, tz=timezone.utc
    ).isoformat(timespec="microseconds").replace("+00:00", "Z")
    try:
        with repository.read() as connection:
            active_agents = connection.execute(
                "SELECT COUNT(*) FROM agents WHERE last_seen IS NOT NULL AND last_seen >= ?",
                (five_min_ago,),
            ).fetchone()[0]
            total_agents = connection.execute("SELECT COUNT(*) FROM agents").fetchone()[0]
            active_claims = connection.execute(
                "SELECT COUNT(*) FROM claims WHERE status = 'active' AND lease_expires_at > ?",
                (now_iso,),
            ).fetchone()[0]
            claim_conflicts_total = connection.execute(
                "SELECT COUNT(*) FROM events WHERE type = 'claim.contested'"
            ).fetchone()[0]
            claim_expirations_total = connection.execute(
                "SELECT COUNT(*) FROM events WHERE type = 'claim.stale'"
            ).fetchone()[0]
        return {
            "database_available": True,
            "active_agents": int(active_agents),
            "total_agents": int(total_agents),
            "active_claims": int(active_claims),
            "claim_conflicts_total": int(claim_conflicts_total),
            "claim_expirations_total": int(claim_expirations_total),
        }
    except Exception as exc:
        if not (isinstance(exc, (sqlite3.Error, OSError, RuntimeError)) or type(exc).__module__.startswith("psycopg")):
            raise
        return {
            "database_available": False,
            "active_agents": 0,
            "total_agents": 0,
            "active_claims": 0,
            "claim_conflicts_total": 0,
            "claim_expirations_total": 0,
        }
