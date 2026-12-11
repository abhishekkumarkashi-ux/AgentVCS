"""Reproducible Phase 10 cross-language intelligence and contract-change experiment."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import tempfile
from typing import Any

from server.analysis.service import AnalysisService
from server.intelligence.service import IntelligenceService
from server.models.schemas import AgentCreate, ClaimCreate, ClaimMode, ProjectCreate
from server.services.core import CoreService
from server.storage.sqlite_repo import SQLiteRepository


def _copy_task_manager_sources(src: Path, dst: Path) -> None:
    def _ignore(_dir: str, names: list[str]) -> set[str]:
        ignored = set()
        for name in names:
            if name in {"node_modules", "dist", "__pycache__", ".pytest_cache"} or name.endswith(".db"):
                ignored.add(name)
        return ignored

    shutil.copytree(src, dst, ignore=_ignore)


def run_phase10_contract_experiment(workspace_root: Path | None = None) -> dict[str, Any]:
    """Run an isolated Phase 10 cross-language contract-change scenario on Task Manager."""
    project_src = Path(__file__).resolve().parent / "phase9_task_manager"
    with tempfile.TemporaryDirectory(prefix="agentvcs_p10_exp_") as temp_dir:
        base = workspace_root or Path(temp_dir)
        checkout = base / "checkout"
        _copy_task_manager_sources(project_src, checkout)
        db_path = base / "agentvcs_p10.db"

        repo = SQLiteRepository(str(db_path))
        core = CoreService(repo)
        analysis = AnalysisService(repo)
        intelligence = IntelligenceService(repo)

        admin, _, project = core.initialize("phase10-task-manager", "Phase 10 Lead")
        human_be, _ = core.create_human("Backend Engineer", created_by=admin["id"])
        human_fe, _ = core.create_human("Frontend Engineer", created_by=admin["id"])
        core.add_project_member(project.id, human_be["id"], admin["id"])
        core.add_project_member(project.id, human_fe["id"], admin["id"])

        agent_be = core.register_agent(
            AgentCreate(project_id=project.id, tool="codex", label="backend-api"),
            human_be["id"],
        )
        agent_fe = core.register_agent(
            AgentCreate(project_id=project.id, tool="codex", label="frontend-ui"),
            human_fe["id"],
        )

        # Frontend claims JS client, TSX priority badge, and JSX task list.
        claim_fe = core.claim(
            ClaimCreate(
                project_id=project.id,
                agent_id=agent_fe.id,
                paths=[
                    "frontend/src/api/client.js",
                    "frontend/src/components/TaskPriorityBadge.tsx",
                    "frontend/src/types/task.ts",
                ],
                mode=ClaimMode.EXCLUSIVE,
                intent="Maintain frontend API client and TaskPriorityBadge types",
            ),
            human_fe["id"],
        )

        # Backend claims backend schema + routes + openapi spec.
        claim_be = core.claim(
            ClaimCreate(
                project_id=project.id,
                agent_id=agent_be.id,
                paths=["backend/schemas.py", "backend/routes.py", "openapi.json"],
                mode=ClaimMode.EXCLUSIVE,
                intent="Evolve TaskResponse.priority schema",
            ),
            human_be["id"],
        )

        baseline = analysis.analyze_project(project.id, admin["id"], checkout)

        # Pre-claim context if another agent considers backend/routes.py vs frontend/src/App.jsx.
        pre_claim_routes = intelligence.pre_claim_context(
            project.id,
            admin["id"],
            ["backend/routes.py"],
        )
        pre_claim_app = intelligence.pre_claim_context(
            project.id,
            admin["id"],
            ["frontend/src/App.jsx"],
        )

        # Backend agent applies breaking schema change: priority string -> object {level, weight}
        schemas_file = checkout / "backend" / "schemas.py"
        schemas_text = schemas_file.read_text(encoding="utf-8")
        schemas_text = schemas_text.replace(
            'TaskPriority = Literal["low", "medium", "high"]',
            'class PriorityObject(BaseModel):\n    level: Literal["low", "medium", "high"]\n    weight: int\n\n\nTaskPriority = PriorityObject',
        ).replace('priority: TaskPriority = "medium"', "priority: PriorityObject")
        schemas_file.write_text(schemas_text, encoding="utf-8")

        openapi_file = checkout / "openapi.json"
        spec = json.loads(openapi_file.read_text(encoding="utf-8"))
        task_resp_props = spec["components"]["schemas"]["TaskResponse"]["properties"]
        task_resp_props["priority"] = {
            "type": "object",
            "title": "PriorityObject",
            "properties": {
                "level": {"type": "string"},
                "weight": {"type": "integer"},
            },
            "required": ["level", "weight"],
        }
        openapi_file.write_text(json.dumps(spec, indent=2), encoding="utf-8")

        updated = analysis.analyze_project(project.id, admin["id"], checkout)
        api_consumers = analysis.get_api_consumers(project.id, admin["id"], method="GET", path="/api/tasks")
        compatibility = analysis.get_contract_compatibility(project.id, admin["id"])
        blast = analysis.calculate_blast_radius(project.id, admin["id"], ["backend/schemas.py"], depth=6)
        ts_blast = analysis.calculate_blast_radius(project.id, admin["id"], ["frontend/src/types/task.ts"], depth=4)
        risks = intelligence.coordination_risks(project.id, admin["id"])
        inbox_fe = core.list_inbox(project.id, agent_fe.id, human_fe["id"], mark_read=False)

        graph = analysis.get_graph(project.id, admin["id"])
        return {
            "baseline_files": baseline["file_count"],
            "updated_files": updated["file_count"],
            "languages": graph["languages"],
            "dependency_types": graph["dependency_types"],
            "pre_claim_routes_safe": pre_claim_routes["safe_to_claim"],
            "pre_claim_app_safe": pre_claim_app["safe_to_claim"],
            "pre_claim_app_related_count": len(pre_claim_app["related_files"]),
            "api_consumers_for_get_tasks": [
                c["path"] for ep in api_consumers["endpoints"] for c in ep["consumers"]
            ],
            "compatibility_summary": compatibility["summary"],
            "breaking_changes": [
                c for c in compatibility["changes"] if c.get("breaking")
            ],
            "blast_affected_paths": [item["path"] for item in blast["affected_files"]],
            "ts_blast_affected_paths": [item["path"] for item in ts_blast["affected_files"]],
            "blast_cross_language": [item["path"] for item in blast["cross_language_dependencies"]],
            "blast_affected_tests": [item["path"] for item in blast["affected_tests"]],
            "blast_affected_agents": blast["affected_agents"],
            "coordination_risk_types": sorted({r["risk_type"] for r in risks["risks"]}),
            "frontend_inbox_notices": [
                {"kind": n.kind, "payload": n.payload} for n in inbox_fe
            ],
            "claims": {"backend": claim_be.claim_id, "frontend": claim_fe.claim_id},
        }


if __name__ == "__main__":
    print(json.dumps(run_phase10_contract_experiment(), indent=2))
