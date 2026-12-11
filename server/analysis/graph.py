"""Cross-language dependency resolution, public/API contract comparison, and blast-radius traversal."""

from __future__ import annotations

from collections import defaultdict, deque
from typing import Any

from server.analysis.js_ts_ast import resolve_js_ts_module
from server.analysis.openapi import collect_backend_contracts, normalize_endpoint_pattern
from server.analysis.scanner import is_test_path

MAX_GRAPH_NODES = 20_000
MAX_GRAPH_EDGES = 50_000

_DEPENDENCY_EDGE_TYPES = {
    "import",
    "from_import",
    "type_import",
    "re_export",
    "require",
    "dynamic_import",
    "component_usage",
    "implements_endpoint",
    "uses_schema",
    "consumes_endpoint",
}


def build_dependency_graph(files: dict[str, dict[str, Any]]) -> dict[str, Any]:
    module_paths: dict[str, str] = {}
    symbols_by_name: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
    indexed_symbols = 0

    for path, analysis in files.items():
        language = analysis.get("language") or ("python" if path.endswith(".py") else "unknown")
        if language == "python":
            module_paths[analysis.get("module", "")] = path
        for symbol in analysis.get("symbols", []):
            if indexed_symbols >= MAX_GRAPH_NODES:
                break
            symbols_by_name[symbol["name"]].append((path, symbol))
            symbols_by_name[symbol["qualified_name"]].append((path, symbol))
            indexed_symbols += 1

    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []
    unresolved_dependencies: list[dict[str, Any]] = []
    seen_edges: set[tuple[Any, ...]] = set()
    truncated = False

    def add_edge(edge: dict[str, Any]) -> None:
        nonlocal truncated
        dedup_key = (
            edge.get("source"),
            edge.get("target"),
            edge.get("type"),
            edge.get("line", 0),
            edge.get("module"),
            edge.get("imported_symbol"),
            edge.get("endpoint_id"),
        )
        if dedup_key in seen_edges:
            return
        if len(edges) >= MAX_GRAPH_EDGES:
            truncated = True
            return
        seen_edges.add(dedup_key)
        edges.append(edge)

    for path, analysis in sorted(files.items()):
        if len(nodes) >= MAX_GRAPH_NODES:
            truncated = True
            break
        language = analysis.get("language") or ("python" if path.endswith(".py") else "unknown")
        is_test = bool(analysis.get("is_test", is_test_path(path)))
        node_type = (
            "openapi_spec"
            if language == "openapi"
            else ("test_file" if is_test else "module")
        )
        export_names = [
            item["name"]
            for item in analysis.get("exports", [])
            if item.get("name")
        ]
        if not export_names and language == "python":
            export_names = [
                sym["qualified_name"]
                for sym in analysis.get("symbols", [])
                if sym.get("public")
            ]

        file_node = f"file:{path}"
        nodes[file_node] = {
            "id": file_node,
            "kind": "file",
            "node_type": node_type,
            "path": path,
            "module": analysis.get("module", path),
            "language": language,
            "is_test": is_test,
            "exports": sorted(set(export_names)),
            "contracts": [],
        }
        for symbol in analysis.get("symbols", []):
            if len(nodes) >= MAX_GRAPH_NODES:
                truncated = True
                break
            symbol_node = f"symbol:{path}::{symbol['qualified_name']}"
            nodes[symbol_node] = {
                "id": symbol_node,
                "kind": symbol["kind"],
                "node_type": symbol["kind"],
                "path": path,
                "language": language,
                "name": symbol["qualified_name"],
                "public": symbol["public"],
                "is_component": bool(symbol.get("is_component", False)),
            }
            add_edge(
                {
                    "source": file_node,
                    "target": symbol_node,
                    "type": "defines",
                    "resolution": "resolved",
                    "confidence": 1.0,
                    "analysis_source": "python_ast" if language == "python" else f"tree_sitter_{language}",
                    "line": symbol["line"],
                }
            )

    def resolve_relative(path: str, module: str, level: int) -> str:
        if level == 0:
            return module
        current_module = files[path].get("module", "")
        package = current_module.split(".") if path.endswith("/__init__.py") else current_module.split(".")[:-1]
        keep = max(0, len(package) - level + 1)
        prefix = package[:keep]
        return ".".join([*prefix, module] if module else prefix)

    known_js_ts = {
        p
        for p, a in files.items()
        if (a.get("language") or "python") in {"javascript", "jsx", "typescript", "tsx"}
    }

    for path, analysis in sorted(files.items()):
        file_node = f"file:{path}"
        if file_node not in nodes:
            continue
        language = analysis.get("language") or ("python" if path.endswith(".py") else "unknown")

        if language == "python":
            for reference in analysis.get("imports", []):
                resolved_module = resolve_relative(path, reference["module"], reference["level"])
                target_path = module_paths.get(resolved_module)
                target_symbol = None
                resolution = "resolved"
                confidence = 1.0
                if reference["kind"] == "from_import" and reference["name"] not in (None, "*"):
                    submodule = f"{resolved_module}.{reference['name']}" if resolved_module else reference["name"]
                    submodule_path = module_paths.get(submodule)
                    if submodule_path:
                        target_path = submodule_path
                    elif target_path:
                        symbol_candidates = [
                            symbol
                            for symbol in files[target_path]["symbols"]
                            if symbol["name"] == reference["name"] and symbol["public"]
                        ]
                        if symbol_candidates:
                            target_symbol = f"symbol:{target_path}::{symbol_candidates[0]['qualified_name']}"
                        else:
                            resolution = "partially_resolved"
                            confidence = 0.5
                    else:
                        resolution = "unresolved"
                        confidence = 0.0
                elif target_path is None:
                    resolution = "unresolved"
                    confidence = 0.0
                if target_path and f"file:{target_path}" not in nodes:
                    target_path = None
                    target_symbol = None
                    resolution = "partially_resolved"
                    confidence = 0.25
                elif target_symbol and target_symbol not in nodes:
                    target_symbol = None
                    resolution = "partially_resolved"
                    confidence = 0.25

                if resolution == "unresolved":
                    unresolved_dependencies.append(
                        {
                            "path": path,
                            "language": "python",
                            "kind": reference["kind"],
                            "target": resolved_module or reference["module"],
                            "line": reference["line"],
                            "reason": "Module could not be resolved inside repository sources.",
                        }
                    )

                add_edge(
                    {
                        "source": file_node,
                        "target": f"file:{target_path}" if target_path else None,
                        "type": reference["kind"],
                        "resolution": resolution,
                        "confidence": confidence,
                        "analysis_source": "python_ast",
                        "line": reference["line"],
                        "module": resolved_module,
                        "imported_symbol": reference["name"],
                        "target_symbol": target_symbol,
                    }
                )

            for call in analysis.get("calls", []):
                candidates = symbols_by_name.get(call["name"] or "", [])
                unique_candidates = {
                    f"symbol:{candidate_path}::{candidate['qualified_name']}": (candidate_path, candidate)
                    for candidate_path, candidate in candidates
                }
                if len(unique_candidates) != 1:
                    continue
                target, _candidate = next(iter(unique_candidates.values()))
                target_node = f"symbol:{target}::{_candidate['qualified_name']}"
                if target_node not in nodes:
                    continue
                source_symbol = (
                    f"symbol:{path}::{call['caller']}" if call["caller"] else file_node
                )
                if source_symbol not in nodes:
                    source_symbol = file_node
                add_edge(
                    {
                        "source": source_symbol,
                        "target": target_node,
                        "type": "call",
                        "resolution": "resolved",
                        "confidence": 0.7,
                        "analysis_source": "python_ast",
                        "line": call["line"],
                        "expression": call["expression"],
                    }
                )

            for symbol in analysis.get("symbols", []):
                if symbol["kind"] != "class":
                    continue
                source_node = f"symbol:{path}::{symbol['qualified_name']}"
                if source_node not in nodes:
                    continue
                for base in symbol["bases"]:
                    short_name = (base or "").rsplit(".", 1)[-1]
                    candidates = symbols_by_name.get(short_name, [])
                    if len({(candidate_path, candidate["qualified_name"]) for candidate_path, candidate in candidates}) == 1:
                        candidate_path, candidate = candidates[0]
                        target_node = f"symbol:{candidate_path}::{candidate['qualified_name']}"
                        if target_node not in nodes:
                            continue
                        add_edge(
                            {
                                "source": source_node,
                                "target": target_node,
                                "type": "inherits",
                                "resolution": "resolved",
                                "confidence": 0.7,
                                "analysis_source": "python_ast",
                                "line": symbol["line"],
                            }
                        )

        elif language in {"javascript", "jsx", "typescript", "tsx"}:
            imported_symbols: dict[str, str] = {}
            source_tag = f"tree_sitter_{language}"
            for reference in analysis.get("imports", []):
                specifier = reference.get("module") or ""
                target_path, resolution, confidence = resolve_js_ts_module(path, specifier, known_js_ts)
                if resolution == "asset":
                    continue
                if resolution == "resolved" and target_path and f"file:{target_path}" in nodes:
                    if reference.get("kind") == "type_import":
                        confidence = min(confidence, 0.9)
                    elif reference.get("kind") == "re_export":
                        confidence = min(confidence, 0.9)
                    elif reference.get("kind") == "dynamic_import":
                        confidence = min(confidence, 0.75)
                    local_binding = reference.get("alias") or reference.get("name")
                    if local_binding and local_binding not in {"*", "default"}:
                        imported_symbols[local_binding] = target_path
                    elif reference.get("alias"):
                        imported_symbols[reference["alias"]] = target_path
                elif resolution == "unresolved":
                    target_path = None
                    unresolved_dependencies.append(
                        {
                            "path": path,
                            "language": language,
                            "kind": reference.get("kind"),
                            "target": specifier,
                            "line": reference.get("line", 0),
                            "reason": "Relative JS/TS module specifier could not be resolved.",
                        }
                    )

                add_edge(
                    {
                        "source": file_node,
                        "target": f"file:{target_path}" if target_path else None,
                        "type": reference.get("kind", "import"),
                        "resolution": resolution,
                        "confidence": confidence,
                        "analysis_source": source_tag,
                        "line": reference.get("line", 0),
                        "module": specifier,
                        "imported_symbol": reference.get("name"),
                        "target_symbol": None,
                    }
                )

            for comp in analysis.get("components_used", []):
                target_path = imported_symbols.get(comp["name"])
                if target_path and f"file:{target_path}" in nodes:
                    add_edge(
                        {
                            "source": file_node,
                            "target": f"file:{target_path}",
                            "type": "component_usage",
                            "resolution": "resolved",
                            "confidence": 0.85,
                            "analysis_source": source_tag,
                            "line": comp["line"],
                            "imported_symbol": comp["name"],
                            "props": comp.get("props", []),
                        }
                    )

            for item in analysis.get("unresolved", []):
                unresolved_dependencies.append(
                    {
                        "path": path,
                        "language": language,
                        "kind": item.get("kind", "unresolved"),
                        "target": item.get("expression"),
                        "line": item.get("line", 0),
                        "reason": item.get("reason", "Could not be statically resolved."),
                    }
                )

    # OpenAPI + FastAPI Endpoint Contract Nodes & Cross-Language Links
    endpoints = collect_backend_contracts(files)
    endpoint_lookup: dict[tuple[str, str], dict[str, Any]] = {}
    for ep in endpoints:
        if len(nodes) >= MAX_GRAPH_NODES:
            truncated = True
            break
        ep_node_id = f"endpoint:{ep['endpoint_id']}"
        nodes[ep_node_id] = {
            "id": ep_node_id,
            "kind": "endpoint",
            "node_type": "endpoint",
            "path": ep["path"],
            "endpoint_id": ep["endpoint_id"],
            "method": ep["method"],
            "canonical_pattern": ep["canonical_pattern"],
            "language": "openapi",
            "version": ep.get("version"),
            "auth_required": bool(ep.get("auth_required")),
            "auth_schemes": ep.get("auth_schemes", []),
            "request_schema": ep.get("request_schema"),
            "response_schema": ep.get("response_schema"),
            "request_fields": ep.get("request_fields", {}),
            "response_fields": ep.get("response_fields", {}),
            "source_files": ep.get("source_files") or ([ep["source_file"]] if ep.get("source_file") else []),
            "schema_files": ep.get("schema_files", []),
            "analysis_source": ep.get("analysis_source", "openapi"),
            "consumers": [],
        }
        endpoint_lookup[(ep["method"], ep["canonical_pattern"])] = nodes[ep_node_id]

        for src_file in nodes[ep_node_id]["source_files"]:
            src_node = f"file:{src_file}"
            if src_node in nodes:
                nodes[src_node]["contracts"].append(ep["endpoint_id"])
                add_edge(
                    {
                        "source": ep_node_id,
                        "target": src_node,
                        "type": "implements_endpoint",
                        "resolution": "resolved",
                        "confidence": 0.95,
                        "analysis_source": ep.get("analysis_source", "openapi"),
                        "endpoint_id": ep["endpoint_id"],
                    }
                )
        for sch_file in nodes[ep_node_id]["schema_files"]:
            sch_node = f"file:{sch_file}"
            if sch_node in nodes and sch_file not in nodes[ep_node_id]["source_files"]:
                nodes[sch_node]["contracts"].append(ep["endpoint_id"])
                add_edge(
                    {
                        "source": ep_node_id,
                        "target": sch_node,
                        "type": "uses_schema",
                        "resolution": "resolved",
                        "confidence": 0.9,
                        "analysis_source": ep.get("analysis_source", "openapi"),
                        "endpoint_id": ep["endpoint_id"],
                    }
                )

    for path, analysis in sorted(files.items()):
        file_node = f"file:{path}"
        language = analysis.get("language") or "python"
        for api_call in analysis.get("api_calls", []):
            canonical = normalize_endpoint_pattern(api_call["url"])
            ep_node = endpoint_lookup.get((api_call["method"], canonical))
            if ep_node is None:
                unresolved_dependencies.append(
                    {
                        "path": path,
                        "language": language,
                        "kind": "unmatched_api_call",
                        "target": f"{api_call['method']} {api_call['url']}",
                        "line": api_call.get("line", 0),
                        "reason": "Frontend API call did not match any statically discovered backend or OpenAPI endpoint.",
                    }
                )
                add_edge(
                    {
                        "source": file_node,
                        "target": None,
                        "type": "consumes_endpoint",
                        "resolution": "unresolved",
                        "confidence": 0.0,
                        "analysis_source": f"tree_sitter_{language}",
                        "line": api_call.get("line", 0),
                        "endpoint_id": f"{api_call['method']} {api_call['url']}",
                    }
                )
                continue

            if file_node in nodes:
                nodes[file_node]["contracts"].append(ep_node["endpoint_id"])
                ep_node["consumers"].append(
                    {
                        "path": path,
                        "language": language,
                        "caller": api_call.get("caller"),
                        "method": api_call["method"],
                        "url": api_call["url"],
                        "request_fields": api_call.get("request_fields", []),
                        "response_fields_seen": analysis.get("response_fields_seen", []),
                        "confidence": api_call.get("confidence", 0.9),
                        "line": api_call.get("line", 0),
                    }
                )
                add_edge(
                    {
                        "source": file_node,
                        "target": ep_node["id"],
                        "type": "consumes_endpoint",
                        "resolution": "resolved",
                        "confidence": api_call.get("confidence", 0.9),
                        "analysis_source": f"tree_sitter_{language}+openapi",
                        "line": api_call.get("line", 0),
                        "endpoint_id": ep_node["endpoint_id"],
                        "caller": api_call.get("caller"),
                    }
                )

    for node in nodes.values():
        if "contracts" in node:
            node["contracts"] = sorted(set(node["contracts"]))

    return {
        "nodes": sorted(nodes.values(), key=lambda node: node["id"]),
        "edges": sorted(
            edges,
            key=lambda edge: (edge["source"], edge["type"], edge.get("line", 0), str(edge.get("target"))),
        ),
        "endpoints": [
            nodes[f"endpoint:{ep['endpoint_id']}"]
            for ep in endpoints
            if f"endpoint:{ep['endpoint_id']}" in nodes
        ],
        "unresolved": unresolved_dependencies,
        "truncated": truncated,
    }


def _signature(symbol: dict[str, Any]) -> tuple[Any, ...]:
    return (
        symbol["kind"],
        tuple(
            (item["kind"], item["name"], item["annotation"], item["required"])
            for item in symbol["parameters"]
        ),
        symbol["returns"],
        tuple(symbol["bases"]),
        symbol.get("annotation"),
    )


def compare_contracts(
    previous: dict[str, list[dict[str, Any]]],
    current: dict[str, list[dict[str, Any]]],
    *,
    has_previous: bool,
) -> list[dict[str, Any]]:
    if not has_previous:
        return []
    changes: list[dict[str, Any]] = []
    for path in sorted(set(previous) | set(current)):
        before = {
            (symbol["kind"], symbol["qualified_name"]): symbol
            for symbol in previous.get(path, [])
            if symbol["public"]
        }
        after = {
            (symbol["kind"], symbol["qualified_name"]): symbol
            for symbol in current.get(path, [])
            if symbol["public"]
        }
        removed = [symbol for key, symbol in before.items() if key not in after]
        added = [symbol for key, symbol in after.items() if key not in before]
        renamed_old: set[str] = set()
        renamed_new: set[str] = set()
        for old in removed:
            matches = [new for new in added if _signature(old) == _signature(new)]
            if len(matches) == 1:
                new = matches[0]
                renamed_old.add(old["qualified_name"])
                renamed_new.add(new["qualified_name"])
                changes.append(
                    {
                        "path": path,
                        "symbol": old["qualified_name"],
                        "kind": "renamed_symbol",
                        "breaking": True,
                        "before": old["qualified_name"],
                        "after": new["qualified_name"],
                    }
                )
        for old in removed:
            if old["qualified_name"] not in renamed_old:
                changes.append(
                    {
                        "path": path,
                        "symbol": old["qualified_name"],
                        "kind": "removed_public_symbol",
                        "breaking": True,
                        "before": old,
                        "after": None,
                    }
                )
        for new in added:
            if new["qualified_name"] not in renamed_new:
                changes.append(
                    {
                        "path": path,
                        "symbol": new["qualified_name"],
                        "kind": "new_public_symbol",
                        "breaking": False,
                        "before": None,
                        "after": new,
                    }
                )

        for key in sorted(set(before) & set(after)):
            old, new = before[key], after[key]
            old_parameters = {item["name"]: item for item in old.get("parameters", [])}
            new_parameters = {item["name"]: item for item in new.get("parameters", [])}
            added_parameters = [
                new_parameters[name]
                for name in sorted(new_parameters.keys() - old_parameters.keys())
            ]
            removed_parameters = [
                old_parameters[name]
                for name in sorted(old_parameters.keys() - new_parameters.keys())
            ]
            changed_parameters = [
                {"before": old_parameters[name], "after": new_parameters[name]}
                for name in sorted(old_parameters.keys() & new_parameters.keys())
                if old_parameters[name]["annotation"] != new_parameters[name]["annotation"]
                or old_parameters[name]["required"] != new_parameters[name]["required"]
            ]
            if added_parameters or removed_parameters or changed_parameters:
                breaking = bool(
                    removed_parameters
                    or any(parameter["required"] for parameter in added_parameters)
                    or any(
                        item["before"]["annotation"] != item["after"]["annotation"]
                        or (
                            not item["before"]["required"]
                            and item["after"]["required"]
                        )
                        for item in changed_parameters
                    )
                )
                changes.append(
                    {
                        "path": path,
                        "symbol": new["qualified_name"],
                        "kind": "parameter_change",
                        "breaking": breaking,
                        "before": old.get("parameters", []),
                        "after": new.get("parameters", []),
                    }
                )
            if old.get("returns") != new.get("returns"):
                changes.append(
                    {
                        "path": path,
                        "symbol": new["qualified_name"],
                        "kind": "return_annotation_change",
                        "breaking": True,
                        "before": old.get("returns"),
                        "after": new.get("returns"),
                    }
                )
            if old["kind"] == "variable" and old.get("annotation") != new.get("annotation"):
                changes.append(
                    {
                        "path": path,
                        "symbol": new["qualified_name"],
                        "kind": "type_annotation_change",
                        "breaking": True,
                        "before": old.get("annotation"),
                        "after": new.get("annotation"),
                    }
                )
            if old["kind"] == "class" and old.get("bases") != new.get("bases"):
                changes.append(
                    {
                        "path": path,
                        "symbol": new["qualified_name"],
                        "kind": "inheritance_change",
                        "breaking": True,
                        "before": old.get("bases"),
                        "after": new.get("bases"),
                    }
                )
            if old.get("fields") != new.get("fields"):
                old_f = {item["name"]: item for item in old.get("fields", [])}
                new_f = {item["name"]: item for item in new.get("fields", [])}
                breaking_field = any(name not in new_f for name in old_f) or any(
                    old_f[name].get("type", old_f[name].get("annotation"))
                    != new_f[name].get("type", new_f[name].get("annotation"))
                    or (not old_f[name].get("required") and new_f[name].get("required"))
                    for name in (set(old_f) & set(new_f))
                )
                changes.append(
                    {
                        "path": path,
                        "symbol": new["qualified_name"],
                        "kind": "schema_fields_change",
                        "breaking": breaking_field,
                        "before": old.get("fields", []),
                        "after": new.get("fields", []),
                    }
                )
    return sorted(changes, key=lambda item: (item["path"], item["symbol"], item["kind"]))


def _edge_reason(source_label: str, target_label: str, edge: dict[str, Any]) -> str:
    etype = edge["type"]
    if etype == "import":
        return f"{source_label} imports {target_label}"
    if etype == "from_import":
        return f"{source_label} imports {edge.get('imported_symbol') or target_label} from {target_label}"
    if etype == "type_import":
        return f"{source_label} imports type {edge.get('imported_symbol') or target_label} from {target_label}"
    if etype == "re_export":
        return f"{source_label} re-exports {edge.get('imported_symbol') or '*'} from {target_label}"
    if etype == "component_usage":
        return f"{source_label} renders <{edge.get('imported_symbol') or target_label} /> from {target_label}"
    if etype == "consumes_endpoint":
        return f"{source_label} calls API contract {edge.get('endpoint_id') or target_label}"
    if etype == "implements_endpoint":
        return f"API contract {edge.get('endpoint_id') or source_label} is served by {target_label}"
    if etype == "uses_schema":
        return f"API contract {edge.get('endpoint_id') or source_label} binds schema in {target_label}"
    return f"{source_label} depends on {target_label} ({etype})"


def blast_radius(
    graph: dict[str, Any],
    changed_paths: list[str],
    depth: int = 5,
) -> dict[str, Any]:
    """Compute bounded direct, indirect, cross-language, API-consumer, and test impact."""
    if not 1 <= depth <= 20:
        raise ValueError("traversal depth must be between 1 and 20")

    node_by_id = {node["id"]: node for node in graph.get("nodes", [])}
    reverse: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for edge in graph.get("edges", []):
        if edge["type"] in _DEPENDENCY_EDGE_TYPES and edge.get("target"):
            reverse[edge["target"]].append(edge)

    seed_files: set[str] = set()
    seed_nodes: list[tuple[str, str]] = []
    for raw_seed in sorted(set(changed_paths)):
        if raw_seed.startswith("endpoint:"):
            seed_nodes.append((raw_seed, raw_seed))
        elif f"endpoint:{raw_seed}" in node_by_id:
            seed_nodes.append((f"endpoint:{raw_seed}", raw_seed))
        else:
            seed_files.add(raw_seed)
            seed_nodes.append((f"file:{raw_seed}", raw_seed))

    changed_langs = {
        node_by_id[f"file:{p}"].get("language", "python")
        for p in seed_files
        if f"file:{p}" in node_by_id
    }

    impacted: dict[str, dict[str, Any]] = {}
    api_consumers_touched: dict[str, dict[str, Any]] = {}
    queue: deque[tuple[str, int, list[str], float]] = deque(
        (node_id, 0, [label], 1.0) for node_id, label in seed_nodes
    )
    visited_depth: dict[str, int] = {node_id: 0 for node_id, _ in seed_nodes}

    while queue:
        target_id, current_depth, chain, confidence = queue.popleft()
        if current_depth >= depth:
            continue
        for edge in reverse.get(target_id, []):
            source_id = edge["source"]
            source_node = node_by_id.get(source_id, {})
            source_kind = source_node.get("kind") or ("endpoint" if source_id.startswith("endpoint:") else "file")
            is_endpoint_hop = source_id.startswith("endpoint:")
            # Do not count intermediate endpoint contract node as consuming extra file hop depth
            next_depth = current_depth if is_endpoint_hop else current_depth + 1
            if next_depth > depth:
                continue
            next_confidence = round(min(confidence, float(edge.get("confidence", 1.0))), 3)

            if is_endpoint_hop:
                ep_label = source_node.get("endpoint_id") or source_id.removeprefix("endpoint:")
                api_consumers_touched[source_id] = {
                    "endpoint_id": ep_label,
                    "method": source_node.get("method"),
                    "path": source_node.get("path"),
                    "consumers": source_node.get("consumers", []),
                }
                next_chain = [*chain, source_id]
            else:
                if edge.get("type") == "consumes_endpoint" and target_id.startswith("endpoint:"):
                    target_node_ep = node_by_id.get(target_id, {})
                    ep_label = target_node_ep.get("endpoint_id") or target_id.removeprefix("endpoint:")
                    api_consumers_touched.setdefault(
                        target_id,
                        {
                            "endpoint_id": ep_label,
                            "method": target_node_ep.get("method"),
                            "path": target_node_ep.get("path"),
                            "consumers": target_node_ep.get("consumers", []),
                        },
                    )
                source_path = source_id.removeprefix("file:")
                source_lang = source_node.get("language") or ("python" if source_path.endswith(".py") else "unknown")
                is_test = bool(source_node.get("is_test", is_test_path(source_path)))
                cross_lang = bool(
                    changed_langs and source_lang not in changed_langs
                ) or any(step.startswith("endpoint:") for step in chain)
                next_chain = [*chain, source_path]
                target_label = (
                    node_by_id.get(target_id, {}).get("endpoint_id")
                    if target_id.startswith("endpoint:")
                    else target_id.removeprefix("file:")
                )
                reason = _edge_reason(source_path, target_label or target_id, edge)
                score = round(next_confidence / max(next_depth, 1), 3)
                entry = {
                    "path": source_path,
                    "language": source_lang,
                    "distance": next_depth,
                    "kind": "direct" if next_depth == 1 else "indirect",
                    "cross_language": cross_lang,
                    "is_test": is_test,
                    "impact_score": score,
                    "reason": reason,
                    "via": next_chain,
                    "confidence": next_confidence,
                    "dependency_type": edge["type"],
                }
                previous = impacted.get(source_path)
                if previous is None or next_depth < previous["distance"] or (
                    next_depth == previous["distance"] and score > previous["impact_score"]
                ):
                    impacted[source_path] = entry

            if next_depth < visited_depth.get(source_id, depth + 1):
                visited_depth[source_id] = next_depth
                queue.append((source_id, next_depth, next_chain, next_confidence))

    for path in seed_files:
        impacted.pop(path, None)

    ordered = sorted(impacted.values(), key=lambda item: (item["distance"], -item["impact_score"], item["path"]))
    return {
        "changed_files": sorted(seed_files),
        "affected_files": ordered,
        "direct_dependencies": [item for item in ordered if item["kind"] == "direct"],
        "indirect_dependencies": [item for item in ordered if item["kind"] == "indirect"],
        "cross_language_dependencies": [item for item in ordered if item["cross_language"]],
        "api_consumers": sorted(api_consumers_touched.values(), key=lambda item: item["endpoint_id"]),
        "affected_tests": [item for item in ordered if item["is_test"]],
        "depth": depth,
        "confidence_note": "Static imports and OpenAPI route bindings are evidence of possible impact, not proof of runtime execution.",
    }
