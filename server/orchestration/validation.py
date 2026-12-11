"""Allowlisted, sandboxed validation command runner for Phase 11 task verification."""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from typing import Any

MAX_OUTPUT_CHARS = 8000
DEFAULT_COMMAND_TIMEOUT_SECONDS = 60

_SECRET_PATTERN = re.compile(
    r"(Bearer\s+[A-Za-z0-9._-]+|(?:token|password|secret|api_key)\s*[=:]\s*\S+)",
    re.IGNORECASE,
)


def _sanitize_output(text: str) -> str:
    redacted = _SECRET_PATTERN.sub("[REDACTED]", text or "")
    if len(redacted) > MAX_OUTPUT_CHARS:
        return redacted[:MAX_OUTPUT_CHARS] + "\n...[truncated]"
    return redacted


def _resolve_node_exe(tool: str) -> str:
    found = shutil.which(tool)
    if found:
        return found
    raise FileNotFoundError(f"required runtime binary {tool!r} is not available in PATH")


def default_validation_profiles() -> dict[str, dict[str, Any]]:
    """Built-in safe named validation command profiles (no arbitrary shell strings)."""
    return {
        "compileall": {
            "argv": [sys.executable, "-m", "compileall", "-q", "."],
            "subdir": ".",
            "timeout_seconds": 30,
        },
        "pytest_unit": {
            "argv": [sys.executable, "-m", "pytest", "-q"],
            "subdir": ".",
            "timeout_seconds": 60,
        },
        "task_manager_backend_tests": {
            "argv": [sys.executable, "-m", "pytest", "-q"],
            "subdir": "backend/tests",
            "timeout_seconds": 60,
        },
        "dashboard_js_check": {
            "argv_factory": lambda: [_resolve_node_exe("node"), "--check", "web/static/dashboard.js"],
            "subdir": ".",
            "timeout_seconds": 20,
        },
        "frontend_test": {
            "argv_factory": lambda: [_resolve_node_exe("npm"), "test"],
            "subdir": "frontend",
            "timeout_seconds": 60,
        },
        "frontend_build": {
            "argv_factory": lambda: [_resolve_node_exe("npm"), "run", "build"],
            "subdir": "frontend",
            "timeout_seconds": 90,
        },
    }


def run_allowlisted_validation(
    command_name: str,
    checkout_root: Path,
    *,
    profiles: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute one explicitly allowlisted validation profile in a restricted checkout directory."""
    registry = profiles if profiles is not None else default_validation_profiles()
    profile = registry.get(command_name)
    if profile is None:
        return {
            "command_name": command_name,
            "status": "blocked",
            "exit_code": None,
            "duration_ms": 0.0,
            "output_excerpt": f"Validation command {command_name!r} is not in the configured allowlist.",
        }

    root_resolved = checkout_root.resolve()
    if not root_resolved.is_dir():
        return {
            "command_name": command_name,
            "status": "blocked",
            "exit_code": None,
            "duration_ms": 0.0,
            "output_excerpt": "Configured project checkout directory does not exist.",
        }

    subdir = str(profile.get("subdir") or ".")
    workdir = (root_resolved / subdir).resolve()
    try:
        workdir.relative_to(root_resolved)
    except ValueError:
        return {
            "command_name": command_name,
            "status": "blocked",
            "exit_code": None,
            "duration_ms": 0.0,
            "output_excerpt": "Validation subdirectory escapes repository root.",
        }
    if not workdir.is_dir():
        return {
            "command_name": command_name,
            "status": "blocked",
            "exit_code": None,
            "duration_ms": 0.0,
            "output_excerpt": f"Validation working directory {subdir!r} does not exist.",
        }

    try:
        if "argv_factory" in profile:
            argv = list(profile["argv_factory"]())
        else:
            argv = [str(part) for part in profile["argv"]]
    except FileNotFoundError as exc:
        return {
            "command_name": command_name,
            "status": "failed",
            "exit_code": 127,
            "duration_ms": 0.0,
            "output_excerpt": _sanitize_output(str(exc)),
        }

    safe_env = {
        key: os.environ[key]
        for key in (
            "PATH",
            "PATHEXT",
            "SYSTEMROOT",
            "COMSPEC",
            "WINDIR",
            "TEMP",
            "TMP",
            "HOME",
            "USERPROFILE",
            "VIRTUAL_ENV",
            "PYTHONPATH",
            "LANG",
            "LC_ALL",
        )
        if key in os.environ
    }
    safe_env["PYTHONDONTWRITEBYTECODE"] = "1"
    safe_env["GIT_TERMINAL_PROMPT"] = "0"

    timeout = int(profile.get("timeout_seconds", DEFAULT_COMMAND_TIMEOUT_SECONDS))
    started = time.perf_counter()
    try:
        completed = subprocess.run(
            argv,
            cwd=workdir,
            env=safe_env,
            shell=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
        return {
            "command_name": command_name,
            "status": "passed" if completed.returncode == 0 else "failed",
            "exit_code": int(completed.returncode),
            "duration_ms": duration_ms,
            "output_excerpt": _sanitize_output(completed.stdout or ""),
        }
    except subprocess.TimeoutExpired as exc:
        duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
        raw_out = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        return {
            "command_name": command_name,
            "status": "timed_out",
            "exit_code": None,
            "duration_ms": duration_ms,
            "output_excerpt": _sanitize_output(f"Command timed out after {timeout}s\n{raw_out}"),
        }
    except OSError as exc:
        duration_ms = round((time.perf_counter() - started) * 1000.0, 3)
        return {
            "command_name": command_name,
            "status": "failed",
            "exit_code": 127,
            "duration_ms": duration_ms,
            "output_excerpt": _sanitize_output(str(exc)),
        }
