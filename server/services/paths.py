"""Path validation and overlap rules shared by claim operations."""

import re

import pathspec


_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:")


def normalize_path(value: str) -> str:
    if not value or "\x00" in value:
        raise ValueError("path must be a non-empty repository-relative path")
    path = value.replace("\\", "/")
    if path.startswith("/") or path.startswith("//") or _WINDOWS_DRIVE.match(path):
        raise ValueError(f"absolute paths are not allowed: {value!r}")
    while path.startswith("./"):
        path = path[2:]
    is_directory = path.endswith("/")
    parts = path.split("/")
    if any(part == ".." for part in parts):
        raise ValueError(f"path traversal is not allowed: {value!r}")
    normalized_parts = [part for part in parts if part not in ("", ".")]
    if not normalized_parts:
        raise ValueError("path must identify a file or directory below the repository root")
    normalized = "/".join(normalized_parts)
    if is_directory:
        normalized += "/"
    return normalized


def paths_overlap(first: str, second: str) -> bool:
    first = normalize_path(first)
    second = normalize_path(second)
    if first == second:
        return True
    if first.endswith("/") and second.startswith(first):
        return True
    if second.endswith("/") and first.startswith(second):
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
