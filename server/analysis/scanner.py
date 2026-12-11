"""Bounded, non-executing multi-language source discovery for static analysis."""

from __future__ import annotations

from dataclasses import dataclass
import fnmatch
import hashlib
import os
from pathlib import Path, PurePosixPath
import tokenize

DEFAULT_EXCLUDED_DIRECTORIES = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    "node_modules",
    "build",
    "dist",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
    "generated",
    "target",
    ".next",
    ".avcs",
}

MAX_FILES = 5000
MAX_FILE_BYTES = 1_000_000
MAX_TOTAL_BYTES = 50_000_000

EXTENSION_LANGUAGES: dict[str, str] = {
    ".py": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "jsx",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "tsx",
}

OPENAPI_FILENAMES = {"openapi.json", "openapi.yaml", "openapi.yml"}


class AnalysisInputError(ValueError):
    """Raised when an analysis root or exclusion cannot be used safely."""


@dataclass(frozen=True)
class ScannedSource:
    path: str
    content_hash: str
    source: str | None
    error: str | None = None
    language: str = "python"


def classify_source_language(path: str | PurePosixPath) -> str | None:
    """Return canonical language identifier for supported files, or None if unsupported."""
    posix = PurePosixPath(str(path).replace("\\", "/"))
    name_lower = posix.name.lower()
    if name_lower in OPENAPI_FILENAMES or name_lower.endswith(
        (".openapi.json", ".openapi.yaml", ".openapi.yml")
    ):
        return "openapi"
    return EXTENSION_LANGUAGES.get(posix.suffix.lower())


def is_test_path(path: str) -> bool:
    """Heuristically tag repository test files across Python and JS/TS conventions."""
    posix = PurePosixPath(path.replace("\\", "/"))
    parts_lower = [part.lower() for part in posix.parts]
    name_lower = posix.name.lower()
    if any(part in {"tests", "test", "__tests__"} for part in parts_lower[:-1]):
        return True
    if name_lower.startswith("test_") or name_lower.endswith("_test.py"):
        return True
    if ".test." in name_lower or ".spec." in name_lower:
        return True
    return False


def validate_exclusions(exclusions: list[str] | None) -> list[str]:
    validated: list[str] = []
    for pattern in exclusions or []:
        if (
            not pattern
            or len(pattern) > 1000
            or "\0" in pattern
            or pattern.startswith(("/", "\\"))
            or any(part == ".." for part in pattern.replace("\\", "/").split("/"))
        ):
            raise AnalysisInputError("exclusions must be repository-relative patterns")
        validated.append(pattern.replace("\\", "/").strip("/"))
    return validated


def is_excluded_path(path: str, exclusions: list[str] | None) -> bool:
    normalized = path.replace("\\", "/")
    return any(
        fnmatch.fnmatchcase(normalized, pattern)
        or (
            not any(character in pattern for character in "*?[")
            and normalized.startswith(pattern.rstrip("/") + "/")
        )
        for pattern in validate_exclusions(exclusions)
    )


def scan_project_sources(
    repository_root: str | Path,
    exclusions: list[str] | None = None,
    *,
    languages: set[str] | None = None,
) -> dict[str, ScannedSource]:
    """Read bounded supported source and OpenAPI files under a trusted repository root."""
    root = Path(repository_root).resolve(strict=True)
    if not root.is_dir():
        raise AnalysisInputError("configured repository is not a directory")
    patterns = validate_exclusions(exclusions)
    results: dict[str, ScannedSource] = {}
    total_bytes = 0

    for current, directories, filenames in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        relative_directory = current_path.relative_to(root).as_posix()
        directories[:] = sorted(
            directory
            for directory in directories
            if directory not in DEFAULT_EXCLUDED_DIRECTORIES
            and not directory.startswith(".venv")
            and not (current_path / directory).is_symlink()
            and not any(
                fnmatch.fnmatchcase(
                    (PurePosixPath(relative_directory) / directory).as_posix(),
                    pattern,
                )
                for pattern in patterns
            )
        )
        for filename in sorted(filenames):
            file_path = current_path / filename
            if file_path.is_symlink() or not file_path.is_file():
                continue
            relative = file_path.relative_to(root).as_posix()
            language = classify_source_language(relative)
            if language is None:
                continue
            if languages is not None and language not in languages:
                continue
            if any(fnmatch.fnmatchcase(relative, pattern) for pattern in patterns):
                continue
            if len(results) >= MAX_FILES:
                raise AnalysisInputError(f"repository contains more than {MAX_FILES} analyzed files")
            try:
                size = file_path.stat().st_size
                if size > MAX_FILE_BYTES:
                    results[relative] = ScannedSource(
                        relative,
                        "",
                        None,
                        f"file exceeds the analysis size limit ({MAX_FILE_BYTES} bytes)",
                        language=language,
                    )
                    continue
                if total_bytes + size > MAX_TOTAL_BYTES:
                    results[relative] = ScannedSource(
                        relative,
                        "",
                        None,
                        f"repository exceeds the source budget ({MAX_TOTAL_BYTES} bytes)",
                        language=language,
                    )
                    continue
                total_bytes += size
                if language == "python":
                    with tokenize.open(file_path) as source_file:
                        source = source_file.read()
                else:
                    source = file_path.read_text(encoding="utf-8")
            except (OSError, UnicodeError, SyntaxError) as error:
                results[relative] = ScannedSource(
                    relative,
                    "",
                    None,
                    f"could not read source: {type(error).__name__}",
                    language=language,
                )
                continue
            content_hash = hashlib.sha256(source.encode("utf-8")).hexdigest()
            results[relative] = ScannedSource(relative, content_hash, source, language=language)
    return results
