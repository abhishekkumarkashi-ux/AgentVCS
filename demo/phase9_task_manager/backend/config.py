"""Configuration helpers for the Phase 9 Team Task Manager backend."""

from __future__ import annotations

import os
from pathlib import Path

TASK_STATUSES = ("todo", "in_progress", "done")
DEFAULT_SESSION_TTL_HOURS = 24


def database_path() -> Path:
    """Return the configured SQLite database path for the task manager."""
    raw = os.getenv("TASK_MANAGER_DB_PATH", "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return (Path(__file__).resolve().parent / "task_manager.db").resolve()
