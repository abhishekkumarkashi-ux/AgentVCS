"""Runtime configuration loaded from environment variables."""

import os
from pathlib import Path


def database_path() -> str:
    configured_path = os.environ.get("AGENTVCS_DATABASE_PATH")
    if configured_path:
        return configured_path
    database_url = os.environ.get("AGENTVCS_DATABASE_URL", "sqlite:///./agentvcs.db")
    if not database_url.startswith("sqlite:///"):
        raise ValueError("Phase 1 supports only sqlite:/// database URLs")
    path = database_url[len("sqlite:///"):]
    if not path:
        raise ValueError("AGENTVCS_DATABASE_URL must include a SQLite database path")
    return str(Path(path))


def server_host() -> str:
    return os.environ.get("AGENTVCS_HOST", "127.0.0.1")


def server_port() -> int:
    return int(os.environ.get("AGENTVCS_PORT", "8000"))
