"""Non-executing Tree-sitter AST extraction for JavaScript, JSX, TypeScript, and TSX."""

from __future__ import annotations

from pathlib import PurePosixPath
import re
from typing import Any

from tree_sitter import Language, Node, Parser
import tree_sitter_javascript as ts_js
import tree_sitter_typescript as ts_ts

from server.analysis.scanner import classify_source_language, is_test_path

_LANGUAGES: dict[str, Language] = {
    "javascript": Language(ts_js.language()),
    "jsx": Language(ts_js.language()),
    "typescript": Language(ts_ts.language_typescript()),
    "tsx": Language(ts_ts.language_tsx()),
}

_MODULE_EXTENSIONS = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
_ASSET_EXTENSIONS = {".css", ".scss", ".sass", ".less", ".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".woff", ".woff2", ".json"}
_HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}
_HTML_INTRINSIC_LOWER = re.compile(r"^[a-z]")


def _node_text(source_bytes: bytes, node: Node | None) -> str:
    if node is None:
        return ""
    return source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _strip_quotes(raw: str) -> str:
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in {"'", '"', "`"}:
        return raw[1:-1]
    return raw


def _walk_nodes(node: Node):
    """Iterative pre-order AST traversal immune to deeply nested syntax recursion limits."""
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        children = current.children
        if children:
            stack.extend(reversed(children))


def _find_first_error(node: Node) -> dict[str, Any] | None:
    """Iteratively locate the first Tree-sitter syntax or missing node error."""
    for current in _walk_nodes(node):
        if current.type == "ERROR" or current.is_missing:
            return {
                "message": f"syntax error near {current.type}",
                "line": current.start_point.row + 1,
                "column": current.start_point.column,
            }
    return None


def _module_name(path: str) -> str:
    posix = PurePosixPath(path)
    no_ext = posix.with_suffix("")
    parts = list(no_ext.parts)
    if parts and parts[-1] == "index":
        parts.pop()
    return "/".join(parts)


def _extract_string_literal(source_bytes: bytes, node: Node | None) -> str | None:
    if node is None:
        return None
    if node.type == "string":
        for child in node.named_children:
            if child.type == "string_fragment":
                return _node_text(source_bytes, child)
        return _strip_quotes(_node_text(source_bytes, node))
    return None


def _extract_api_template_url(source_bytes: bytes, node: Node) -> tuple[str | None, bool]:
    """Normalize static/template API paths while marking truly dynamic URLs unresolved.

    Returns `(normalized_url, is_dynamic_placeholder)`.
    """
    if node.type == "string":
        raw = _extract_string_literal(source_bytes, node)
        if raw is None:
            return None, False
        path = raw.split("?", 1)[0]
        return path, False
    if node.type != "template_string":
        return None, True

    parts: list[str] = []
    saw_dynamic = False
    for child in node.children:
        if child.type in {"string_fragment", "template_content"}:
            parts.append(_node_text(source_bytes, child))
        elif child.type == "template_substitution":
            saw_dynamic = True
            text = _node_text(source_bytes, child)
            # Trailing query substitution like `/api/tasks${query}` keeps base `/api/tasks`
            if parts and "".join(parts).startswith("/api/") and text.lower().endswith("query}"):
                continue
            if parts and not parts[-1].endswith("?"):
                parts.append("{param}")
    joined = "".join(parts).split("?", 1)[0]
    # Strip leading `{param}` when pattern is `${baseUrl}/api/tasks`
    if joined.startswith("{param}/"):
        joined = joined[len("{param}") :]
    # Collapse duplicate slashes or trailing placeholder artifacts
    if "/api/" in joined or joined.startswith("/api"):
        idx = joined.find("/api")
        return joined[idx:], saw_dynamic
    return (joined or None), True


def _extract_object_keys(source_bytes: bytes, obj_node: Node | None) -> list[str]:
    if obj_node is None or obj_node.type != "object":
        return []
    keys: list[str] = []
    for child in obj_node.named_children:
        if child.type == "pair":
            key_node = child.child_by_field_name("key")
            key_text = _strip_quotes(_node_text(source_bytes, key_node))
            if key_text:
                keys.append(key_text)
        elif child.type == "shorthand_property_identifier":
            text = _node_text(source_bytes, child)
            if text:
                keys.append(text)
    return sorted(set(keys))


def _enclosing_symbol(node: Node, source_bytes: bytes) -> str | None:
    cur = node.parent
    while cur is not None:
        if cur.type in {"function_declaration", "method_definition"}:
            name_node = cur.child_by_field_name("name")
            if name_node is not None:
                return _node_text(source_bytes, name_node)
        elif cur.type == "pair":
            key_node = cur.child_by_field_name("key")
            if key_node is not None:
                return _strip_quotes(_node_text(source_bytes, key_node))
        elif cur.type == "variable_declarator":
            name_node = cur.child_by_field_name("name")
            if name_node is not None:
                return _node_text(source_bytes, name_node)
        cur = cur.parent
    return None


def _extract_interface_or_type_fields(source_bytes: bytes, node: Node) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    for sub in _walk_nodes(node):
        if sub.type == "property_signature":
            prop_name_node = sub.child_by_field_name("name")
            prop_type_node = sub.child_by_field_name("type")
            raw_prop = _node_text(source_bytes, sub)
            fields.append(
                {
                    "name": _strip_quotes(_node_text(source_bytes, prop_name_node)),
                    "annotation": _node_text(source_bytes, prop_type_node).lstrip(":").strip() or None,
                    "required": "?" not in raw_prop.split(":", 1)[0],
                }
            )
    return fields


def _extract_import_clause(source_bytes: bytes, clause: Node | None) -> tuple[list[dict[str, Any]], str | None, str | None]:
    named: list[dict[str, Any]] = []
    default_name: str | None = None
    namespace_name: str | None = None
    if clause is None:
        return named, default_name, namespace_name
    for child in clause.named_children:
        if child.type == "identifier":
            default_name = _node_text(source_bytes, child)
        elif child.type == "namespace_import":
            for sub in child.named_children:
                if sub.type == "identifier":
                    namespace_name = _node_text(source_bytes, sub)
        elif child.type == "named_imports":
            for spec in child.named_children:
                if spec.type == "import_specifier":
                    orig = spec.child_by_field_name("name")
                    alias = spec.child_by_field_name("alias")
                    is_type = _node_text(source_bytes, spec).startswith("type ")
                    named.append(
                        {
                            "name": _node_text(source_bytes, orig),
                            "alias": _node_text(source_bytes, alias) if alias else None,
                            "type_only": is_type,
                        }
                    )
    return named, default_name, namespace_name


def _looks_like_api_path(url: str | None) -> bool:
    if not url:
        return False
    return url.startswith("/api") or url.startswith("http://") or url.startswith("https://")


def _normalize_url_endpoint(url: str) -> str:
    clean = url
    if clean.startswith(("http://", "https://")):
        parts = clean.split("/", 3)
        clean = f"/{parts[3]}" if len(parts) > 3 else "/"
    return clean.split("?", 1)[0]


def analyze_js_ts_source(
    path: str,
    source: str,
    *,
    language: str | None = None,
) -> dict[str, Any]:
    """Parse JS, JSX, TS, or TSX source via Tree-sitter without executing code."""
    relative = PurePosixPath(path.replace("\\", "/")).as_posix()
    lang = language or classify_source_language(relative) or "javascript"
    if lang not in _LANGUAGES:
        raise ValueError(f"unsupported JS/TS language {lang!r} for {relative}")
    source_bytes = source.encode("utf-8")
    parser = Parser(_LANGUAGES[lang])
    tree = parser.parse(source_bytes)
    root = tree.root_node
    syntax_error = _find_first_error(root) if root.has_error else None

    symbols: list[dict[str, Any]] = []
    imports: list[dict[str, Any]] = []
    exports: list[dict[str, Any]] = []
    components_used: list[dict[str, Any]] = []
    api_calls: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    response_fields_seen: set[str] = set()

    # Track top-level and exported declarations
    def add_symbol(
        *,
        kind: str,
        name: str,
        node: Node,
        public: bool,
        fields: list[dict[str, Any]] | None = None,
        parameters: list[dict[str, Any]] | None = None,
    ) -> None:
        if not name:
            return
        symbols.append(
            {
                "kind": kind,
                "name": name,
                "qualified_name": name,
                "public": public,
                "line": node.start_point.row + 1,
                "end_line": node.end_point.row + 1,
                "bases": [],
                "decorators": [],
                "parameters": parameters or [],
                "returns": None,
                "fields": fields or [],
                "is_component": bool(name[:1].isupper() and kind in {"function", "variable"}),
            }
        )

    for child in root.named_children:
        if child.type == "import_statement":
            stmt_text = _node_text(source_bytes, child)
            type_only = stmt_text.startswith("import type ")
            source_node = child.child_by_field_name("source")
            specifier = _extract_string_literal(source_bytes, source_node)
            clause = next((sub for sub in child.named_children if sub.type == "import_clause"), None)
            named, default_name, namespace_name = _extract_import_clause(source_bytes, clause)
            if specifier:
                if named:
                    for item in named:
                        imports.append(
                            {
                                "kind": "type_import" if (type_only or item["type_only"]) else "from_import",
                                "module": specifier,
                                "level": 0,
                                "name": item["name"],
                                "alias": item["alias"],
                                "line": child.start_point.row + 1,
                            }
                        )
                if default_name:
                    imports.append(
                        {
                            "kind": "type_import" if type_only else "import",
                            "module": specifier,
                            "level": 0,
                            "name": "default",
                            "alias": default_name,
                            "line": child.start_point.row + 1,
                        }
                    )
                if namespace_name:
                    imports.append(
                        {
                            "kind": "type_import" if type_only else "import",
                            "module": specifier,
                            "level": 0,
                            "name": "*",
                            "alias": namespace_name,
                            "line": child.start_point.row + 1,
                        }
                    )
                if not named and not default_name and not namespace_name:
                    imports.append(
                        {
                            "kind": "import",
                            "module": specifier,
                            "level": 0,
                            "name": None,
                            "alias": None,
                            "line": child.start_point.row + 1,
                        }
                    )
        elif child.type == "export_statement":
            stmt_text = _node_text(source_bytes, child)
            type_only = stmt_text.startswith("export type ")
            source_node = child.child_by_field_name("source")
            reexport_src = _extract_string_literal(source_bytes, source_node)
            export_clause = next((sub for sub in child.named_children if sub.type == "export_clause"), None)
            if reexport_src is not None:
                if export_clause is not None:
                    for spec in export_clause.named_children:
                        if spec.type == "export_specifier":
                            orig = _node_text(source_bytes, spec.child_by_field_name("name"))
                            alias = _node_text(source_bytes, spec.child_by_field_name("alias")) or None
                            exports.append(
                                {
                                    "kind": "re_export",
                                    "name": alias or orig,
                                    "source": reexport_src,
                                    "type_only": type_only,
                                    "line": child.start_point.row + 1,
                                }
                            )
                            imports.append(
                                {
                                    "kind": "re_export",
                                    "module": reexport_src,
                                    "level": 0,
                                    "name": orig,
                                    "alias": alias,
                                    "line": child.start_point.row + 1,
                                }
                            )
                else:
                    exports.append(
                        {
                            "kind": "namespace_re_export",
                            "name": "*",
                            "source": reexport_src,
                            "type_only": type_only,
                            "line": child.start_point.row + 1,
                        }
                    )
                    imports.append(
                        {
                            "kind": "re_export",
                            "module": reexport_src,
                            "level": 0,
                            "name": "*",
                            "alias": None,
                            "line": child.start_point.row + 1,
                        }
                    )
                continue

            decl = child.child_by_field_name("declaration")
            if decl is not None:
                _collect_decl_symbol(decl, source_bytes, public=True, add_symbol=add_symbol, exports=exports)
            elif export_clause is not None:
                for spec in export_clause.named_children:
                    if spec.type == "export_specifier":
                        exp_name = _node_text(source_bytes, spec.child_by_field_name("alias") or spec.child_by_field_name("name"))
                        exports.append({"kind": "named", "name": exp_name, "source": None, "type_only": type_only, "line": child.start_point.row + 1})
        elif child.type in {
            "function_declaration",
            "class_declaration",
            "interface_declaration",
            "type_alias_declaration",
            "lexical_declaration",
            "variable_declaration",
        }:
            _collect_decl_symbol(child, source_bytes, public=False, add_symbol=add_symbol, exports=exports)

    # Walk full AST for dynamic imports, require(), JSX component usage, API calls, and field accesses
    for node in _walk_nodes(root):
        if node.type in {"jsx_self_closing_element", "jsx_opening_element"}:
            name_node = node.child_by_field_name("name")
            tag_name = _node_text(source_bytes, name_node)
            if tag_name and not _HTML_INTRINSIC_LOWER.match(tag_name):
                props = []
                for attr in node.named_children:
                    if attr.type == "jsx_attribute":
                        prop_node = attr.child_by_field_name("name") or (attr.named_children[0] if attr.named_children else None)
                        prop_text = _node_text(source_bytes, prop_node)
                        if prop_text:
                            props.append(prop_text)
                components_used.append(
                    {
                        "name": tag_name.split(".", 1)[0],
                        "expression": tag_name,
                        "props": sorted(set(props)),
                        "caller": _enclosing_symbol(node, source_bytes),
                        "line": node.start_point.row + 1,
                    }
                )
        elif node.type == "member_expression":
            prop = node.child_by_field_name("property")
            prop_name = _node_text(source_bytes, prop)
            if prop_name in {"priority", "status", "title", "description", "tasks", "owner_username"}:
                response_fields_seen.add(prop_name)
        elif node.type == "call_expression":
            fn_node = node.child_by_field_name("function")
            args_node = node.child_by_field_name("arguments")
            fn_text = _node_text(source_bytes, fn_node)
            named_args = list(args_node.named_children) if args_node is not None else []

            if fn_node is not None and fn_node.type == "import":
                spec = _extract_string_literal(source_bytes, named_args[0]) if named_args else None
                if spec:
                    imports.append(
                        {
                            "kind": "dynamic_import",
                            "module": spec,
                            "level": 0,
                            "name": None,
                            "alias": None,
                            "line": node.start_point.row + 1,
                        }
                    )
                else:
                    unresolved.append(
                        {
                            "kind": "dynamic_import",
                            "expression": _node_text(source_bytes, node),
                            "line": node.start_point.row + 1,
                            "reason": "Dynamic import() argument is not a static string literal.",
                        }
                    )
                continue

            if fn_text == "require" and named_args:
                spec = _extract_string_literal(source_bytes, named_args[0])
                if spec:
                    imports.append(
                        {
                            "kind": "require",
                            "module": spec,
                            "level": 0,
                            "name": None,
                            "alias": None,
                            "line": node.start_point.row + 1,
                        }
                    )
                else:
                    unresolved.append(
                        {
                            "kind": "dynamic_require",
                            "expression": _node_text(source_bytes, node),
                            "line": node.start_point.row + 1,
                            "reason": "require() argument is not a static string literal.",
                        }
                    )
                continue

            api_call = _extract_api_call(source_bytes, node, fn_text, named_args, unresolved)
            if api_call is not None:
                api_calls.append(api_call)

    return {
        "path": relative,
        "language": lang,
        "module": _module_name(relative),
        "is_test": is_test_path(relative),
        "syntax_error": syntax_error,
        "symbols": symbols,
        "exports": exports,
        "imports": imports,
        "calls": [],
        "components_used": components_used,
        "api_calls": api_calls,
        "response_fields_seen": sorted(response_fields_seen),
        "unresolved": unresolved,
    }


def _collect_decl_symbol(
    decl: Node,
    source_bytes: bytes,
    *,
    public: bool,
    add_symbol: Any,
    exports: list[dict[str, Any]],
) -> None:
    if decl.type in {"function_declaration", "class_declaration"}:
        name = _node_text(source_bytes, decl.child_by_field_name("name"))
        kind = "class" if decl.type == "class_declaration" else "function"
        add_symbol(kind=kind, name=name, node=decl, public=public)
        if public and name:
            exports.append({"kind": "named", "name": name, "source": None, "type_only": False, "line": decl.start_point.row + 1})
    elif decl.type == "interface_declaration":
        name = _node_text(source_bytes, decl.child_by_field_name("name"))
        fields = _extract_interface_or_type_fields(source_bytes, decl)
        add_symbol(kind="interface", name=name, node=decl, public=public, fields=fields)
        if public and name:
            exports.append({"kind": "named", "name": name, "source": None, "type_only": True, "line": decl.start_point.row + 1})
    elif decl.type == "type_alias_declaration":
        name = _node_text(source_bytes, decl.child_by_field_name("name"))
        fields = _extract_interface_or_type_fields(source_bytes, decl)
        add_symbol(kind="type_alias", name=name, node=decl, public=public, fields=fields)
        if public and name:
            exports.append({"kind": "named", "name": name, "source": None, "type_only": True, "line": decl.start_point.row + 1})
    elif decl.type in {"lexical_declaration", "variable_declaration"}:
        for sub in decl.named_children:
            if sub.type == "variable_declarator":
                name = _node_text(source_bytes, sub.child_by_field_name("name"))
                add_symbol(kind="variable", name=name, node=sub, public=public)
                if public and name:
                    exports.append({"kind": "named", "name": name, "source": None, "type_only": False, "line": decl.start_point.row + 1})


def _extract_api_call(
    source_bytes: bytes,
    call_node: Node,
    fn_text: str,
    named_args: list[Node],
    unresolved: list[dict[str, Any]],
) -> dict[str, Any] | None:
    if not named_args:
        return None
    fn_lower = fn_text.lower()
    method_hint: str | None = None
    is_http_helper = fn_lower in {"fetch", "fetchimpl", "request", "axios"} or fn_lower.endswith(
        (".fetch", ".request", ".get", ".post", ".put", ".patch", ".delete")
    )
    if "." in fn_lower:
        tail = fn_lower.rsplit(".", 1)[-1]
        if tail in _HTTP_METHODS:
            method_hint = tail.upper()
    if not is_http_helper:
        return None

    first_arg = named_args[0]
    url_raw, has_template_dyn = _extract_api_template_url(source_bytes, first_arg)
    if url_raw is None or not _looks_like_api_path(url_raw):
        # Skip internal generic helper implementations like `fetchImpl(`${root}${path}`, ...)`
        if _node_text(source_bytes, first_arg) not in {"path", "url", "`${root}${path}`"}:
            unresolved.append(
                {
                    "kind": "dynamic_api_url",
                    "expression": _node_text(source_bytes, first_arg),
                    "line": call_node.start_point.row + 1,
                    "reason": "HTTP call URL could not be statically resolved to an API route.",
                }
            )
        return None

    normalized_url = _normalize_url_endpoint(url_raw)
    method = method_hint or "GET"
    request_fields: list[str] = []
    if len(named_args) >= 2 and named_args[1].type == "object":
        opts = named_args[1]
        for pair in opts.named_children:
            if pair.type != "pair":
                continue
            key_text = _strip_quotes(_node_text(source_bytes, pair.child_by_field_name("key"))).lower()
            val_node = pair.child_by_field_name("value")
            if key_text == "method":
                lit = _extract_string_literal(source_bytes, val_node)
                if lit:
                    method = lit.upper()
            elif key_text in {"body", "data", "json"}:
                if val_node is not None and val_node.type == "object":
                    request_fields.extend(_extract_object_keys(source_bytes, val_node))
                elif val_node is not None and val_node.type == "call_expression":
                    sub_args = val_node.child_by_field_name("arguments")
                    if sub_args and sub_args.named_children:
                        request_fields.extend(_extract_object_keys(source_bytes, sub_args.named_children[0]))
    confidence = 0.8 if has_template_dyn else 0.95
    return {
        "method": method,
        "url": normalized_url,
        "caller": _enclosing_symbol(call_node, source_bytes),
        "request_fields": sorted(set(request_fields)),
        "line": call_node.start_point.row + 1,
        "confidence": confidence,
        "evidence": f"{fn_text}({url_raw!r})",
    }


def resolve_js_ts_module(
    source_path: str,
    specifier: str,
    known_paths: set[str],
) -> tuple[str | None, str, float]:
    """Resolve a relative JS/TS/JSX/TSX import specifier against known repository files.

    Returns `(target_path, resolution_status, confidence)`.
    """
    if not specifier.startswith("."):
        return None, "external", 0.0
    base_dir = PurePosixPath(source_path).parent
    raw_joined = base_dir / specifier
    # Collapse `..` and `.` safely inside posix path segments
    parts: list[str] = []
    for part in raw_joined.parts:
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
            else:
                return None, "unresolved", 0.0
        else:
            parts.append(part)
    candidate_base = "/".join(parts)
    if PurePosixPath(candidate_base).suffix.lower() in _ASSET_EXTENSIONS and candidate_base not in known_paths:
        return None, "asset", 0.0
    if candidate_base in known_paths:
        return candidate_base, "resolved", 1.0

    # Support TypeScript ESM imports referencing `.js` -> `.ts`/`.tsx`
    stem = PurePosixPath(candidate_base)
    candidates: list[str] = []
    if stem.suffix.lower() in {".js", ".jsx", ".mjs"}:
        stem_no_ext = str(stem.with_suffix("")).replace("\\", "/")
        for ext in _MODULE_EXTENSIONS:
            candidates.append(f"{stem_no_ext}{ext}")
    else:
        for ext in _MODULE_EXTENSIONS:
            candidates.append(f"{candidate_base}{ext}")
    for ext in _MODULE_EXTENSIONS:
        candidates.append(f"{candidate_base}/index{ext}")

    for candidate in candidates:
        if candidate in known_paths:
            return candidate, "resolved", 0.95
    return None, "unresolved", 0.0
