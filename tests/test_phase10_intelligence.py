"""Phase 10 cross-language analysis, security bounds, and coordination intelligence tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from demo.phase10_benchmark import run_phase10_benchmark
from demo.phase10_experiments import run_phase10_contract_experiment
from server.analysis.graph import blast_radius, build_dependency_graph
from server.analysis.js_ts_ast import analyze_js_ts_source
from server.analysis.openapi import parse_openapi_source
from server.analysis.scanner import scan_project_sources
from server.analysis.service import AnalysisService
from server.intelligence.service import IntelligenceService
from server.models.schemas import AgentCreate, ClaimCreate, ClaimMode, ContractCreate, ProjectCreate
from server.services.core import CoreService, ForbiddenError, NotFoundError
from server.storage.sqlite_repo import SQLiteRepository


def test_task_manager_breaking_priority_contract_experiment_end_to_end() -> None:
    report = run_phase10_contract_experiment()
    assert report["baseline_files"] >= 15
    assert report["languages"].get("python", 0) >= 6
    assert report["languages"].get("javascript", 0) >= 1
    assert report["languages"].get("typescript", 0) >= 1
    assert report["languages"].get("tsx", 0) >= 1
    assert report["languages"].get("openapi", 0) >= 1

    assert report["pre_claim_routes_safe"] is False
    assert report["pre_claim_app_safe"] is True
    assert "frontend/src/api/client.js" in report["api_consumers_for_get_tasks"]
    assert report["compatibility_summary"]["breaking_count"] >= 1
    assert report["compatibility_summary"]["affected_consumer_count"] >= 1

    assert "frontend/src/api/client.js" in report["blast_affected_paths"]
    assert "frontend/src/App.jsx" in report["blast_affected_paths"]
    assert "frontend/src/components/TaskList.jsx" in report["blast_affected_paths"]
    assert "frontend/src/components/TaskPriorityBadge.tsx" in report["ts_blast_affected_paths"]
    assert "frontend/src/components/TaskList.jsx" in report["ts_blast_affected_paths"]
    assert "frontend/src/App.jsx" in report["ts_blast_affected_paths"]
    assert "frontend/src/api/client.js" in report["blast_cross_language"]
    assert "frontend/tests/client.test.mjs" in report["blast_affected_tests"]
    assert len(report["blast_affected_agents"]) >= 1

    assert any(
        notice["kind"] == "interface_change_detected"
        for notice in report["frontend_inbox_notices"]
    )
    assert "shared_api_contract_conflict" in report["coordination_risk_types"]


def test_js_ts_parser_extracts_imports_reexports_jsx_and_unresolved_without_execution(tmp_path: Path) -> None:
    marker = tmp_path / "executed.txt"
    js_ts = f"""
import type {{ TaskPriority }} from "../types/task";
import {{ createApiClient }} from "../api/client.js";
export {{ formatPriorityLabel }} from "../types/task";
import "./styles.css";

async function loadDynamic(name: string) {{
  const dyn = await import(name);
  await fetch(name);
  return dyn;
}}

export function TaskView() {{
  void loadDynamic("x");
  void createApiClient();
  return <TaskPriorityBadge priority="high" />;
}}
// side-effect probe that must NEVER execute:
throw new Error("boom {marker}");
"""
    parsed = analyze_js_ts_source("frontend/src/components/TaskView.tsx", js_ts, language="tsx")
    assert parsed["language"] == "tsx"
    assert not marker.exists()
    import_kinds = {imp["kind"]: imp for imp in parsed["imports"]}
    assert "type_import" in import_kinds
    assert "re_export" in import_kinds
    assert any(comp["name"] == "TaskPriorityBadge" for comp in parsed["components_used"])
    assert any(u["kind"] == "dynamic_import" for u in parsed["unresolved"])
    assert any(u["kind"] == "dynamic_api_url" for u in parsed["unresolved"])


def test_malformed_js_ts_and_openapi_and_oversized_scanner_fail_safely(tmp_path: Path) -> None:
    checkout = tmp_path / "repo"
    checkout.mkdir()
    (checkout / "broken.ts").write_text("export function broken( { => return ;;;", encoding="utf-8")
    (checkout / "openapi.json").write_text("{not valid json", encoding="utf-8")
    (checkout / "huge.js").write_text("const x = 1;\n" * 120_000, encoding="utf-8")  # > 1 MB

    scanned = scan_project_sources(checkout)
    assert scanned["huge.js"].error is not None

    parsed_ts = analyze_js_ts_source(
        "broken.ts",
        (checkout / "broken.ts").read_text(encoding="utf-8"),
        language="typescript",
    )
    assert parsed_ts["syntax_error"] is not None

    parsed_openapi = parse_openapi_source("openapi.json", "{not valid json")
    assert parsed_openapi["syntax_error"] is not None
    assert parsed_openapi["endpoints"] == []


def test_cross_language_graph_explicitly_marks_unresolved_specifiers(tmp_path: Path) -> None:
    analyses = {
        "frontend/src/index.ts": analyze_js_ts_source(
            "frontend/src/index.ts",
            "import { missing } from './does_not_exist';\nimport 'react';\n",
            language="typescript",
        )
    }
    graph = build_dependency_graph(analyses)
    assert any(edge["resolution"] == "unresolved" for edge in graph["edges"])
    assert any(item["target"] == "./does_not_exist" for item in graph["unresolved"])
    # Package imports like 'react' are external rather than falsely unresolved relative files
    assert any(edge["resolution"] == "external" for edge in graph["edges"])
    br = blast_radius(graph, ["frontend/src/index.ts"], depth=3)
    assert br["changed_files"] == ["frontend/src/index.ts"]


def test_pre_claim_context_separates_hard_conflicts_from_advisory_risks(tmp_path: Path) -> None:
    repo = SQLiteRepository(str(tmp_path / "preclaim.db"))
    core = CoreService(repo)
    analysis = AnalysisService(repo)
    intelligence = IntelligenceService(repo)

    admin, _, project = core.initialize("sep-risks", "Admin")
    agent_a = core.register_agent(AgentCreate(project_id=project.id, tool="codex", label="a"), admin["id"])

    checkout = tmp_path / "checkout"
    (checkout / "shared").mkdir(parents=True)
    (checkout / "shared" / "types.ts").write_text("export interface Item { id: string; }\n", encoding="utf-8")
    (checkout / "consumer.ts").write_text("import { Item } from './shared/types';\nexport const x = 1;\n", encoding="utf-8")

    core.claim(
        ClaimCreate(
            project_id=project.id,
            agent_id=agent_a.id,
            paths=["shared/types.ts"],
            mode=ClaimMode.EXCLUSIVE,
            intent="Refactor shared types",
        ),
        admin["id"],
    )
    analysis.analyze_project(project.id, admin["id"], checkout)

    # Hard conflict on shared/types.ts directly
    hard = intelligence.pre_claim_context(project.id, admin["id"], ["shared/types.ts"])
    assert hard["safe_to_claim"] is False
    assert hard["hard_conflicts"]

    # Consumer file is NOT claimed, so safe_to_claim is True, while advisory dependency risk warns owner exists
    advisory = intelligence.pre_claim_context(project.id, admin["id"], ["consumer.ts"])
    assert advisory["safe_to_claim"] is True
    assert not advisory["hard_conflicts"]
    assert advisory["active_dependent_claims"]
    assert advisory["advisory_dependency_risks"]


def test_phase10_benchmark_smoke_and_isolation() -> None:
    report = run_phase10_benchmark(worker_counts=(2, 4), op_iterations=3)
    assert len(report["sqlite_contention"]) == 2
    assert all(row["granted"] == 1 and row["errors"] == 0 for row in report["sqlite_contention"])
    assert report["graph_metrics"]["node_count"] >= 10
    assert report["graph_metrics"]["resolved_dependencies"] >= 5
    ops = report["operations"]
    for key in (
        "claim_acquisition",
        "claim_rejection",
        "heartbeat",
        "notice_delivery",
        "ledger_retrieval",
        "python_analysis",
        "javascript_analysis",
        "typescript_tsx_analysis",
        "cross_language_graph",
        "openapi_contract_mapping",
        "blast_radius",
        "merge_forecasting",
        "event_replay",
        "concurrent_project_isolation",
    ):
        assert ops[key]["count"] >= 1
    assert ops["concurrent_project_isolation"]["isolation_breaches"] == 0


def test_js_ts_deeply_nested_source_avoids_recursion_error() -> None:
    deeply_nested = "export const val = " + ("(" * 1500) + "42" + (")" * 1500) + ";\n"
    parsed = analyze_js_ts_source("frontend/src/nested.ts", deeply_nested, language="typescript")
    assert parsed["language"] == "typescript"
    assert any(sym["name"] == "val" for sym in parsed["symbols"])


def test_pre_claim_context_handles_route_contract_targets_and_agent_binding(tmp_path: Path) -> None:
    repo = SQLiteRepository(str(tmp_path / "route_contract.db"))
    core = CoreService(repo)
    intelligence = IntelligenceService(repo)

    admin, _, project_a = core.initialize("proj-a", "Admin")
    other, _ = core.create_human("Other", created_by=admin["id"])
    core.add_project_member(project_a.id, other["id"], admin["id"])
    project_b = core.create_project(ProjectCreate(name="proj-b"), admin["id"])

    agent_a = core.register_agent(AgentCreate(project_id=project_a.id, tool="codex", label="a"), admin["id"])
    agent_other = core.register_agent(AgentCreate(project_id=project_a.id, tool="codex", label="other"), other["id"])
    agent_b = core.register_agent(AgentCreate(project_id=project_b.id, tool="codex", label="b"), admin["id"])

    core.declare_interface_change(
        ContractCreate(
            project_id=project_a.id,
            agent_id=agent_a.id,
            target="/api/tasks",
            kind="route",
            before="string",
            after="object",
            expected_impact="Route contract change",
        ),
        admin["id"],
    )

    ctx = intelligence.pre_claim_context(project_a.id, admin["id"], ["frontend/src/App.jsx"], agent_id=agent_a.id)
    assert ctx["safe_to_claim"] is True

    # Cross-human and cross-project agent_id binding checks
    with pytest.raises(ForbiddenError):
        intelligence.pre_claim_context(project_a.id, admin["id"], ["frontend/src/App.jsx"], agent_id=agent_other.id)
    with pytest.raises(NotFoundError):
        intelligence.pre_claim_context(project_a.id, admin["id"], ["frontend/src/App.jsx"], agent_id=agent_b.id)
