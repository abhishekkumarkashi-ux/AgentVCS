"""Non-executing Python AST extraction and bounded repository scanning."""

from __future__ import annotations

import ast
import copy
from dataclasses import dataclass
import fnmatch
import hashlib
import os
from pathlib import Path, PurePosixPath
import tokenize
from typing import Any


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
}
MAX_FILES = 5000
MAX_FILE_BYTES = 1_000_000
MAX_TOTAL_BYTES = 50_000_000


class AnalysisInputError(ValueError):
    """Raised when an analysis root or exclusion cannot be used safely."""


@dataclass(frozen=True)
class ScannedSource:
    path: str
    content_hash: str
    source: str | None
    error: str | None = None


class _RedactStringLiterals(ast.NodeTransformer):
    def visit_Constant(self, node: ast.Constant) -> ast.AST:
        if isinstance(node.value, str):
            return ast.copy_location(ast.Constant(value="<string>"), node)
        return node


def _annotation(node: ast.expr | None) -> str | None:
    if node is None:
        return None
    safe_node = _RedactStringLiterals().visit(copy.deepcopy(node))
    return ast.unparse(safe_node)


def _module_name(path: str) -> str:
    parts = list(PurePosixPath(path).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _qualified_name(parents: list[str], name: str) -> str:
    return ".".join([*parents, name])


def _parameters(arguments: ast.arguments) -> list[dict[str, Any]]:
    positional = [*arguments.posonlyargs, *arguments.args]
    defaults_start = len(positional) - len(arguments.defaults)
    result: list[dict[str, Any]] = []
    for index, parameter in enumerate(positional):
        result.append(
            {
                "name": parameter.arg,
                "kind": (
                    "positional_only"
                    if index < len(arguments.posonlyargs)
                    else "positional_or_keyword"
                ),
                "annotation": _annotation(parameter.annotation),
                "required": index < defaults_start,
            }
        )
    if arguments.vararg is not None:
        result.append(
            {
                "name": arguments.vararg.arg,
                "kind": "var_positional",
                "annotation": _annotation(arguments.vararg.annotation),
                "required": False,
            }
        )
    for parameter, default in zip(arguments.kwonlyargs, arguments.kw_defaults):
        result.append(
            {
                "name": parameter.arg,
                "kind": "keyword_only",
                "annotation": _annotation(parameter.annotation),
                "required": default is None,
            }
        )
    if arguments.kwarg is not None:
        result.append(
            {
                "name": arguments.kwarg.arg,
                "kind": "var_keyword",
                "annotation": _annotation(arguments.kwarg.annotation),
                "required": False,
            }
        )
    return result


class _SymbolVisitor(ast.NodeVisitor):
    def __init__(self) -> None:
        self.symbols: list[dict[str, Any]] = []
        self.calls: list[dict[str, Any]] = []
        self._parents: list[str] = []
        self._scopes: list[str] = []

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        qualified = _qualified_name(self._parents, node.name)
        self.symbols.append(
            {
                "kind": "class",
                "name": node.name,
                "qualified_name": qualified,
                "public": not node.name.startswith("_") and not self._parents,
                "line": node.lineno,
                "end_line": node.end_lineno,
                "bases": [_annotation(base) for base in node.bases],
                "decorators": [_annotation(decorator) for decorator in node.decorator_list],
                "parameters": [],
                "returns": None,
            }
        )
        self._parents.append(node.name)
        self._scopes.append("class")
        self.generic_visit(node)
        self._scopes.pop()
        self._parents.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node)

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        qualified = _qualified_name(self._parents, node.name)
        in_class = bool(self._scopes and self._scopes[-1] == "class")
        self.symbols.append(
            {
                "kind": "method" if in_class else "function",
                "name": node.name,
                "qualified_name": qualified,
                "public": not node.name.startswith("_")
                and (
                    not self._parents
                    or (in_class and not self._parents[-1].startswith("_"))
                ),
                "line": node.lineno,
                "end_line": node.end_lineno,
                "bases": [],
                "decorators": [_annotation(decorator) for decorator in node.decorator_list],
                "parameters": _parameters(node.args),
                "returns": _annotation(node.returns),
                "async": isinstance(node, ast.AsyncFunctionDef),
            }
        )
        self._parents.append(node.name)
        self._scopes.append("function")
        self.generic_visit(node)
        self._scopes.pop()
        self._parents.pop()

    def visit_Call(self, node: ast.Call) -> None:
        self.calls.append(
            {
                "expression": _annotation(node.func) or "",
                "name": node.func.id if isinstance(node.func, ast.Name) else (
                    node.func.attr if isinstance(node.func, ast.Attribute) else None
                ),
                "line": node.lineno,
                "column": node.col_offset,
                "caller": ".".join(self._parents) or None,
            }
        )
        self.generic_visit(node)


def analyze_source(path: str, source: str) -> dict[str, Any]:
    """Extract declarations and static references without importing the source."""
    relative = PurePosixPath(path).as_posix()
    result: dict[str, Any] = {
        "path": relative,
        "module": _module_name(relative),
        "syntax_error": None,
        "symbols": [],
        "imports": [],
        "calls": [],
    }
    try:
        tree = ast.parse(source, filename=relative, type_comments=True)
    except SyntaxError as error:
        result["syntax_error"] = {
            "message": error.msg,
            "line": error.lineno,
            "column": error.offset,
        }
        return result

    visitor = _SymbolVisitor()
    visitor.visit(tree)
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            name = node.target.id
            annotation = _annotation(node.annotation)
        elif isinstance(node, ast.Assign):
            names = [target.id for target in node.targets if isinstance(target, ast.Name)]
            for name in names:
                visitor.symbols.append(
                    {
                        "kind": "variable",
                        "name": name,
                        "qualified_name": name,
                        "public": not name.startswith("_"),
                        "line": node.lineno,
                        "end_line": node.end_lineno,
                        "bases": [],
                        "decorators": [],
                        "parameters": [],
                        "returns": None,
                        "annotation": None,
                    }
                )
            continue
        else:
            continue
        visitor.symbols.append(
            {
                "kind": "variable",
                "name": name,
                "qualified_name": name,
                "public": not name.startswith("_"),
                "line": node.lineno,
                "end_line": node.end_lineno,
                "bases": [],
                "decorators": [],
                "parameters": [],
                "returns": None,
                "annotation": annotation,
            }
        )
    imports: list[dict[str, Any]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(
                {
                    "kind": "import",
                    "module": alias.name,
                    "level": 0,
                    "name": None,
                    "alias": alias.asname,
                    "line": node.lineno,
                }
                for alias in node.names
            )
        elif isinstance(node, ast.ImportFrom):
            imports.extend(
                {
                    "kind": "from_import",
                    "module": node.module or "",
                    "level": node.level,
                    "name": alias.name,
                    "alias": alias.asname,
                    "line": node.lineno,
                }
                for alias in node.names
            )
    for node in tree.body:
        if isinstance(node, ast.Import):
            bindings = [
                (alias.asname or alias.name.split(".", 1)[0], alias.name)
                for alias in node.names
            ]
        elif isinstance(node, ast.ImportFrom):
            bindings = [
                (alias.asname or alias.name, alias.name)
                for alias in node.names
                if alias.name != "*"
            ]
        else:
            continue
        for bound_name, imported_name in bindings:
            visitor.symbols.append(
                {
                    "kind": "imported_symbol",
                    "name": bound_name,
                    "qualified_name": bound_name,
                    "public": not bound_name.startswith("_"),
                    "line": node.lineno,
                    "end_line": node.end_lineno,
                    "bases": [],
                    "decorators": [],
                    "parameters": [],
                    "returns": None,
                    "imported_name": imported_name,
                }
            )
    result.update(
        symbols=sorted(visitor.symbols, key=lambda symbol: (symbol["line"], symbol["qualified_name"])),
        imports=sorted(imports, key=lambda item: (item["line"], item["module"], item["name"] or "")),
        calls=sorted(visitor.calls, key=lambda item: (item["line"], item["column"])),
    )
    return result


def _validate_exclusions(exclusions: list[str] | None) -> list[str]:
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
        for pattern in _validate_exclusions(exclusions)
    )


def scan_python_sources(
    repository_root: str | Path,
    exclusions: list[str] | None = None,
) -> dict[str, ScannedSource]:
    """Read bounded regular Python files under a trusted repository root."""
    root = Path(repository_root).resolve(strict=True)
    if not root.is_dir():
        raise AnalysisInputError("configured repository is not a directory")
    patterns = _validate_exclusions(exclusions)
    results: dict[str, ScannedSource] = {}
    total_bytes = 0

    for current, directories, filenames in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        relative_directory = current_path.relative_to(root).as_posix()
        directories[:] = sorted(
            directory
            for directory in directories
            if directory not in DEFAULT_EXCLUDED_DIRECTORIES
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
            if not filename.endswith(".py"):
                continue
            file_path = current_path / filename
            if file_path.is_symlink() or not file_path.is_file():
                continue
            relative = file_path.relative_to(root).as_posix()
            if any(fnmatch.fnmatchcase(relative, pattern) for pattern in patterns):
                continue
            if len(results) >= MAX_FILES:
                raise AnalysisInputError(f"repository contains more than {MAX_FILES} Python files")
            try:
                size = file_path.stat().st_size
                if size > MAX_FILE_BYTES:
                    results[relative] = ScannedSource(
                        relative,
                        "",
                        None,
                        f"file exceeds the analysis size limit ({MAX_FILE_BYTES} bytes)",
                    )
                    continue
                if total_bytes + size > MAX_TOTAL_BYTES:
                    results[relative] = ScannedSource(
                        relative,
                        "",
                        None,
                        f"repository exceeds the source budget ({MAX_TOTAL_BYTES} bytes)",
                    )
                    continue
                total_bytes += size
                with tokenize.open(file_path) as source_file:
                    source = source_file.read()
            except (OSError, UnicodeError, SyntaxError) as error:
                results[relative] = ScannedSource(
                    relative,
                    "",
                    None,
                    f"could not read source: {type(error).__name__}",
                )
                continue
            content_hash = hashlib.sha256(source.encode("utf-8")).hexdigest()
            results[relative] = ScannedSource(relative, content_hash, source)
    return results
