"""OpenAPI specification parsing, endpoint extraction, frontend consumer mapping, and compatibility diffs."""

from __future__ import annotations

import json
import re
from typing import Any

import yaml

_PATH_PARAM_RE = re.compile(r"\{[^}]+\}")
_HTTP_METHODS = ("get", "post", "put", "patch", "delete", "options", "head")


def normalize_endpoint_pattern(url: str) -> str:
    """Canonicalize route paths so `/api/tasks/{task_id}` and `/api/tasks/{param}` match."""
    clean = url.split("?", 1)[0].strip()
    if clean.startswith(("http://", "https://")):
        parts = clean.split("/", 3)
        clean = f"/{parts[3]}" if len(parts) > 3 else "/"
    if not clean.startswith("/"):
        clean = "/" + clean
    if len(clean) > 1:
        clean = clean.rstrip("/")
    return _PATH_PARAM_RE.sub("{param}", clean)


def _resolve_schema_ref(
    schema: dict[str, Any] | None,
    components: dict[str, Any],
    seen: set[str] | None = None,
) -> tuple[str | None, dict[str, dict[str, Any]]]:
    """Resolve an OpenAPI JSON Schema object into `(schema_name, field_map)` cleanly."""
    if not isinstance(schema, dict):
        return None, {}
    visited = set(seen or ())
    if "$ref" in schema and isinstance(schema["$ref"], str):
        ref = schema["$ref"]
        name = ref.rsplit("/", 1)[-1]
        if ref in visited or len(visited) >= 12:
            return name, {}
        visited.add(ref)
        target = components.get(name)
        _, fields = _resolve_schema_ref(target, components, visited)
        return name, fields

    if schema.get("type") == "array" and isinstance(schema.get("items"), dict):
        item_name, item_fields = _resolve_schema_ref(schema["items"], components, visited)
        label = f"array<{item_name or schema['items'].get('type', 'any')}>"
        return label, item_fields

    fields: dict[str, dict[str, Any]] = {}
    required_set = set(schema.get("required") or [])
    properties = schema.get("properties") or {}
    if isinstance(properties, dict):
        for prop_name, prop_schema in sorted(properties.items()):
            if not isinstance(prop_schema, dict):
                continue
            prop_type = prop_schema.get("type")
            nested_fields: dict[str, dict[str, Any]] = {}
            if "$ref" in prop_schema:
                ref_name, nested_fields = _resolve_schema_ref(prop_schema, components, visited)
                prop_type = ref_name or "object"
            elif prop_type == "array" and isinstance(prop_schema.get("items"), dict):
                item_name, nested_fields = _resolve_schema_ref(prop_schema["items"], components, visited)
                prop_type = f"array<{item_name or prop_schema['items'].get('type', 'object')}>"
            elif isinstance(prop_schema.get("anyOf"), list):
                opts = [
                    opt.get("type") or (opt.get("$ref", "").rsplit("/", 1)[-1] or "any")
                    for opt in prop_schema["anyOf"]
                    if isinstance(opt, dict)
                ]
                prop_type = " | ".join(opts) if opts else "any"
            fields[prop_name] = {
                "type": str(prop_type or "object"),
                "required": prop_name in required_set,
                **({"nested_fields": nested_fields} if nested_fields else {}),
            }
    return None, fields


def parse_openapi_source(path: str, source: str) -> dict[str, Any]:
    """Parse an OpenAPI 3.x JSON or YAML document safely without executing code."""
    result: dict[str, Any] = {
        "path": path,
        "language": "openapi",
        "module": path,
        "is_test": False,
        "syntax_error": None,
        "symbols": [],
        "imports": [],
        "calls": [],
        "openapi_version": None,
        "api_version": None,
        "endpoints": [],
    }
    try:
        if path.lower().endswith(".json"):
            doc = json.loads(source)
        else:
            doc = yaml.safe_load(source)
    except (json.JSONDecodeError, yaml.YAMLError, ValueError) as error:
        result["syntax_error"] = {"message": f"invalid OpenAPI specification: {error}", "line": 1, "column": 0}
        return result

    if not isinstance(doc, dict) or not isinstance(doc.get("paths"), dict):
        result["syntax_error"] = {"message": "OpenAPI document must contain a top-level 'paths' mapping", "line": 1, "column": 0}
        return result

    info = doc.get("info") if isinstance(doc.get("info"), dict) else {}
    components = (
        doc.get("components", {}).get("schemas", {})
        if isinstance(doc.get("components"), dict) and isinstance(doc.get("components", {}).get("schemas"), dict)
        else {}
    )
    top_security = bool(doc.get("security"))
    result["openapi_version"] = str(doc.get("openapi") or doc.get("swagger") or "")
    result["api_version"] = str(info.get("version") or "")

    endpoints: list[dict[str, Any]] = []
    for route_path, path_item in sorted(doc["paths"].items()):
        if not isinstance(path_item, dict):
            continue
        for method in _HTTP_METHODS:
            op = path_item.get(method)
            if not isinstance(op, dict):
                continue
            method_upper = method.upper()
            req_schema_name: str | None = None
            req_fields: dict[str, Any] = {}
            req_body = op.get("requestBody")
            if isinstance(req_body, dict):
                json_content = (
                    req_body.get("content", {}).get("application/json", {})
                    if isinstance(req_body.get("content"), dict)
                    else {}
                )
                req_schema_name, req_fields = _resolve_schema_ref(json_content.get("schema"), components)

            resp_schema_name: str | None = None
            resp_fields: dict[str, Any] = {}
            responses = op.get("responses") if isinstance(op.get("responses"), dict) else {}
            for code in ("200", "201", "204"):
                if code in responses and isinstance(responses[code], dict):
                    resp_content = (
                        responses[code].get("content", {}).get("application/json", {})
                        if isinstance(responses[code].get("content"), dict)
                        else {}
                    )
                    resp_schema_name, resp_fields = _resolve_schema_ref(resp_content.get("schema"), components)
                    break

            security_list = op.get("security") if "security" in op else doc.get("security")
            auth_schemes: list[str] = []
            if isinstance(security_list, list):
                for entry in security_list:
                    if isinstance(entry, dict):
                        auth_schemes.extend(str(k) for k in entry.keys())
            endpoints.append(
                {
                    "endpoint_id": f"{method_upper} {route_path}",
                    "method": method_upper,
                    "path": route_path,
                    "canonical_pattern": normalize_endpoint_pattern(route_path),
                    "version": result["api_version"] or None,
                    "auth_required": bool(auth_schemes) or top_security,
                    "auth_schemes": sorted(set(auth_schemes)),
                    "request_schema": req_schema_name,
                    "response_schema": resp_schema_name,
                    "request_fields": req_fields,
                    "response_fields": resp_fields,
                    "source_file": path,
                    "schema_files": [path],
                    "handler_symbol": op.get("operationId"),
                    "analysis_source": "openapi_spec",
                }
            )
    result["endpoints"] = endpoints
    return result


def collect_backend_contracts(files: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Combine OpenAPI spec endpoints and Python AST FastAPI endpoints into canonical endpoint contracts."""
    # Collect Python Pydantic models by class name across parsed files
    python_models: dict[str, tuple[str, dict[str, dict[str, Any]]]] = {}
    for path, analysis in sorted(files.items()):
        if analysis.get("language") != "python":
            continue
        for sym in analysis.get("symbols", []):
            if sym.get("kind") == "class" and sym.get("fields"):
                field_map = {
                    f["name"]: {"type": f["type"], "required": bool(f["required"])}
                    for f in sym["fields"]
                }
                python_models[sym["name"]] = (path, field_map)

    by_key: dict[tuple[str, str], dict[str, Any]] = {}

    # Seed from OpenAPI specs first (canonical metadata & versioning)
    for path, analysis in sorted(files.items()):
        if analysis.get("language") != "openapi":
            continue
        for ep in analysis.get("endpoints", []):
            key = (ep["method"], ep["canonical_pattern"])
            by_key[key] = dict(ep)

    # Enrich/add endpoints extracted from Python AST routes
    for path, analysis in sorted(files.items()):
        if analysis.get("language") != "python":
            continue
        for ep in analysis.get("api_endpoints", []):
            canonical = normalize_endpoint_pattern(ep["path"])
            key = (ep["method"], canonical)
            req_name = ep.get("request_schema")
            resp_name = ep.get("response_schema")
            schema_files: list[str] = []
            req_fields: dict[str, Any] = {}
            resp_fields: dict[str, Any] = {}
            if req_name and req_name in python_models:
                s_file, req_fields = python_models[req_name]
                schema_files.append(s_file)
            if resp_name and resp_name in python_models:
                s_file, resp_fields = python_models[resp_name]
                schema_files.append(s_file)
                # Expand nested Pydantic list schema (e.g., TaskListResponse.tasks: list[TaskResponse])
                for f_name, f_meta in list(resp_fields.items()):
                    f_type = str(f_meta.get("type") or "")
                    match = re.search(r"list\[([A-Za-z0-9_]+)\]", f_type)
                    nested_name = match.group(1) if match else (f_type if f_type in python_models else None)
                    if nested_name and nested_name in python_models:
                        n_file, n_fields = python_models[nested_name]
                        schema_files.append(n_file)
                        f_meta["nested_fields"] = n_fields

            if key in by_key:
                existing = by_key[key]
                sources = set(existing.get("source_files") or ([existing["source_file"]] if existing.get("source_file") else []))
                sources.add(path)
                existing["source_files"] = sorted(sources)
                existing["schema_files"] = sorted(set(existing.get("schema_files", [])) | set(schema_files))
                if not existing.get("request_fields") and req_fields:
                    existing["request_fields"] = req_fields
                if not existing.get("response_fields") and resp_fields:
                    existing["response_fields"] = resp_fields
                if not existing.get("handler_symbol"):
                    existing["handler_symbol"] = f"{path}::{ep['handler']}"
                existing["analysis_source"] = "openapi+python_ast"
            else:
                by_key[key] = {
                    "endpoint_id": f"{ep['method']} {ep['path']}",
                    "method": ep["method"],
                    "path": ep["path"],
                    "canonical_pattern": canonical,
                    "version": None,
                    "auth_required": bool(ep.get("auth_required")),
                    "auth_schemes": ["HTTPBearer"] if ep.get("auth_required") else [],
                    "request_schema": req_name,
                    "response_schema": resp_name,
                    "request_fields": req_fields,
                    "response_fields": resp_fields,
                    "source_file": path,
                    "source_files": [path],
                    "schema_files": sorted(set(schema_files)),
                    "handler_symbol": f"{path}::{ep['handler']}",
                    "analysis_source": "python_ast",
                }

    return [by_key[k] for k in sorted(by_key)]


def _flatten_fields(fields: dict[str, Any], prefix: str = "") -> dict[str, dict[str, Any]]:
    flat: dict[str, dict[str, Any]] = {}
    for name, info in sorted(fields.items()):
        if not isinstance(info, dict):
            continue
        key = f"{prefix}.{name}" if prefix else name
        flat[key] = {"type": info.get("type", "any"), "required": bool(info.get("required", False))}
        nested = info.get("nested_fields")
        if isinstance(nested, dict):
            flat.update(_flatten_fields(nested, prefix=key))
    return flat


def compare_endpoint_contracts(
    previous_endpoints: list[dict[str, Any]],
    current_endpoints: list[dict[str, Any]],
    *,
    has_previous: bool,
) -> list[dict[str, Any]]:
    """Compare previous vs current API endpoint snapshots for compatibility and breaking changes."""
    if not has_previous:
        return []
    prev_map = {(ep["method"], ep["canonical_pattern"]): ep for ep in previous_endpoints}
    curr_map = {(ep["method"], ep["canonical_pattern"]): ep for ep in current_endpoints}
    changes: list[dict[str, Any]] = []

    prev_by_pattern: dict[str, set[str]] = {}
    curr_by_pattern: dict[str, set[str]] = {}
    for method, pattern in prev_map:
        prev_by_pattern.setdefault(pattern, set()).add(method)
    for method, pattern in curr_map:
        curr_by_pattern.setdefault(pattern, set()).add(method)

    for key in sorted(set(prev_map) - set(curr_map)):
        method, pattern = key
        ep = prev_map[key]
        kind = "method_changed" if pattern in curr_by_pattern else "removed_endpoint"
        changes.append(
            {
                "endpoint_id": ep["endpoint_id"],
                "method": method,
                "path": ep["path"],
                "canonical_pattern": pattern,
                "source_file": ep.get("source_file") or (ep.get("source_files") or [""])[0],
                "kind": kind,
                "breaking": True,
                "confidence": 0.95,
                "before": ep["endpoint_id"],
                "after": sorted(f"{m} {pattern}" for m in curr_by_pattern.get(pattern, ())) or None,
            }
        )

    for key in sorted(set(curr_map) - set(prev_map)):
        method, pattern = key
        if pattern in prev_by_pattern:
            continue
        ep = curr_map[key]
        changes.append(
            {
                "endpoint_id": ep["endpoint_id"],
                "method": method,
                "path": ep["path"],
                "canonical_pattern": pattern,
                "source_file": ep.get("source_file") or (ep.get("source_files") or [""])[0],
                "kind": "added_endpoint",
                "breaking": False,
                "confidence": 0.95,
                "before": None,
                "after": ep["endpoint_id"],
            }
        )

    for key in sorted(set(prev_map) & set(curr_map)):
        old_ep, new_ep = prev_map[key], curr_map[key]
        src_file = new_ep.get("source_file") or (new_ep.get("source_files") or [""])[0]
        if not old_ep.get("auth_required") and new_ep.get("auth_required"):
            changes.append(
                {
                    "endpoint_id": new_ep["endpoint_id"],
                    "method": new_ep["method"],
                    "path": new_ep["path"],
                    "canonical_pattern": new_ep["canonical_pattern"],
                    "source_file": src_file,
                    "kind": "auth_requirement_added",
                    "breaking": True,
                    "confidence": 0.9,
                    "before": False,
                    "after": True,
                }
            )
        for surface in ("request", "response"):
            old_fields = _flatten_fields(old_ep.get(f"{surface}_fields") or {})
            new_fields = _flatten_fields(new_ep.get(f"{surface}_fields") or {})
            for fname in sorted(set(old_fields) - set(new_fields)):
                changes.append(
                    {
                        "endpoint_id": new_ep["endpoint_id"],
                        "method": new_ep["method"],
                        "path": new_ep["path"],
                        "canonical_pattern": new_ep["canonical_pattern"],
                        "source_file": src_file,
                        "kind": f"{surface}_field_removed",
                        "field": fname,
                        "breaking": True,
                        "confidence": 0.95,
                        "before": old_fields[fname],
                        "after": None,
                    }
                )
            for fname in sorted(set(new_fields) - set(old_fields)):
                req = bool(new_fields[fname]["required"])
                changes.append(
                    {
                        "endpoint_id": new_ep["endpoint_id"],
                        "method": new_ep["method"],
                        "path": new_ep["path"],
                        "canonical_pattern": new_ep["canonical_pattern"],
                        "source_file": src_file,
                        "kind": f"{surface}_field_added",
                        "field": fname,
                        "breaking": req if surface == "request" else False,
                        "confidence": 0.95,
                        "before": None,
                        "after": new_fields[fname],
                    }
                )
            for fname in sorted(set(old_fields) & set(new_fields)):
                old_f, new_f = old_fields[fname], new_fields[fname]
                if old_f["type"] != new_f["type"]:
                    changes.append(
                        {
                            "endpoint_id": new_ep["endpoint_id"],
                            "method": new_ep["method"],
                            "path": new_ep["path"],
                            "canonical_pattern": new_ep["canonical_pattern"],
                            "source_file": src_file,
                            "kind": f"{surface}_field_type_changed",
                            "field": fname,
                            "breaking": True,
                            "confidence": 0.95,
                            "before": old_f,
                            "after": new_f,
                        }
                    )
                if old_f["required"] != new_f["required"]:
                    became_breaking = (not old_f["required"] and new_f["required"]) if surface == "request" else (
                        old_f["required"] and not new_f["required"]
                    )
                    changes.append(
                        {
                            "endpoint_id": new_ep["endpoint_id"],
                            "method": new_ep["method"],
                            "path": new_ep["path"],
                            "canonical_pattern": new_ep["canonical_pattern"],
                            "source_file": src_file,
                            "kind": f"{surface}_field_required_changed",
                            "field": fname,
                            "breaking": became_breaking,
                            "confidence": 0.9,
                            "before": old_f,
                            "after": new_f,
                        }
                    )
    return changes
