"""Dependency resolution, public contract comparison, and impact traversal."""

from __future__ import annotations

from collections import defaultdict, deque
from typing import Any

MAX_GRAPH_NODES = 20_000
MAX_GRAPH_EDGES = 50_000


def build_dependency_graph(files: dict[str, dict[str, Any]]) -> dict[str, Any]:
    module_paths: dict[str, str] = {}
    symbols_by_name: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
    indexed_symbols = 0
    for path, analysis in files.items():
        module_paths[analysis["module"]] = path
        for symbol in analysis["symbols"]:
            if indexed_symbols >= MAX_GRAPH_NODES:
                break
            symbols_by_name[symbol["name"]].append((path, symbol))
            symbols_by_name[symbol["qualified_name"]].append((path, symbol))
            indexed_symbols += 1

    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []
    truncated = False

    def add_edge(edge: dict[str, Any]) -> None:
        nonlocal truncated
        if len(edges) >= MAX_GRAPH_EDGES:
            truncated = True
            return
        edges.append(edge)

    for path, analysis in sorted(files.items()):
        if len(nodes) >= MAX_GRAPH_NODES:
            truncated = True
            break
        file_node = f"file:{path}"
        nodes[file_node] = {"id": file_node, "kind": "file", "path": path, "module": analysis["module"]}
        for symbol in analysis["symbols"]:
            if len(nodes) >= MAX_GRAPH_NODES:
                truncated = True
                break
            symbol_node = f"symbol:{path}::{symbol['qualified_name']}"
            nodes[symbol_node] = {
                "id": symbol_node,
                "kind": symbol["kind"],
                "path": path,
                "name": symbol["qualified_name"],
                "public": symbol["public"],
            }
            add_edge(
                {
                    "source": file_node,
                    "target": symbol_node,
                    "type": "defines",
                    "resolution": "resolved",
                    "confidence": 1.0,
                    "line": symbol["line"],
                }
            )

    def resolve_relative(path: str, module: str, level: int) -> str:
        if level == 0:
            return module
        current_module = files[path]["module"]
        package = current_module.split(".") if path.endswith("/__init__.py") else current_module.split(".")[:-1]
        keep = max(0, len(package) - level + 1)
        prefix = package[:keep]
        return ".".join([*prefix, module] if module else prefix)

    for path, analysis in sorted(files.items()):
        file_node = f"file:{path}"
        if file_node not in nodes:
            continue
        for reference in analysis["imports"]:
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
                        if symbol["name"] == reference["name"]
                        and symbol["public"]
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

            add_edge(
                {
                    "source": file_node,
                    "target": f"file:{target_path}" if target_path else None,
                    "type": reference["kind"],
                    "resolution": resolution,
                    "confidence": confidence,
                    "line": reference["line"],
                    "module": resolved_module,
                    "imported_symbol": reference["name"],
                    "target_symbol": target_symbol,
                }
            )

        for call in analysis["calls"]:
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
                    "line": call["line"],
                    "expression": call["expression"],
                }
            )

        for symbol in analysis["symbols"]:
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
                            "line": symbol["line"],
                        }
                    )

    return {
        "nodes": sorted(nodes.values(), key=lambda node: node["id"]),
        "edges": sorted(edges, key=lambda edge: (edge["source"], edge["type"], edge.get("line", 0))),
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
            old_parameters = {item["name"]: item for item in old["parameters"]}
            new_parameters = {item["name"]: item for item in new["parameters"]}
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
                        "before": old["parameters"],
                        "after": new["parameters"],
                    }
                )
            if old["returns"] != new["returns"]:
                changes.append(
                    {
                        "path": path,
                        "symbol": new["qualified_name"],
                        "kind": "return_annotation_change",
                        "breaking": True,
                        "before": old["returns"],
                        "after": new["returns"],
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
            if old["kind"] == "class" and old["bases"] != new["bases"]:
                changes.append(
                    {
                        "path": path,
                        "symbol": new["qualified_name"],
                        "kind": "inheritance_change",
                        "breaking": True,
                        "before": old["bases"],
                        "after": new["bases"],
                    }
                )
    return sorted(changes, key=lambda item: (item["path"], item["symbol"], item["kind"]))


def blast_radius(
    graph: dict[str, list[dict[str, Any]]],
    changed_paths: list[str],
    depth: int = 5,
) -> dict[str, Any]:
    if not 1 <= depth <= 20:
        raise ValueError("traversal depth must be between 1 and 20")
    reverse: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for edge in graph["edges"]:
        if edge["type"] in {"import", "from_import"} and edge["target"]:
            source_path = edge["source"].removeprefix("file:")
            target_path = edge["target"].removeprefix("file:")
            reverse[target_path].append({**edge, "source_path": source_path})

    impacted: dict[str, dict[str, Any]] = {}
    queue = deque((path, 0, [path], 1.0) for path in sorted(set(changed_paths)))
    visited_depth: dict[str, int] = {path: 0 for path in set(changed_paths)}
    while queue:
        target_path, current_depth, chain, confidence = queue.popleft()
        if current_depth >= depth:
            continue
        for edge in reverse.get(target_path, []):
            source_path = edge["source_path"]
            next_depth = current_depth + 1
            next_confidence = min(confidence, edge["confidence"])
            previous = impacted.get(source_path)
            if previous is None or next_depth < previous["distance"]:
                impacted[source_path] = {
                    "path": source_path,
                    "distance": next_depth,
                    "kind": "direct" if next_depth == 1 else "indirect",
                    "reason": (
                        f"{source_path} imports {target_path}"
                        if edge["type"] == "import"
                        else f"{source_path} imports {edge.get('imported_symbol') or target_path} from {target_path}"
                    ),
                    "via": [*chain, source_path],
                    "confidence": next_confidence,
                }
            if next_depth < visited_depth.get(source_path, depth + 1):
                visited_depth[source_path] = next_depth
                queue.append((source_path, next_depth, [*chain, source_path], next_confidence))
    for path in changed_paths:
        impacted.pop(path, None)
    return {
        "changed_files": sorted(set(changed_paths)),
        "affected_files": sorted(impacted.values(), key=lambda item: (item["distance"], item["path"])),
        "depth": depth,
        "confidence_note": "Static imports are evidence of possible impact, not proof of runtime execution.",
    }
