"""Runtime configuration loaded from environment variables."""

import os
from pathlib import Path
import re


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
