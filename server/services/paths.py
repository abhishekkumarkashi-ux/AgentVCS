"""Path validation and overlap rules shared by claim operations."""

from __future__ import annotations

from pathlib import Path
import re

import pathspec


_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:")


def _split_normalized_parts(value: str) -> tuple[list[str], bool]:
    if not value or not value.strip() or "\x00" in value:
        raise ValueError("path must be a non-empty repository-relative path")
    path = value.replace("\\", "/")
    if path.startswith("/") or path.startswith("//") or _WINDOWS_DRIVE.match(path):
        raise ValueError(f"absolute paths are not allowed: {value!r}")
    while path.startswith("./"):
        path = path[2:]
    explicit_directory = path.endswith("/") or path.endswith("/.")
    parts = path.split("/")
    if any(part == ".." for part in parts):
        raise ValueError(f"path traversal is not allowed: {value!r}")
    normalized_parts = [part for part in parts if part not in ("", ".")]
    if not normalized_parts:
        raise ValueError("path must identify a file or directory below the repository root")
    return normalized_parts, explicit_directory


def normalize_path(
    value: str,
    *,
    is_directory: bool | None = None,
    root: Path | None = None,
) -> str:
    """Normalize a repository-relative file or directory path to POSIX form."""
    normalized_parts, explicit_directory = _split_normalized_parts(value)
    normalized = "/".join(normalized_parts)
    if is_directory is not None:
        directory = bool(is_directory)
    elif root is not None:
        candidate = root.joinpath(*normalized_parts)
        if candidate.exists():
            directory = candidate.is_dir()
        else:
            directory = explicit_directory
    else:
        directory = explicit_directory
    if directory:
        return f"{normalized}/"
    return normalized


def normalize_directory_path(value: str) -> str:
    """Normalize a repository-relative directory path, ensuring a trailing slash."""
    return normalize_path(value, is_directory=True)


def is_directory_path(value: str, *, root: Path | None = None) -> bool:
    """Return True if value explicitly denotes a directory or resolves to one under root."""
    return normalize_path(value, root=root).endswith("/")


def paths_overlap(first: str, second: str) -> bool:
    """Return True if two claims target the same path or a strict ancestor/descendant."""
    first_base = normalize_path(first).rstrip("/")
    second_base = normalize_path(second).rstrip("/")
    if first_base == second_base:
        return True
    if second_base.startswith(f"{first_base}/"):
        return True
    if first_base.startswith(f"{second_base}/"):
        return True
    return False


def normalize_policy_pattern(pattern: str) -> str:
    normalized = pattern.replace("\\", "/")
    if not normalized or normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        raise ValueError("protected path must be a non-empty repository-relative pattern")
    if ".." in normalized.split("/"):
        raise ValueError("protected path patterns cannot traverse parents")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    if not normalized:
        raise ValueError("protected path pattern cannot identify the repository root")
    if any(char in normalized for char in "*?["):
        pathspec.PathSpec.from_lines("gitignore", [normalized])
        return normalized
    return normalize_path(normalized)


def policy_matches(pattern: str, path: str) -> bool:
    pattern = normalize_policy_pattern(pattern)
    path = normalize_path(path)
    if any(char in pattern for char in "*?["):
        spec = pathspec.PathSpec.from_lines("gitignore", [pattern])
        if spec.match_file(path.rstrip("/")):
            return True
        if path.endswith("/"):
            wildcard_index = min(
                (pattern.find(character) for character in "*?[" if character in pattern),
                default=len(pattern),
            )
            fixed_prefix = pattern[:wildcard_index]
            if fixed_prefix.endswith("/"):
                return paths_overlap(path, fixed_prefix)
        return False
    try:
        normalized_pattern = normalize_path(pattern)
    except ValueError:
        return False
    return paths_overlap(normalized_pattern, path)
