"""Non-executing Python AST extraction and bounded repository scanning."""

from __future__ import annotations

import ast
import copy
from pathlib import Path, PurePosixPath
from typing import Any

from server.analysis.scanner import (
    DEFAULT_EXCLUDED_DIRECTORIES,
    MAX_FILES,
    MAX_FILE_BYTES,
    MAX_TOTAL_BYTES,
    AnalysisInputError,
    ScannedSource,
    is_excluded_path,
    is_test_path,
    scan_project_sources,
    validate_exclusions as _validate_exclusions,
)

_FASTAPI_METHODS = {"get", "post", "put", "patch", "delete", "options", "head"}
_MAX_ROUTE_LITERAL_LEN = 200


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


def _safe_route_path_literal(node: ast.expr | None) -> str | None:
    """Return a clean URL route string only if it looks like a URL path (no secrets)."""
    if (
        isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node.value.startswith("/")
        and len(node.value) <= _MAX_ROUTE_LITERAL_LEN
        and "://" not in node.value
        and "?" not in node.value
    ):
        return node.value
    return None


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


def _extract_model_fields(node: ast.ClassDef) -> list[dict[str, Any]]:
    """Extract Pydantic / dataclass fields cleanly with type annotations and requiredness."""
    fields: list[dict[str, Any]] = []
    for stmt in node.body:
        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            name = stmt.target.id
            if name.startswith("_") or name == "model_config":
                continue
            ann = _annotation(stmt.annotation) or "Any"
            required = True
            if "| None" in ann or "Optional[" in ann:
                required = False
            if stmt.value is not None:
                if isinstance(stmt.value, ast.Call):
                    has_ellipsis = any(
                        isinstance(arg, ast.Constant) and arg.value is Ellipsis
                        for arg in stmt.value.args
                    )
                    has_default_kw = any(
                        kw.arg in {"default", "default_factory"} for kw in stmt.value.keywords
                    )
                    required = has_ellipsis or not has_default_kw
                else:
                    required = False
            fields.append(
                {
                    "name": name,
                    "type": ann,
                    "required": required,
                }
            )
    return fields


def _extract_router_prefixes(tree: ast.Module) -> dict[str, str]:
    prefixes: dict[str, str] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            var_name = stmt.targets[0].id
            if isinstance(stmt.value, ast.Call):
                callee = stmt.value.func.id if isinstance(stmt.value.func, ast.Name) else (
                    stmt.value.func.attr if isinstance(stmt.value.func, ast.Attribute) else ""
                )
                if callee == "APIRouter":
                    prefix = ""
                    for kw in stmt.value.keywords:
                        if kw.arg == "prefix":
                            lit = _safe_route_path_literal(kw.value)
                            if lit:
                                prefix = lit.rstrip("/")
                    prefixes[var_name] = prefix
    return prefixes


def _extract_fastapi_endpoint(
    decorator: ast.expr,
    func_node: ast.FunctionDef | ast.AsyncFunctionDef,
    router_prefixes: dict[str, str],
) -> dict[str, Any] | None:
    if not isinstance(decorator, ast.Call) or not isinstance(decorator.func, ast.Attribute):
        return None
    method_lower = decorator.func.attr.lower()
    if method_lower not in _FASTAPI_METHODS:
        return None
    router_name = decorator.func.value.id if isinstance(decorator.func.value, ast.Name) else ""
    prefix = router_prefixes.get(router_name, "")
    raw_path = _safe_route_path_literal(decorator.args[0]) if decorator.args else None
    if raw_path is None:
        return None
    full_path = f"{prefix}{raw_path}" if prefix else raw_path
    if not full_path.startswith("/"):
        full_path = "/" + full_path

    response_schema: str | None = _annotation(func_node.returns)
    for kw in decorator.keywords:
        if kw.arg == "response_model":
            response_schema = _annotation(kw.value)

    request_schema: str | None = None
    auth_required = False
    for arg in [*func_node.args.posonlyargs, *func_node.args.args, *func_node.args.kwonlyargs]:
        ann = _annotation(arg.annotation)
        if arg.arg in {"request", "db", "self"} or ann in {None, "Request", "str", "int", "bool"}:
            continue
        if "User" in (ann or "") and ("current_user" in arg.arg or "Depends" in ast.dump(func_node.args)):
            auth_required = True
            continue
        if request_schema is None and ann and ann[0].isupper():
            request_schema = ann
    if "get_current_user" in ast.dump(func_node.args) or "current_human" in ast.dump(func_node.args):
        auth_required = True

    return {
        "method": method_lower.upper(),
        "path": full_path,
        "handler": func_node.name,
        "request_schema": request_schema,
        "response_schema": response_schema,
        "auth_required": auth_required,
        "line": func_node.lineno,
    }


class _SymbolVisitor(ast.NodeVisitor):
    def __init__(self, router_prefixes: dict[str, str]) -> None:
        self.symbols: list[dict[str, Any]] = []
        self.calls: list[dict[str, Any]] = []
        self.api_endpoints: list[dict[str, Any]] = []
        self._router_prefixes = router_prefixes
        self._parents: list[str] = []
        self._scopes: list[str] = []

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        qualified = _qualified_name(self._parents, node.name)
        bases = [_annotation(base) for base in node.bases]
        model_fields = (
            _extract_model_fields(node)
            if any("BaseModel" in (b or "") for b in bases)
            else []
        )
        self.symbols.append(
            {
                "kind": "class",
                "name": node.name,
                "qualified_name": qualified,
                "public": not node.name.startswith("_") and not self._parents,
                "line": node.lineno,
                "end_line": node.end_lineno,
                "bases": bases,
                "decorators": [_annotation(decorator) for decorator in node.decorator_list],
                "parameters": [],
                "returns": None,
                "fields": model_fields,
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
        for decorator in node.decorator_list:
            endpoint = _extract_fastapi_endpoint(decorator, node, self._router_prefixes)
            if endpoint is not None:
                self.api_endpoints.append(endpoint)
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
        "language": "python",
        "module": _module_name(relative),
        "is_test": is_test_path(relative),
        "syntax_error": None,
        "symbols": [],
        "imports": [],
        "calls": [],
        "api_endpoints": [],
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

    router_prefixes = _extract_router_prefixes(tree)
    visitor = _SymbolVisitor(router_prefixes)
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
        for local_name, target in bindings:
            if not local_name.startswith("_"):
                visitor.symbols.append(
                    {
                        "kind": "reexport",
                        "name": local_name,
                        "qualified_name": local_name,
                        "public": True,
                        "line": node.lineno,
                        "end_line": node.end_lineno,
                        "bases": [],
                        "decorators": [],
                        "parameters": [],
                        "returns": target,
                    }
                )

    result["symbols"] = visitor.symbols
    result["imports"] = imports
    result["calls"] = visitor.calls
    result["api_endpoints"] = visitor.api_endpoints
    return result


def scan_python_sources(
    repository_root: str | Path,
    exclusions: list[str] | None = None,
) -> dict[str, ScannedSource]:
    """Read bounded regular Python files under a trusted repository root."""
    return scan_project_sources(repository_root, exclusions, languages={"python"})
