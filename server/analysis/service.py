"""Project-scoped persistence and reporting for static analysis."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from server.analysis.graph import blast_radius, build_dependency_graph, compare_contracts
from server.analysis.js_ts_ast import analyze_js_ts_source
from server.analysis.openapi import compare_endpoint_contracts, parse_openapi_source
from server.analysis.python_ast import analyze_source
from server.analysis.scanner import (
    ScannedSource,
    is_excluded_path,
    scan_project_sources,
)
from server.services.core import (
    CoreService,
    ForbiddenError,
    NotFoundError,
    new_id,
    timestamp,
    utc_now,
)
from server.services.paths import normalize_path, paths_overlap
from server.storage.interfaces import Repository, Transaction


class AnalysisService:
    def __init__(self, repository: Repository, clock=utc_now) -> None:
        self.repository = repository
        self.clock = clock

    def analyze_project(
        self,
        project_id: str,
        human_id: str,
        repository_root: str | Path,
        exclusions: list[str] | None = None,
    ) -> dict[str, Any]:
        with self.repository.read() as connection:
            self._require_project_member(connection, project_id, human_id)
        sources = scan_project_sources(repository_root, exclusions)
        now_text = timestamp(self.clock())
        snapshot_id = new_id("an")
        with self.repository.transaction(immediate=True) as connection:
            self._require_project_member(connection, project_id, human_id)
            previous = connection.execute(
                """SELECT id, graph_json, contracts_json FROM analysis_runs
                   WHERE project_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1""",
                (project_id,),
            ).fetchone()
            cached_rows = connection.execute(
                """SELECT path, content_hash, analysis_json FROM analysis_file_cache
                   WHERE project_id = ?""",
                (project_id,),
            ).fetchall()
            cached = {row["path"]: dict(row) for row in cached_rows}
            current: dict[str, dict[str, Any]] = {}
            hashes: dict[str, str] = {}
            parsed_count = 0
            reused_count = 0
            for path, scanned in sorted(sources.items()):
                old = cached.get(path)
                if old and old["content_hash"] == scanned.content_hash:
                    current[path] = json.loads(old["analysis_json"])
                    reused_count += 1
                else:
                    current[path] = self._analyze_scanned(scanned)
                    parsed_count += 1
                hashes[path] = scanned.content_hash

            excluded_cached = {
                path for path in cached if is_excluded_path(path, exclusions)
            }
            deleted_files = sorted(set(cached) - set(current) - excluded_cached)
            graph = build_dependency_graph(current)
            previous_graph = json.loads(previous["graph_json"]) if previous and previous["graph_json"] else {}
            previous_contracts = json.loads(previous["contracts_json"]) if previous else {}
            contracts = {
                path: [
                    symbol for symbol in analysis["symbols"]
                    if symbol["public"]
                ]
                for path, analysis in current.items()
                if not analysis.get("syntax_error") and not analysis.get("analysis_error")
            }
            for path, analysis in current.items():
                if (
                    (analysis.get("syntax_error") or analysis.get("analysis_error"))
                    and path in previous_contracts
                ):
                    contracts[path] = previous_contracts[path]
            for path in excluded_cached:
                if path in previous_contracts:
                    contracts[path] = previous_contracts[path]
            changes = compare_contracts(
                previous_contracts,
                contracts,
                has_previous=previous is not None,
            )
            endpoint_changes = compare_endpoint_contracts(
                previous_graph.get("endpoints", []),
                graph.get("endpoints", []),
                has_previous=previous is not None,
            )
            for ep_change in endpoint_changes:
                src = ep_change.get("source_file") or ""
                if not src:
                    continue
                changes.append(
                    {
                        "path": src,
                        "symbol": ep_change["endpoint_id"],
                        "endpoint_id": ep_change["endpoint_id"],
                        "kind": ep_change["kind"],
                        "breaking": ep_change["breaking"],
                        "confidence": ep_change.get("confidence", 0.9),
                        "field": ep_change.get("field"),
                        "before": ep_change.get("before"),
                        "after": ep_change.get("after"),
                    }
                )
            changes.sort(key=lambda item: (item["path"], item["symbol"], item["kind"]))
            change_paths = sorted({change["path"] for change in changes})
            impacts_by_path = {
                path: (
                    blast_radius(graph, [path])["affected_files"]
                    if change_paths
                    else []
                )
                for path in change_paths
            }
            impacted_paths = sorted(
                set(change_paths)
                | {
                    item["path"]
                    for impact in impacts_by_path.values()
                    for item in impact
                }
            )
            affected_agents = self._active_claim_owners(connection, project_id, impacted_paths)
            for change in changes:
                change["severity"] = "high" if change["breaking"] else "low"
                change["affected_files"] = impacts_by_path[change["path"]]
                relevant_paths = {
                    change["path"],
                    *(item["path"] for item in change["affected_files"]),
                }
                change["affected_agents"] = sorted(
                    {
                        claim["agent_id"]
                        for claim in affected_agents
                        if relevant_paths.intersection(claim["affected_paths"])
                    }
                )

            connection.execute(
                """INSERT INTO analysis_runs
                   (id, project_id, created_at, file_count, parsed_count, reused_count,
                    graph_json, contracts_json, changes_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    snapshot_id,
                    project_id,
                    now_text,
                    len(current),
                    parsed_count,
                    reused_count,
                    json.dumps(graph, sort_keys=True),
                    json.dumps(contracts, sort_keys=True),
                    json.dumps(changes, sort_keys=True),
                ),
            )
            for path in deleted_files:
                connection.execute(
                    "DELETE FROM analysis_file_cache WHERE project_id = ? AND path = ?",
                    (project_id, path),
                )
            for path, analysis in current.items():
                connection.execute(
                    """INSERT INTO analysis_file_cache
                       (project_id, path, content_hash, analysis_json, updated_at)
                       VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT(project_id, path) DO UPDATE SET
                           content_hash = excluded.content_hash,
                           analysis_json = excluded.analysis_json,
                           updated_at = excluded.updated_at""",
                    (
                        project_id,
                        path,
                        hashes[path],
                        json.dumps(analysis, sort_keys=True),
                        now_text,
                    ),
                )

            if change_paths:
                self._notify_impacted_agents(
                    connection,
                    project_id,
                    snapshot_id,
                    changes,
                    affected_agents,
                    now_text,
                )
            CoreService._append_event(
                connection,
                project_id,
                "analysis.completed",
                None,
                None,
                {
                    "snapshot_id": snapshot_id,
                    "file_count": len(current),
                    "parsed_count": parsed_count,
                    "reused_count": reused_count,
                    "deleted_files": deleted_files,
                    "breaking_change_count": sum(change["breaking"] for change in changes),
                },
                now_text,
            )
            connection.execute(
                """DELETE FROM analysis_runs WHERE project_id = ? AND id NOT IN (
                       SELECT id FROM analysis_runs WHERE project_id = ?
                       ORDER BY created_at DESC, rowid DESC LIMIT 50
                   )""",
                (project_id, project_id),
            )

        warnings = []
        for path, analysis in current.items():
            if analysis.get("syntax_error"):
                warnings.append(
                    {
                        "path": path,
                        "kind": "syntax_error",
                        "detail": analysis["syntax_error"]["message"],
                        "line": analysis["syntax_error"]["line"],
                    }
                )
            elif analysis.get("analysis_error"):
                warnings.append(
                    {
                        "path": path,
                        "kind": "analysis_error",
                        "detail": analysis["analysis_error"],
                    }
                )
        return {
            "snapshot_id": snapshot_id,
            "project_id": project_id,
            "created_at": now_text,
            "file_count": len(current),
            "parsed_count": parsed_count,
            "reused_count": reused_count,
            "deleted_files": deleted_files,
            "warnings": warnings,
            "graph": graph,
            "contract_changes": changes,
        }

    @staticmethod
    def _analyze_scanned(scanned: ScannedSource) -> dict[str, Any]:
        if scanned.error:
            return {
                "path": scanned.path,
                "language": scanned.language,
                "module": Path(scanned.path).with_suffix("").as_posix().replace("/", "."),
                "syntax_error": None,
                "analysis_error": scanned.error,
                "symbols": [],
                "imports": [],
                "calls": [],
            }
        if scanned.language in {"javascript", "jsx", "typescript", "tsx"}:
            return analyze_js_ts_source(scanned.path, scanned.source or "", language=scanned.language)
        if scanned.language == "openapi":
            return parse_openapi_source(scanned.path, scanned.source or "")
        return analyze_source(scanned.path, scanned.source or "")

    def get_graph(
        self,
        project_id: str,
        human_id: str,
        *,
        language: str | None = None,
        node_type: str | None = None,
        dependency_type: str | None = None,
        limit: int | None = None,
        offset: int = 0,
        summary_only: bool = False,
    ) -> dict[str, Any]:
        with self.repository.read() as connection:
            self._require_project_member(connection, project_id, human_id)
            row = self._latest_run(connection, project_id)
        if row is None:
            return {
                "snapshot_id": None,
                "nodes": [],
                "edges": [],
                "endpoints": [],
                "unresolved": [],
                "truncated": False,
                "total_nodes": 0,
                "total_edges": 0,
                "languages": {},
                "dependency_types": {},
            }
        graph = json.loads(row["graph_json"])
        all_nodes = list(graph.get("nodes", []))
        all_edges = list(graph.get("edges", []))

        lang_counts: dict[str, int] = {}
        for node in all_nodes:
            lang = str(node.get("language") or "unknown")
            lang_counts[lang] = lang_counts.get(lang, 0) + 1

        dep_counts: dict[str, int] = {}
        for edge in all_edges:
            etype = str(edge.get("type") or "unknown")
            dep_counts[etype] = dep_counts.get(etype, 0) + 1

        filtered_nodes = all_nodes
        if language:
            want_lang = language.strip().lower()
            filtered_nodes = [
                n for n in filtered_nodes if str(n.get("language") or "").lower() == want_lang
            ]
        if node_type:
            want_kind = node_type.strip().lower()
            filtered_nodes = [
                n for n in filtered_nodes if str(n.get("kind") or "").lower() == want_kind
            ]

        allowed_ids = {n["id"] for n in filtered_nodes}
        filtered_edges = all_edges
        if dependency_type:
            want_dep = dependency_type.strip().lower()
            filtered_edges = [
                e for e in filtered_edges if str(e.get("type") or "").lower() == want_dep
            ]
        if language or node_type:
            filtered_edges = [
                e
                for e in filtered_edges
                if e.get("source") in allowed_ids or (e.get("target") in allowed_ids)
            ]

        total_nodes = len(filtered_nodes)
        total_edges = len(filtered_edges)
        safe_offset = max(0, int(offset))
        bounded_truncated = bool(graph.get("truncated", False))
        endpoints = list(graph.get("endpoints", []))
        unresolved = list(graph.get("unresolved", []))

        if summary_only:
            out_nodes: list[dict[str, Any]] = []
            out_edges: list[dict[str, Any]] = []
            endpoints = endpoints[:100]
            unresolved = unresolved[:100]
            bounded_truncated = bounded_truncated or total_nodes > 0 or total_edges > 0
        else:
            if limit is not None:
                safe_limit = max(1, min(int(limit), 2000))
                out_nodes = filtered_nodes[safe_offset : safe_offset + safe_limit]
                out_edges = filtered_edges[safe_offset : safe_offset + safe_limit]
                if safe_offset + safe_limit < total_nodes or safe_offset + safe_limit < total_edges:
                    bounded_truncated = True
            else:
                out_nodes = filtered_nodes[safe_offset:] if safe_offset else filtered_nodes
                out_edges = filtered_edges[safe_offset:] if safe_offset else filtered_edges

        return {
            "snapshot_id": row["id"],
            "nodes": out_nodes,
            "edges": out_edges,
            "endpoints": endpoints,
            "unresolved": unresolved,
            "truncated": bounded_truncated,
            "total_nodes": total_nodes,
            "total_edges": total_edges,
            "languages": lang_counts,
            "dependency_types": dep_counts,
        }

    def get_api_consumers(
        self,
        project_id: str,
        human_id: str,
        *,
        method: str | None = None,
        path: str | None = None,
        language: str | None = None,
    ) -> dict[str, Any]:
        with self.repository.read() as connection:
            self._require_project_member(connection, project_id, human_id)
            row = self._latest_run(connection, project_id)
        if row is None:
            return {"snapshot_id": None, "endpoints": [], "total_endpoints": 0, "truncated": False}

        graph = json.loads(row["graph_json"])
        node_by_id = {node["id"]: node for node in graph.get("nodes", [])}
        want_method = method.strip().upper() if method else None
        want_path = path.strip() if path else None
        want_lang = language.strip().lower() if language else None

        endpoint_nodes = [
            node
            for node in graph.get("nodes", [])
            if node.get("kind") == "endpoint"
        ]
        entries: list[dict[str, Any]] = []
        all_paths: set[str] = set()

        for ep in endpoint_nodes:
            ep_method = str(ep.get("method") or "ANY").upper()
            ep_path = str(ep.get("path") or ep.get("endpoint_id") or "")
            if want_method and ep_method != want_method:
                continue
            if want_path and want_path not in ep_path:
                continue

            consumers: list[dict[str, Any]] = []
            providers: list[dict[str, Any]] = []
            for edge in graph.get("edges", []):
                if edge.get("target") == ep["id"] and edge.get("type") == "consumes_endpoint":
                    src_node = node_by_id.get(edge.get("source"), {})
                    src_lang = src_node.get("language")
                    if want_lang and str(src_lang or "").lower() != want_lang:
                        continue
                    src_path = src_node.get("path") or str(edge.get("source", "")).removeprefix("file:")
                    all_paths.add(src_path)
                    consumers.append(
                        {
                            "path": src_path,
                            "language": src_lang,
                            "symbol": edge.get("symbol"),
                            "confidence": edge.get("confidence", 0.8),
                            "analysis_source": edge.get("analysis_source"),
                            "evidence": edge.get("evidence", {}),
                        }
                    )
                elif edge.get("source") == ep["id"] and edge.get("type") == "implements_endpoint":
                    tgt_node = node_by_id.get(edge.get("target"), {})
                    tgt_path = tgt_node.get("path") or str(edge.get("target", "")).removeprefix("file:")
                    all_paths.add(tgt_path)
                    providers.append(
                        {
                            "path": tgt_path,
                            "language": tgt_node.get("language"),
                            "symbol": edge.get("symbol"),
                        }
                    )

            if want_lang and not consumers:
                continue

            impact = blast_radius(graph, [ep["id"]], depth=4)
            affected_tests = list(impact.get("affected_tests", []))
            for test_item in affected_tests:
                if test_item.get("path"):
                    all_paths.add(test_item["path"])

            entries.append(
                {
                    "endpoint_id": ep.get("endpoint_id") or ep["id"].removeprefix("endpoint:"),
                    "node_id": ep["id"],
                    "method": ep_method,
                    "path": ep_path,
                    "providers": providers,
                    "consumers": consumers,
                    "affected_tests": affected_tests,
                }
            )

        owners = self._active_claim_owners_for_paths(project_id, all_paths) if all_paths else []
        owners_by_path: dict[str, list[dict[str, Any]]] = {}
        for owner in owners:
            for claimed_path in owner.get("affected_paths", []):
                owners_by_path.setdefault(claimed_path, []).append(owner)

        for entry in entries:
            entry_owners: list[dict[str, Any]] = []
            seen_claim_ids: set[str] = set()
            for item in entry["consumers"] + entry["providers"] + entry["affected_tests"]:
                for owner in owners_by_path.get(item.get("path", ""), []):
                    if owner["claim_id"] not in seen_claim_ids:
                        seen_claim_ids.add(owner["claim_id"])
                        entry_owners.append(owner)
            entry["active_claims"] = entry_owners

        entries.sort(key=lambda item: (item["path"], item["method"]))
        total_endpoints = len(entries)
        truncated = total_endpoints > 200
        return {
            "snapshot_id": row["id"],
            "endpoints": entries[:200],
            "total_endpoints": total_endpoints,
            "truncated": truncated,
        }

    def get_contract_compatibility(self, project_id: str, human_id: str) -> dict[str, Any]:
        with self.repository.read() as connection:
            self._require_project_member(connection, project_id, human_id)
            row = self._latest_run(connection, project_id)
        if row is None:
            return {
                "snapshot_id": None,
                "created_at": None,
                "summary": {
                    "total_changes": 0,
                    "breaking_count": 0,
                    "non_breaking_count": 0,
                    "affected_consumer_count": 0,
                    "affected_claim_count": 0,
                },
                "changes": [],
                "affected_claims": [],
            }

        graph = json.loads(row["graph_json"])
        raw_changes = json.loads(row["changes_json"])
        enriched_changes: list[dict[str, Any]] = []
        affected_paths: set[str] = set()
        consumer_paths: set[str] = set()

        for change in raw_changes[:200]:
            target_path = change.get("source_file") or change.get("source_path") or change.get("path")
            endpoint_id = change.get("endpoint_id") or change.get("endpoint")
            seeds = []
            if endpoint_id:
                seeds.append(f"endpoint:{endpoint_id}")
            if target_path and not str(target_path).startswith("/") and not str(target_path).startswith("endpoint:"):
                seeds.append(target_path)
            impact = blast_radius(graph, seeds, depth=5) if seeds else {}
            consumers = list(impact.get("api_consumers", []))
            tests = list(impact.get("affected_tests", []))
            for ep_item in consumers:
                for sub_consumer in ep_item.get("consumers", []):
                    c_path = sub_consumer.get("path") if isinstance(sub_consumer, dict) else None
                    if c_path and not str(c_path).startswith("/"):
                        consumer_paths.add(c_path)
                        affected_paths.add(c_path)
            for af_item in impact.get("affected_files", []):
                af_path = af_item.get("path")
                if af_path and not str(af_path).startswith("/"):
                    affected_paths.add(af_path)
                    if af_item.get("dependency_type") == "consumes_endpoint":
                        consumer_paths.add(af_path)
            for item in tests:
                if item.get("path") and not str(item["path"]).startswith("/"):
                    affected_paths.add(item["path"])
            if target_path and not str(target_path).startswith("/") and not str(target_path).startswith("endpoint:"):
                affected_paths.add(target_path)

            breaking = bool(
                change.get("breaking")
                or change.get("change")
                in {
                    "removed",
                    "endpoint_removed",
                    "method_changed",
                    "response_field_type_changed",
                    "response_field_removed",
                    "request_field_required_added",
                    "request_field_type_changed",
                    "auth_changed",
                    "signature_changed",
                    "base_changed",
                }
            )
            enriched_changes.append(
                {
                    **change,
                    "breaking": breaking,
                    "api_consumers": consumers,
                    "affected_tests": tests,
                    "affected_files": list(impact.get("affected_files", [])),
                }
            )

        affected_claims = (
            self._active_claim_owners_for_paths(project_id, affected_paths)
            if affected_paths
            else []
        )
        breaking_count = sum(1 for item in enriched_changes if item["breaking"])
        return {
            "snapshot_id": row["id"],
            "created_at": row["created_at"],
            "summary": {
                "total_changes": len(enriched_changes),
                "breaking_count": breaking_count,
                "non_breaking_count": len(enriched_changes) - breaking_count,
                "affected_consumer_count": len(consumer_paths),
                "affected_claim_count": len(affected_claims),
            },
            "changes": enriched_changes,
            "affected_claims": affected_claims,
        }

    def get_file_dependencies(
        self,
        project_id: str,
        human_id: str,
        path: str,
    ) -> dict[str, Any]:
        normalized = normalize_path(path)
        graph = self.get_graph(project_id, human_id)
        file_node = f"file:{normalized}"
        if not any(node["id"] == file_node for node in graph["nodes"]):
            raise NotFoundError(f"file {normalized!r} is not present in the latest analysis")
        dependencies = [
            self._edge_with_path(edge)
            for edge in graph["edges"]
            if edge["source"] == file_node
            and edge["type"] in {
                "import",
                "from_import",
                "type_import",
                "re_export",
                "require",
                "component_usage",
                "consumes_endpoint",
            }
        ]
        dependents = [
            self._edge_with_path(edge)
            for edge in graph["edges"]
            if edge["target"] == file_node
            and edge["type"] in {
                "import",
                "from_import",
                "type_import",
                "re_export",
                "require",
                "component_usage",
                "implements_endpoint",
                "uses_schema",
            }
        ]
        return {
            "snapshot_id": graph["snapshot_id"],
            "path": normalized,
            "dependencies": dependencies,
            "dependents": dependents,
            "truncated": graph.get("truncated", False),
        }

    @staticmethod
    def _edge_with_path(edge: dict[str, Any]) -> dict[str, Any]:
        return {
            **edge,
            "source_path": edge["source"].removeprefix("file:"),
            "target_path": (
                edge["target"].removeprefix("file:") if edge["target"] else None
            ),
        }

    def get_contract_changes(self, project_id: str, human_id: str) -> dict[str, Any]:
        with self.repository.read() as connection:
            self._require_project_member(connection, project_id, human_id)
            rows = connection.execute(
                """SELECT id, created_at, changes_json FROM analysis_runs
                   WHERE project_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 20""",
                (project_id,),
            ).fetchall()
        runs = [
            {
                "snapshot_id": row["id"],
                "created_at": row["created_at"],
                "changes": json.loads(row["changes_json"]),
            }
            for row in rows
        ]
        latest = runs[0] if runs else None
        return {
            "snapshot_id": latest["snapshot_id"] if latest else None,
            "changes": latest["changes"] if latest else [],
            "history": runs,
        }

    def inspect_contract(
        self,
        project_id: str,
        human_id: str,
        target: str,
    ) -> dict[str, Any]:
        if not target.strip() or len(target) > 1000:
            raise ValueError("contract target must contain 1 to 1000 characters")
        with self.repository.read() as connection:
            self._require_project_member(connection, project_id, human_id)
            row = self._latest_run(connection, project_id)
        if row is None:
            return {"snapshot_id": None, "target": target, "contracts": [], "dependents": []}
        contracts = json.loads(row["contracts_json"])
        graph = json.loads(row["graph_json"])
        matches = [
            {"path": path, "symbol": symbol}
            for path, symbols in contracts.items()
            for symbol in symbols
            if target in {path, symbol["qualified_name"], f"{path}::{symbol['qualified_name']}"}
        ]
        matched_paths = sorted({item["path"] for item in matches})
        dependents = (
            blast_radius(graph, matched_paths)["affected_files"]
            if matched_paths
            else []
        )
        return {
            "snapshot_id": row["id"],
            "target": target,
            "contracts": matches,
            "dependents": dependents,
        }

    def calculate_blast_radius(
        self,
        project_id: str,
        human_id: str,
        changed_paths: list[str],
        depth: int,
    ) -> dict[str, Any]:
        normalized = sorted({normalize_path(path) for path in changed_paths})
        with self.repository.read() as connection:
            self._require_project_member(connection, project_id, human_id)
            row = self._latest_run(connection, project_id)
        graph = json.loads(row["graph_json"]) if row else {"nodes": [], "edges": []}
        report = blast_radius(graph, normalized, depth)
        affected = {item["path"] for item in report["affected_files"]}
        all_paths = affected | set(normalized)
        owners = self._active_claim_owners_for_paths(project_id, all_paths)
        report.update(
            snapshot_id=row["id"] if row else None,
            truncated=graph.get("truncated", False),
            affected_agents=sorted({item["agent_id"] for item in owners}),
            agent_claims=owners,
        )
        return report

    def dashboard_overview(
        self,
        project_id: str,
        human_id: str,
        core_service: CoreService,
    ) -> dict[str, Any]:
        leases = core_service.list_claims(
            project_id, statuses=["active", "pending_approval"], human_id=human_id
        ).claims
        claim_list = [claim for claim in leases if claim.status == "active"]
        pending = [claim for claim in leases if claim.status == "pending_approval"]
        now = self.clock()
        with self.repository.read() as connection:
            self._require_project_member(connection, project_id, human_id)
            project = connection.execute(
                "SELECT id, name, repo_url, default_branch, created_at FROM projects WHERE id = ?",
                (project_id,),
            ).fetchone()
            agents = connection.execute(
                """SELECT a.id, a.human_id, h.name AS human, a.tool, a.label, a.last_seen
                   FROM agents a JOIN humans h ON h.id = a.human_id
                   WHERE a.project_id = ? ORDER BY a.last_seen DESC, a.id""",
                (project_id,),
            ).fetchall()
            notice_rows = connection.execute(
                """SELECT n.* FROM notices n JOIN agents a ON a.id = n.to_agent
                   WHERE n.project_id = ? AND a.human_id = ?
                   ORDER BY n.created_at DESC, n.id DESC LIMIT 20""",
                (project_id, human_id),
            ).fetchall()
            event_rows = connection.execute(
                """SELECT seq, project_id, type, agent_id, claim_id, payload_json, ts,
                          event_version
                   FROM events WHERE project_id = ? ORDER BY seq DESC LIMIT 20""",
                (project_id,),
            ).fetchall()
            latest = self._latest_run(connection, project_id)
            unread_notice_count = connection.execute(
                "SELECT COUNT(*) FROM notices WHERE project_id = ? AND read_at IS NULL",
                (project_id,),
            ).fetchone()[0]
        agent_records = []
        for row in agents:
            record = dict(row)
            last_seen = self._parse_timestamp(record["last_seen"])
            record["activity"] = (
                "active"
                if last_seen and (now - last_seen).total_seconds() <= 300
                else "idle"
            )
            agent_records.append(record)
        from server.models.schemas import EventRead, NoticeRead

        project_record = dict(project)
        project_record["repo_url"] = self._safe_repository_url(project_record["repo_url"])
        return {
            "project": project_record,
            "pending_claims": pending,
            "active_agents": sum(item["activity"] == "active" for item in agent_records),
            "agents": agent_records,
            "claims": [claim.model_dump(mode="json") for claim in claim_list],
            "inbox": [
                NoticeRead(
                    id=row["id"],
                    project_id=row["project_id"],
                    to_agent=row["to_agent"],
                    kind=row["kind"],
                    payload=self.sanitize_dashboard_value(json.loads(row["payload_json"])),
                    created_at=row["created_at"],
                    read_at=row["read_at"],
                ).model_dump(mode="json")
                for row in notice_rows
            ],
            "events": [
                EventRead(
                    seq=row["seq"],
                    project_id=row["project_id"],
                    event_version=row["event_version"],
                    type=row["type"],
                    agent_id=row["agent_id"],
                    claim_id=row["claim_id"],
                    payload=self.sanitize_dashboard_value(json.loads(row["payload_json"])),
                    ts=row["ts"],
                ).model_dump(mode="json")
                for row in reversed(event_rows)
            ],
            "analysis": (
                {
                    "snapshot_id": latest["id"],
                    "created_at": latest["created_at"],
                    "file_count": latest["file_count"],
                    "parsed_count": latest["parsed_count"],
                    "reused_count": latest["reused_count"],
                    "breaking_change_count": sum(
                        change["breaking"]
                        for change in json.loads(latest["changes_json"])
                    ),
                }
                if latest
                else None
            ),
            "coordination_status": (
                "needs_attention"
                if (
                    pending or unread_notice_count
                    or (
                        latest
                        and any(
                            change["breaking"]
                            for change in json.loads(latest["changes_json"])
                        )
                    )
                )
                else ("active" if claim_list else "clear")
            ),
        }

    def dashboard_activity(
        self,
        project_id: str,
        human_id: str,
        limit: int,
    ) -> list[dict[str, Any]]:
        if not 1 <= limit <= 500:
            raise ValueError("activity limit must be between 1 and 500")
        with self.repository.read() as connection:
            self._require_project_member(connection, project_id, human_id)
            rows = connection.execute(
                """SELECT seq, project_id, type, agent_id, claim_id, payload_json, ts
                   FROM events WHERE project_id = ? ORDER BY seq DESC LIMIT ?""",
                (project_id, limit),
            ).fetchall()
        return [
            {
                "seq": row["seq"],
                "project_id": row["project_id"],
                "type": row["type"],
                "agent_id": row["agent_id"],
                "claim_id": row["claim_id"],
                "payload": self.sanitize_dashboard_value(json.loads(row["payload_json"])),
                "ts": row["ts"],
            }
            for row in reversed(rows)
        ]

    def _active_claim_owners(
        self,
        connection: Transaction,
        project_id: str,
        paths: list[str],
    ) -> list[dict[str, Any]]:
        if not paths:
            return []
        repo_paths = [
            path
            for path in paths
            if path and not path.startswith("/") and not path.startswith("endpoint:")
        ]
        if not repo_paths:
            return []
        rows = connection.execute(
            """SELECT DISTINCT a.id AS agent_id, h.name AS human, a.tool, a.label,
                      c.id AS claim_id, cp.path AS claim_path
               FROM claims c
               JOIN agents a ON a.id = c.agent_id
               JOIN humans h ON h.id = a.human_id
               JOIN claim_paths cp ON cp.claim_id = c.id
               WHERE c.project_id = ? AND c.status = 'active' AND c.lease_expires_at > ?""",
            (project_id, timestamp(self.clock())),
        ).fetchall()
        matches = []
        for row in rows:
            overlapping = []
            for path in repo_paths:
                try:
                    if paths_overlap(path, row["claim_path"]):
                        overlapping.append(path)
                except ValueError:
                    continue
            if overlapping:
                matches.append(
                    {
                        "agent_id": row["agent_id"],
                        "human": row["human"],
                        "tool": row["tool"],
                        "label": row["label"],
                        "claim_id": row["claim_id"],
                        "claim_path": row["claim_path"],
                        "affected_paths": overlapping,
                    }
                )
        return matches

    def _active_claim_owners_for_paths(
        self,
        project_id: str,
        paths: set[str],
    ) -> list[dict[str, Any]]:
        with self.repository.read() as connection:
            return self._active_claim_owners(connection, project_id, sorted(paths))

    def _notify_impacted_agents(
        self,
        connection: Transaction,
        project_id: str,
        snapshot_id: str,
        changes: list[dict[str, Any]],
        claims: list[dict[str, Any]],
        now_text: str,
    ) -> None:
        by_agent: dict[str, list[dict[str, Any]]] = {}
        for change in changes:
            relevant = {change["path"], *(item["path"] for item in change["affected_files"])}
            for claim in claims:
                if relevant.intersection(claim["affected_paths"]):
                    by_agent.setdefault(claim["agent_id"], []).append(change)
        for agent_id, agent_changes in by_agent.items():
            inserted = connection.execute(
                """INSERT OR IGNORE INTO analysis_notice_deliveries (snapshot_id, agent_id)
                   VALUES (?, ?)""",
                (snapshot_id, agent_id),
            )
            if inserted.rowcount != 1:
                continue
            changed_files = sorted({change["path"] for change in agent_changes})
            affected_files = sorted(
                {
                    item["path"]
                    for change in agent_changes
                    for item in change["affected_files"]
                }
            )
            payload = {
                "snapshot_id": snapshot_id,
                "changed_files": changed_files,
                "affected_files": affected_files,
                "reason": "A public-interface change may affect files in this agent's active claims.",
                "severity": (
                    "high" if any(change["breaking"] for change in agent_changes) else "low"
                ),
                "changes": [
                    {"path": change["path"], "symbol": change["symbol"], "kind": change["kind"]}
                    for change in agent_changes
                ],
            }
            CoreService._create_notice(
                connection,
                project_id,
                agent_id,
                "interface_change_detected",
                payload,
                now_text,
            )

    @staticmethod
    def _latest_run(connection: Transaction, project_id: str):
        return connection.execute(
            """SELECT * FROM analysis_runs WHERE project_id = ?
               ORDER BY created_at DESC, rowid DESC LIMIT 1""",
            (project_id,),
        ).fetchone()

    @staticmethod
    def _require_project_member(connection: Transaction, project_id: str, human_id: str) -> None:
        if connection.execute("SELECT 1 FROM projects WHERE id = ?", (project_id,)).fetchone() is None:
            raise NotFoundError(f"project {project_id!r} does not exist")
        if connection.execute(
            "SELECT 1 FROM project_members WHERE project_id = ? AND human_id = ?",
            (project_id, human_id),
        ).fetchone() is None:
            raise ForbiddenError("human is not a member of this project")

    @staticmethod
    def _parse_timestamp(value: str | None) -> datetime | None:
        if value is None:
            return None
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)

    @staticmethod
    def _safe_repository_url(value: str | None) -> str | None:
        if not value:
            return None
        try:
            parsed = urlsplit(value)
            hostname = parsed.hostname
            port = parsed.port
        except ValueError:
            return None
        if not parsed.scheme or not hostname:
            return None
        host = f"[{hostname}]" if ":" in hostname else hostname
        netloc = f"{host}:{port}" if port is not None else host
        return urlunsplit((parsed.scheme, netloc, parsed.path, "", ""))

    @classmethod
    def sanitize_dashboard_value(cls, value: Any, key: str = "") -> Any:
        normalized_key = key.lower().replace("-", "_")
        compact_key = normalized_key.replace("_", "")
        if any(
            secret in compact_key
            for secret in ("token", "secret", "password", "authorization", "apikey")
        ):
            return "[redacted]"
        if isinstance(value, dict):
            return {
                item_key: cls.sanitize_dashboard_value(item_value, str(item_key))
                for item_key, item_value in value.items()
            }
        if isinstance(value, list):
            return [cls.sanitize_dashboard_value(item) for item in value]
        if isinstance(value, str):
            if normalized_key == "repo_url":
                return cls._safe_repository_url(value)
            value = re.sub(
                r"(?:https?|ssh)://[^\s<>\"']+",
                lambda match: cls._safe_repository_url(match.group(0)) or "[redacted URL]",
                value,
            )
            value = re.sub(
                r"\b[^\s/:@]+@[A-Za-z0-9.-]+:",
                "[redacted]@",
                value,
            )
        return value
