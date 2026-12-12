"""Phase 11 autonomous multi-agent orchestration service."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from typing import Any

from server.analysis.service import AnalysisService
from server.config import repository_checkout_path
from server.integrations.git import GitError, GitRepository
from server.intelligence.service import IntelligenceService
from server.orchestration.planner import compute_parallel_waves, decompose_goal
from server.orchestration.schemas import (
    ALLOWED_TASK_TRANSITIONS,
    AgentCapabilityUpsert,
    ApprovalCreateRequest,
    ApprovalDecisionRequest,
    ApprovalStatus,
    AssignmentMode,
    ExecutionPlanCreate,
    OrchestrationRiskLevel,
    PlanStatus,
    RecoveryActionRequest,
    TaskAssignRequest,
    TaskAssignmentDecisionRequest,
    TaskProgressCreate,
    TaskReviewDecisionRequest,
    TaskReviewSubmitRequest,
    TaskStatus,
    ValidationRunRequest,
)
from server.orchestration.validation import run_allowlisted_validation
from server.services.core import (
    AgentVCSError,
    ConflictError,
    CoreService,
    ForbiddenError,
    NotFoundError,
    new_id,
    timestamp,
    utc_now,
)
from server.services.paths import normalize_path, paths_overlap
from server.storage.interfaces import Repository, Transaction

DEFAULT_HEARTBEAT_STALL_SECONDS = 300
DEFAULT_REVIEW_STALL_SECONDS = 900
DEFAULT_RECONNECT_GRACE_SECONDS = 60

_TASK_SORT_STATUS_RANK = {
    TaskStatus.READY.value: 0,
    TaskStatus.IN_PROGRESS.value: 1,
    TaskStatus.ASSIGNED.value: 2,
    TaskStatus.REVIEW.value: 3,
    TaskStatus.BLOCKED.value: 4,
    TaskStatus.PROPOSED.value: 5,
    TaskStatus.FAILED.value: 6,
    TaskStatus.COMPLETED.value: 7,
    TaskStatus.CANCELLED.value: 8,
}


def _safe_overlap(left: str, right: str) -> bool:
    if not left or not right:
        return False
    if left.startswith(("/", "endpoint:")) or right.startswith(("/", "endpoint:")):
        return False
    try:
        return paths_overlap(left, right)
    except ValueError:
        return False


def _canonical_params_hash(parameters: dict[str, Any]) -> tuple[str, str]:
    serialized = json.dumps(parameters, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
    return serialized, digest


class OrchestrationService:
    """Coordinates planning, capability profiles, assignment, scheduling, recovery, validation, and approvals."""

    def __init__(
        self,
        repository: Repository,
        clock=utc_now,
        *,
        core_service: CoreService | None = None,
        analysis_service: AnalysisService | None = None,
        intelligence_service: IntelligenceService | None = None,
    ) -> None:
        self.repository = repository
        self.clock = clock
        self.core_service = core_service or CoreService(repository, clock=clock)
        self.analysis_service = analysis_service or AnalysisService(repository, clock=clock)
        self.intelligence_service = intelligence_service or IntelligenceService(repository, clock=clock)

    # ------------------------------------------------------------------
    # Internal helpers & serialization
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_ts(value: str | None) -> datetime | None:
        if not value:
            return None
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)

    @staticmethod
    def _record_event(
        connection: Transaction,
        project_id: str,
        event_type: str,
        payload: dict[str, Any],
        ts_text: str,
        *,
        plan_id: str | None = None,
        task_id: str | None = None,
        agent_id: str | None = None,
        mirror_to_ledger: bool = True,
    ) -> int:
        cur = connection.execute(
            """INSERT INTO orchestration_events
               (project_id, plan_id, task_id, agent_id, event_type, payload_json, ts)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                project_id,
                plan_id,
                task_id,
                agent_id,
                event_type,
                json.dumps(payload, sort_keys=True),
                ts_text,
            ),
        )
        if mirror_to_ledger:
            CoreService._append_event(
                connection,
                project_id,
                f"orchestration.{event_type}",
                agent_id,
                None,
                {"plan_id": plan_id, "task_id": task_id, **payload},
                ts_text,
            )
        return int(cur.lastrowid)

    @staticmethod
    def _task_dict(
        row: Any,
        *,
        upstream: list[dict[str, Any]] | None = None,
        downstream: list[dict[str, Any]] | None = None,
        task_key: str | None = None,
        wave_index: int = 0,
        assignable: bool = False,
    ) -> dict[str, Any]:
        return {
            "id": row["id"],
            "task_key": task_key,
            "plan_id": row["plan_id"],
            "project_id": row["project_id"],
            "parent_task_id": row["parent_task_id"],
            "title": row["title"],
            "description": row["description"],
            "acceptance_criteria": json.loads(row["acceptance_criteria_json"] or "[]"),
            "required_capabilities": json.loads(row["required_capabilities_json"] or "[]"),
            "relevant_files": json.loads(row["relevant_files_json"] or "[]"),
            "priority": int(row["priority"]),
            "estimated_complexity": row["estimated_complexity"],
            "risk_level": row["risk_level"],
            "status": row["status"],
            "wave_index": wave_index,
            "assignable": assignable,
            "assigned_agent_id": row["assigned_agent_id"],
            "lease_expires_at": row["lease_expires_at"],
            "last_heartbeat_at": row["last_heartbeat_at"],
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
            "failure_count": int(row["failure_count"]),
            "blocker_reason": row["blocker_reason"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "depends_on": upstream if upstream is not None else [],
            "dependents": downstream if downstream is not None else [],
        }

    @staticmethod
    def _public_plan_config(raw_config_json: str | None) -> dict[str, Any]:
        parsed = json.loads(raw_config_json or "{}")
        if not isinstance(parsed, dict):
            return {}
        return {key: value for key, value in parsed.items() if key != "_task_meta"}

    @staticmethod
    def _task_meta_from_config(raw_config_json: str | None) -> dict[str, dict[str, Any]]:
        parsed = json.loads(raw_config_json or "{}")
        if not isinstance(parsed, dict):
            return {}
        meta = parsed.get("_task_meta")
        return meta if isinstance(meta, dict) else {}

    @staticmethod
    def _plan_dict(row: Any, tasks: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "title": row["title"],
            "goal": row["goal"],
            "status": row["status"],
            "created_by": row["created_by"],
            "approved_by": row["approved_by"],
            "approved_at": row["approved_at"],
            "config": OrchestrationService._public_plan_config(row["config_json"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            **({"tasks": tasks} if tasks is not None else {}),
        }

    @staticmethod
    def _approval_dict(row: Any) -> dict[str, Any]:
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "action_type": row["action_type"],
            "resource_id": row["resource_id"],
            "parameters": json.loads(row["parameters_json"] or "{}"),
            "parameters_sha256": row["parameters_sha256"],
            "risk_level": row["risk_level"],
            "status": row["status"],
            "requested_by": row["requested_by"],
            "requested_by_agent_id": row["requested_by_agent_id"],
            "decided_by": row["decided_by"],
            "decision_note": row["decision_note"],
            "expires_at": row["expires_at"],
            "decided_at": row["decided_at"],
            "consumed_at": row["consumed_at"],
            "created_at": row["created_at"],
        }

    def _load_plan_tasks_and_deps(self, connection: Transaction, plan_id: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        plan_row = connection.execute(
            "SELECT status, config_json FROM execution_plans WHERE id = ?",
            (plan_id,),
        ).fetchone()
        plan_status = plan_row["status"] if plan_row is not None else ""
        task_meta = self._task_meta_from_config(plan_row["config_json"] if plan_row is not None else None)
        task_rows = connection.execute(
            """SELECT * FROM orchestration_tasks WHERE plan_id = ?
               ORDER BY priority DESC, created_at ASC, id ASC""",
            (plan_id,),
        ).fetchall()
        task_ids = [row["id"] for row in task_rows]
        if not task_ids:
            return [], []
        placeholders = ",".join("?" for _ in task_ids)
        dep_rows = connection.execute(
            f"""SELECT task_id, depends_on_task_id, dependency_kind
                FROM task_dependencies
                WHERE task_id IN ({placeholders})""",
            tuple(task_ids),
        ).fetchall()
        deps_by_task: dict[str, list[dict[str, Any]]] = {}
        dependents_by_task: dict[str, list[dict[str, Any]]] = {}
        dep_list: list[dict[str, Any]] = []
        for dep in dep_rows:
            edge = {
                "task_id": dep["task_id"],
                "depends_on_task_id": dep["depends_on_task_id"],
                "dependency_kind": dep["dependency_kind"],
            }
            dep_list.append(edge)
            deps_by_task.setdefault(dep["task_id"], []).append(
                {"task_id": dep["depends_on_task_id"], "kind": dep["dependency_kind"]}
            )
            dependents_by_task.setdefault(dep["depends_on_task_id"], []).append(
                {"task_id": dep["task_id"], "kind": dep["dependency_kind"]}
            )
        status_by_id = {row["id"]: row["status"] for row in task_rows}
        plan_assignable = plan_status in {PlanStatus.APPROVED.value, PlanStatus.ACTIVE.value}
        raw_tasks = [
            self._task_dict(
                row,
                upstream=deps_by_task.get(row["id"], []),
                downstream=dependents_by_task.get(row["id"], []),
                task_key=task_meta.get(row["id"], {}).get("task_key"),
                assignable=(
                    plan_assignable
                    and row["status"] == TaskStatus.READY.value
                    and all(
                        status_by_id.get(dep["task_id"]) == TaskStatus.COMPLETED.value
                        for dep in deps_by_task.get(row["id"], [])
                    )
                ),
            )
            for row in task_rows
        ]
        wave_index_by_id: dict[str, int] = {}
        try:
            for wave_idx, wave_tasks in enumerate(compute_parallel_waves(raw_tasks, dep_list)):
                for wt in wave_tasks:
                    wave_index_by_id[wt["id"]] = wave_idx
        except ValueError:
            wave_index_by_id = {t["id"]: 0 for t in raw_tasks}
        for t in raw_tasks:
            t["wave_index"] = wave_index_by_id.get(t["id"], 0)
        raw_tasks.sort(
            key=lambda t: (
                _TASK_SORT_STATUS_RANK.get(t["status"], 99),
                t["wave_index"],
                -int(t["priority"]),
                int(task_meta.get(t["id"], {}).get("order", 10**9)),
                t["created_at"],
                t["id"],
            )
        )
        return raw_tasks, dep_list

    def _require_plan(self, connection: Transaction, plan_id: str, project_id: str | None = None):
        row = connection.execute(
            "SELECT * FROM execution_plans WHERE id = ?",
            (plan_id,),
        ).fetchone()
        if row is None or (project_id is not None and row["project_id"] != project_id):
            raise NotFoundError(f"execution plan {plan_id!r} does not exist")
        return row

    def _require_task(self, connection: Transaction, task_id: str, project_id: str | None = None):
        row = connection.execute(
            "SELECT * FROM orchestration_tasks WHERE id = ?",
            (task_id,),
        ).fetchone()
        if row is None or (project_id is not None and row["project_id"] != project_id):
            raise NotFoundError(f"task {task_id!r} does not exist")
        return row

    def _sync_plan_readiness(self, connection: Transaction, plan_id: str, now_text: str) -> None:
        """Promote eligible `proposed` tasks to `ready` and conclude finished plans cleanly."""
        plan = connection.execute(
            "SELECT * FROM execution_plans WHERE id = ?",
            (plan_id,),
        ).fetchone()
        if plan is None:
            return
        tasks, deps = self._load_plan_tasks_and_deps(connection, plan_id)
        if not tasks:
            return
        status_by_id = {t["id"]: t["status"] for t in tasks}
        deps_by_task: dict[str, list[str]] = {}
        for d in deps:
            deps_by_task.setdefault(d["task_id"], []).append(d["depends_on_task_id"])

        if plan["status"] == PlanStatus.ACTIVE.value:
            for t in tasks:
                upstream = deps_by_task.get(t["id"], [])
                all_done = all(status_by_id.get(u) == TaskStatus.COMPLETED.value for u in upstream)
                any_failed_or_cancelled = any(
                    status_by_id.get(u) in {TaskStatus.FAILED.value, TaskStatus.CANCELLED.value}
                    for u in upstream
                )
                if t["status"] == TaskStatus.PROPOSED.value and all_done and not any_failed_or_cancelled:
                    connection.execute(
                        "UPDATE orchestration_tasks SET status = ?, updated_at = ? WHERE id = ? AND status = ?",
                        (TaskStatus.READY.value, now_text, t["id"], TaskStatus.PROPOSED.value),
                    )
                    status_by_id[t["id"]] = TaskStatus.READY.value
                elif t["status"] == TaskStatus.PROPOSED.value and any_failed_or_cancelled:
                    connection.execute(
                        """UPDATE orchestration_tasks
                           SET status = ?, blocker_reason = ?, updated_at = ?
                           WHERE id = ? AND status = ?""",
                        (
                            TaskStatus.BLOCKED.value,
                            "Upstream dependency failed or was cancelled.",
                            now_text,
                            t["id"],
                            TaskStatus.PROPOSED.value,
                        ),
                    )
                    status_by_id[t["id"]] = TaskStatus.BLOCKED.value

            final_states = set(status_by_id.values())
            if final_states and final_states.issubset({TaskStatus.COMPLETED.value, TaskStatus.CANCELLED.value}):
                target_plan_status = (
                    PlanStatus.COMPLETED.value
                    if TaskStatus.COMPLETED.value in final_states
                    else PlanStatus.CANCELLED.value
                )
                connection.execute(
                    "UPDATE execution_plans SET status = ?, updated_at = ? WHERE id = ?",
                    (target_plan_status, now_text, plan_id),
                )

    # ------------------------------------------------------------------
    # Stages 2 & 3 — Planning & Goal Decomposition
    # ------------------------------------------------------------------

    def create_execution_plan(self, request: ExecutionPlanCreate, human_id: str) -> dict[str, Any]:
        now_text = timestamp(self.clock())
        with self.repository.read() as conn:
            self.core_service._require_project_member(conn, request.project_id, human_id)
            run_row = conn.execute(
                """SELECT graph_json FROM analysis_runs
                   WHERE project_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1""",
                (request.project_id,),
            ).fetchone()
            known_files = (
                [
                    node["path"]
                    for node in json.loads(run_row["graph_json"]).get("nodes", [])
                    if node.get("kind") == "file" and node.get("path")
                ]
                if run_row is not None
                else []
            )

        draft_specs = decompose_goal(
            request.goal,
            known_files=known_files,
            custom_tasks=request.tasks,
        )
        plan_id = new_id("plan")
        title = request.title or (request.goal.strip()[:96] + ("..." if len(request.goal.strip()) > 96 else ""))
        initial_plan_status = (
            PlanStatus.PENDING_APPROVAL.value if request.request_approval else PlanStatus.DRAFT.value
        )

        key_to_task_id = {spec.key: new_id("task") for spec in draft_specs}
        stored_config = dict(request.config)
        stored_config["_task_meta"] = {
            key_to_task_id[spec.key]: {"task_key": spec.key, "order": idx}
            for idx, spec in enumerate(draft_specs)
        }

        with self.repository.transaction(immediate=True) as conn:
            self.core_service._require_project_member(conn, request.project_id, human_id)
            conn.execute(
                """INSERT INTO execution_plans
                   (id, project_id, title, goal, status, created_by, config_json, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    plan_id,
                    request.project_id,
                    title,
                    request.goal.strip(),
                    initial_plan_status,
                    human_id,
                    json.dumps(stored_config, sort_keys=True),
                    now_text,
                    now_text,
                ),
            )
            for spec in draft_specs:
                tid = key_to_task_id[spec.key]
                parent_id = key_to_task_id[spec.parent_key] if spec.parent_key else None
                conn.execute(
                    """INSERT INTO orchestration_tasks
                       (id, plan_id, project_id, parent_task_id, title, description,
                        acceptance_criteria_json, required_capabilities_json, relevant_files_json,
                        priority, estimated_complexity, risk_level, status,
                        created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        tid,
                        plan_id,
                        request.project_id,
                        parent_id,
                        spec.title,
                        spec.description,
                        json.dumps(spec.acceptance_criteria),
                        json.dumps(spec.required_capabilities),
                        json.dumps(spec.relevant_files),
                        int(spec.priority),
                        spec.estimated_complexity.value,
                        spec.risk_level.value,
                        TaskStatus.PROPOSED.value,
                        now_text,
                        now_text,
                    ),
                )
            for spec in draft_specs:
                tid = key_to_task_id[spec.key]
                for dep_key in spec.depends_on:
                    conn.execute(
                        """INSERT INTO task_dependencies (task_id, depends_on_task_id, dependency_kind)
                           VALUES (?, ?, ?)""",
                        (tid, key_to_task_id[dep_key], spec.dependency_kind.value),
                    )

            approval_id: str | None = None
            if request.request_approval:
                approval_id = self._insert_approval_row(
                    conn,
                    project_id=request.project_id,
                    action_type="plan.execute",
                    resource_id=plan_id,
                    parameters={"plan_id": plan_id, "task_count": len(draft_specs)},
                    risk_level=OrchestrationRiskLevel.MEDIUM.value,
                    requested_by=human_id,
                    requested_by_agent_id=None,
                    expires_at=timestamp(self.clock() + timedelta(days=7)),
                    now_text=now_text,
                )

            self._record_event(
                conn,
                request.project_id,
                "plan.created",
                {
                    "title": title,
                    "task_count": len(draft_specs),
                    "status": initial_plan_status,
                    "approval_id": approval_id,
                },
                now_text,
                plan_id=plan_id,
            )

        plan_data = self.get_execution_plan(plan_id, human_id)
        if approval_id is not None:
            plan_data["pending_approval_id"] = approval_id
        return plan_data

    def list_execution_plans(self, project_id: str, human_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 200))
        with self.repository.read() as conn:
            self.core_service._require_project_member(conn, project_id, human_id)
            rows = conn.execute(
                """SELECT * FROM execution_plans WHERE project_id = ?
                   ORDER BY created_at DESC, id DESC LIMIT ?""",
                (project_id, safe_limit),
            ).fetchall()
            out = []
            for row in rows:
                tasks, deps = self._load_plan_tasks_and_deps(conn, row["id"])
                waves = compute_parallel_waves(tasks, deps) if tasks else []
                item = self._plan_dict(row, tasks)
                item["ready_task_ids"] = [t["id"] for t in tasks if t["assignable"]]
                item["waves"] = [
                    [
                        {
                            "task_id": t["id"],
                            "task_key": t.get("task_key"),
                            "title": t["title"],
                            "status": t["status"],
                            "priority": t["priority"],
                            "assignable": t["assignable"],
                        }
                        for t in wave
                    ]
                    for wave in waves
                ]
                out.append(item)
            return out

    def get_execution_plan(self, plan_id: str, human_id: str) -> dict[str, Any]:
        with self.repository.read() as conn:
            row = self._require_plan(conn, plan_id)
            self.core_service._require_project_member(conn, row["project_id"], human_id)
            tasks, deps = self._load_plan_tasks_and_deps(conn, plan_id)
            waves = compute_parallel_waves(tasks, deps) if tasks else []
        result = self._plan_dict(row, tasks)
        result["ready_task_ids"] = [t["id"] for t in tasks if t["assignable"]]
        result["dependencies"] = deps
        result["waves"] = [
            [
                {
                    "task_id": t["id"],
                    "task_key": t.get("task_key"),
                    "title": t["title"],
                    "status": t["status"],
                    "priority": t["priority"],
                    "assignable": t["assignable"],
                }
                for t in wave
            ]
            for wave in waves
        ]
        return result

    def get_task(self, task_id: str, human_id: str) -> dict[str, Any]:
        with self.repository.read() as conn:
            row = self._require_task(conn, task_id)
            self.core_service._require_project_member(conn, row["project_id"], human_id)
            tasks, _ = self._load_plan_tasks_and_deps(conn, row["plan_id"])
            task = next(item for item in tasks if item["id"] == task_id)
            progress_rows = conn.execute(
                """SELECT * FROM task_progress_events WHERE task_id = ?
                   ORDER BY created_at DESC, id DESC LIMIT 50""",
                (task_id,),
            ).fetchall()
            validation_rows = conn.execute(
                """SELECT * FROM validation_runs WHERE task_id = ?
                   ORDER BY created_at DESC, id DESC LIMIT 20""",
                (task_id,),
            ).fetchall()
        task["progress_events"] = [
            {
                "id": pr["id"],
                "agent_id": pr["agent_id"],
                "event_kind": pr["event_kind"],
                "summary": pr["summary"],
                "payload": json.loads(pr["payload_json"] or "{}"),
                "created_at": pr["created_at"],
            }
            for pr in progress_rows
        ]
        task["validation_runs"] = [
            {
                "id": vr["id"],
                "agent_id": vr["agent_id"],
                "command_name": vr["command_name"],
                "status": vr["status"],
                "exit_code": vr["exit_code"],
                "duration_ms": vr["duration_ms"],
                "output_excerpt": vr["output_excerpt"],
                "checks": json.loads(vr["checks_json"] or "{}"),
                "created_at": vr["created_at"],
            }
            for vr in validation_rows
        ]
        return task

    # ------------------------------------------------------------------
    # Stage 4 — Agent Capability Profiles
    # ------------------------------------------------------------------

    def upsert_agent_capabilities(
        self,
        agent_id: str,
        request: AgentCapabilityUpsert,
        human_id: str,
    ) -> dict[str, Any]:
        now_text = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as conn:
            agent_row = conn.execute("SELECT * FROM agents WHERE id = ?", (agent_id,)).fetchone()
            if agent_row is None or agent_row["project_id"] != request.project_id:
                raise NotFoundError(f"agent {agent_id!r} does not exist in project {request.project_id!r}")
            self.core_service._require_project_member(conn, request.project_id, human_id)
            is_admin_row = conn.execute("SELECT is_admin FROM humans WHERE id = ?", (human_id,)).fetchone()
            if agent_row["human_id"] != human_id and not (is_admin_row and is_admin_row["is_admin"]):
                raise ForbiddenError("cannot update capability profile for another human's agent")

            conn.execute(
                """INSERT INTO agent_capabilities
                   (agent_id, project_id, declared_skills_json, max_concurrent_tasks,
                    availability_status, metadata_json, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(agent_id) DO UPDATE SET
                       declared_skills_json = excluded.declared_skills_json,
                       max_concurrent_tasks = excluded.max_concurrent_tasks,
                       availability_status = excluded.availability_status,
                       metadata_json = excluded.metadata_json,
                       updated_at = excluded.updated_at""",
                (
                    agent_id,
                    request.project_id,
                    json.dumps(request.declared_skills),
                    int(request.max_concurrent_tasks),
                    request.availability_status.value,
                    json.dumps(request.metadata, sort_keys=True),
                    now_text,
                ),
            )
            self._record_event(
                conn,
                request.project_id,
                "agent.capabilities_updated",
                {
                    "declared_skills": request.declared_skills,
                    "max_concurrent_tasks": int(request.max_concurrent_tasks),
                    "availability_status": request.availability_status.value,
                },
                now_text,
                agent_id=agent_id,
            )
        return self.get_agent_capability_profile(request.project_id, agent_id, human_id)

    def _build_capability_profile(self, conn: Transaction, project_id: str, agent_row: Any, now_text: str) -> dict[str, Any]:
        agent_id = agent_row["id"]
        cap = conn.execute(
            "SELECT * FROM agent_capabilities WHERE agent_id = ?",
            (agent_id,),
        ).fetchone()
        declared_skills = json.loads(cap["declared_skills_json"] or "[]") if cap else []
        max_tasks = int(cap["max_concurrent_tasks"]) if cap else 2
        availability = cap["availability_status"] if cap else "available"
        metadata = json.loads(cap["metadata_json"] or "{}") if (cap and cap["metadata_json"]) else {}

        task_rows = conn.execute(
            """SELECT status, started_at, completed_at, failure_count
               FROM orchestration_tasks
               WHERE project_id = ? AND assigned_agent_id = ?""",
            (project_id, agent_id),
        ).fetchall()
        active_tasks = sum(
            1 for r in task_rows if r["status"] in {TaskStatus.ASSIGNED.value, TaskStatus.IN_PROGRESS.value, TaskStatus.REVIEW.value}
        )
        completed_tasks = sum(1 for r in task_rows if r["status"] == TaskStatus.COMPLETED.value)
        failed_tasks = sum(1 for r in task_rows if r["status"] == TaskStatus.FAILED.value)
        measured_total = completed_tasks + failed_tasks
        failure_rate = round(failed_tasks / measured_total, 4) if measured_total > 0 else None

        durations: list[float] = []
        for r in task_rows:
            if r["status"] == TaskStatus.COMPLETED.value and r["started_at"] and r["completed_at"]:
                try:
                    t_start = self._parse_ts(r["started_at"])
                    t_end = self._parse_ts(r["completed_at"])
                    if t_start and t_end and t_end >= t_start:
                        durations.append((t_end - t_start).total_seconds())
                except ValueError:
                    continue
        avg_completion_seconds = round(sum(durations) / len(durations), 3) if durations else None

        active_claims_count = int(
            conn.execute(
                """SELECT COUNT(*) FROM claims
                   WHERE project_id = ? AND agent_id = ? AND status = 'active' AND lease_expires_at > ?""",
                (project_id, agent_id, now_text),
            ).fetchone()[0]
        )

        # Inferred availability stays truthful if workload meets cap.
        effective_availability = (
            "busy" if availability == "available" and active_tasks >= max_tasks else availability
        )

        return {
            "agent_id": agent_id,
            "project_id": project_id,
            "human_id": agent_row["human_id"],
            "tool": agent_row["tool"],
            "label": agent_row["label"],
            "last_seen": agent_row["last_seen"],
            "declared_capabilities": declared_skills,
            "max_concurrent_tasks": max_tasks,
            "availability_status": effective_availability,
            "configured_availability_status": availability,
            "metadata": metadata,
            "measured_metrics": {
                "current_workload": active_tasks,
                "active_claims": active_claims_count,
                "historical_completed_tasks": completed_tasks,
                "historical_failed_tasks": failed_tasks,
                "task_failure_rate": failure_rate,
                "avg_task_completion_seconds": avg_completion_seconds,
            },
        }

    def get_agent_capability_profile(self, project_id: str, agent_id: str, human_id: str) -> dict[str, Any]:
        now_text = timestamp(self.clock())
        with self.repository.read() as conn:
            self.core_service._require_project_member(conn, project_id, human_id)
            agent_row = conn.execute(
                "SELECT * FROM agents WHERE id = ? AND project_id = ?",
                (agent_id, project_id),
            ).fetchone()
            if agent_row is None:
                raise NotFoundError(f"agent {agent_id!r} does not exist in project {project_id!r}")
            profile = self._build_capability_profile(conn, project_id, agent_row, now_text)
        rel = self.intelligence_service.reliability_report(project_id, agent_id, agent_row["human_id"])
        profile["measured_metrics"]["verification_reliability_score"] = rel["score"]
        profile["measured_metrics"]["verification_confidence"] = rel["confidence"]
        return profile

    def list_agent_capabilities(self, project_id: str, human_id: str) -> list[dict[str, Any]]:
        now_text = timestamp(self.clock())
        with self.repository.read() as conn:
            self.core_service._require_project_member(conn, project_id, human_id)
            agent_rows = conn.execute(
                "SELECT * FROM agents WHERE project_id = ? ORDER BY label, id",
                (project_id,),
            ).fetchall()
            profiles = [self._build_capability_profile(conn, project_id, row, now_text) for row in agent_rows]
        for profile in profiles:
            rel = self.intelligence_service.reliability_report(
                project_id,
                profile["agent_id"],
                profile["human_id"],
            )
            profile["measured_metrics"]["verification_reliability_score"] = rel["score"]
            profile["measured_metrics"]["verification_confidence"] = rel["confidence"]
        return profiles

    # ------------------------------------------------------------------
    # Stage 5 — Assignment Recommendation & Concurrency-Safe Assignment
    # ------------------------------------------------------------------

    def recommend_task_assignment(
        self,
        task_id: str,
        human_id: str,
        *,
        _profiles: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        with self.repository.read() as conn:
            task_row = self._require_task(conn, task_id)
            project_id = task_row["project_id"]
            self.core_service._require_project_member(conn, project_id, human_id)
            plan_row = self._require_plan(conn, task_row["plan_id"])
            tasks, deps = self._load_plan_tasks_and_deps(conn, task_row["plan_id"])
            task_dict = next(t for t in tasks if t["id"] == task_id)
            status_map = {t["id"]: t["status"] for t in tasks}
            unmet_deps = [
                d["depends_on_task_id"]
                for d in deps
                if d["task_id"] == task_id and status_map.get(d["depends_on_task_id"]) != TaskStatus.COMPLETED.value
            ]

        profiles = _profiles if _profiles is not None else self.list_agent_capabilities(project_id, human_id)
        relevant_files = task_dict["relevant_files"]
        pre_ctx = (
            self.intelligence_service.pre_claim_context(project_id, human_id, relevant_files)
            if relevant_files
            else None
        )
        req_caps = set(task_dict["required_capabilities"])

        candidates: list[dict[str, Any]] = []
        for prof in profiles:
            declared = set(prof["declared_capabilities"])
            matched_caps = sorted(req_caps & declared)
            missing_caps = sorted(req_caps - declared)
            cap_ratio = (len(matched_caps) / len(req_caps)) if req_caps else 1.0
            workload = prof["measured_metrics"]["current_workload"]
            max_load = prof["max_concurrent_tasks"]
            avail = prof["availability_status"]

            eligible = (
                avail not in {"unavailable", "offline"}
                and workload < max_load
                and plan_row["status"] in {PlanStatus.APPROVED.value, PlanStatus.ACTIVE.value}
                and not unmet_deps
            )

            other_claim_conflicts = []
            own_held_paths = []
            if pre_ctx:
                for owner in pre_ctx["existing_owners"]:
                    if owner["agent_id"] == prof["agent_id"]:
                        own_held_paths.append(owner["path"])
                    elif owner["mode"] == "exclusive":
                        other_claim_conflicts.append(owner)

            score = 0.0
            score += cap_ratio * 45.0
            headroom = max(0, max_load - workload) / max(max_load, 1)
            score += headroom * 20.0
            if avail == "available":
                score += 15.0
            elif avail == "busy":
                score += 2.0
            rel_score = prof["measured_metrics"].get("verification_reliability_score")
            if rel_score is not None:
                score += (float(rel_score) / 100.0) * 10.0
            else:
                score += 5.0
            fail_rate = prof["measured_metrics"].get("task_failure_rate")
            if fail_rate is not None:
                score -= float(fail_rate) * 15.0
            if own_held_paths:
                score += 5.0
            if other_claim_conflicts:
                score -= 25.0
            score = round(max(0.0, min(100.0, score)), 2)

            uncertainties: list[str] = []
            if not req_caps:
                uncertainties.append("Task defines no required capability tags.")
            if rel_score is None and prof["measured_metrics"]["historical_completed_tasks"] == 0:
                uncertainties.append("Agent has no prior completed tasks or verification observations.")
            if pre_ctx and pre_ctx["contract_compatibility_risks"]:
                uncertainties.append("Related cross-language API contracts have active compatibility warnings.")
            if unmet_deps:
                uncertainties.append(f"Blocked by unfinished upstream task(s): {', '.join(unmet_deps)}")

            reason_parts = [
                f"Matched {len(matched_caps)}/{len(req_caps)} required capabilities" if req_caps else "No restricted capabilities required",
                f"workload {workload}/{max_load}",
                f"availability={avail}",
            ]
            if own_held_paths:
                reason_parts.append(f"already holds related path(s) {', '.join(own_held_paths)}")
            if other_claim_conflicts:
                reason_parts.append(
                    f"blocked by {len(other_claim_conflicts)} exclusive claim(s) held by other agents"
                )

            candidates.append(
                {
                    "agent_id": prof["agent_id"],
                    "label": prof["label"],
                    "tool": prof["tool"],
                    "score": score,
                    "eligible": eligible and not other_claim_conflicts,
                    "matched_capabilities": matched_caps,
                    "missing_capabilities": missing_caps,
                    "current_workload": workload,
                    "max_concurrent_tasks": max_load,
                    "availability_status": avail,
                    "conflicts": other_claim_conflicts,
                    "advisory_risks": pre_ctx["advisory_dependency_risks"] if pre_ctx else [],
                    "explanation": "; ".join(reason_parts),
                    "uncertainties": uncertainties,
                }
            )

        candidates.sort(key=lambda item: (not item["eligible"], -item["score"], item["label"], item["agent_id"]))
        top = candidates[0] if candidates else None
        return {
            "task_id": task_id,
            "project_id": project_id,
            "task_status": task_dict["status"],
            "unmet_dependencies": unmet_deps,
            "recommended_agent": top,
            "candidates": candidates,
            "note": "Task assignment never grants file ownership; agents must still claim target paths.",
        }

    def assign_task(self, task_id: str, request: TaskAssignRequest, human_id: str) -> dict[str, Any]:
        now = self.clock()
        now_text = timestamp(now)
        lease_expires = timestamp(now + timedelta(seconds=request.lease_seconds))

        with self.repository.transaction(immediate=True) as conn:
            task_row = self._require_task(conn, task_id)
            project_id = task_row["project_id"]
            self.core_service._require_project_member(conn, project_id, human_id)
            plan_row = self._require_plan(conn, task_row["plan_id"])
            if plan_row["status"] not in {PlanStatus.APPROVED.value, PlanStatus.ACTIVE.value}:
                raise ConflictError(
                    f"cannot assign task while plan status is {plan_row['status']!r}; explicit plan approval is required"
                )

            agent_row = conn.execute(
                "SELECT * FROM agents WHERE id = ? AND project_id = ?",
                (request.agent_id, project_id),
            ).fetchone()
            if agent_row is None:
                raise NotFoundError(f"agent {request.agent_id!r} is not registered in project {project_id!r}")

            self._sync_plan_readiness(conn, plan_row["id"], now_text)
            task_row = self._require_task(conn, task_id)
            if task_row["status"] not in {TaskStatus.READY.value, TaskStatus.ASSIGNED.value}:
                if task_row["status"] == TaskStatus.PROPOSED.value:
                    unmet_proposed = conn.execute(
                        """SELECT td.depends_on_task_id
                           FROM task_dependencies td
                           JOIN orchestration_tasks up ON up.id = td.depends_on_task_id
                           WHERE td.task_id = ? AND up.status != 'completed'""",
                        (task_id,),
                    ).fetchall()
                    if unmet_proposed:
                        deps_text = ", ".join(r["depends_on_task_id"] for r in unmet_proposed)
                        raise ConflictError(
                            f"task {task_id!r} is in state {task_row['status']!r} and cannot be assigned; "
                            f"incomplete dependencies: {deps_text}"
                        )
                    if plan_row["status"] != PlanStatus.ACTIVE.value:
                        raise ConflictError(
                            f"task {task_id!r} is in state {task_row['status']!r} and cannot be assigned; "
                            f"activate execution plan {plan_row['id']!r} first"
                        )
                raise ConflictError(
                    f"task {task_id!r} is in state {task_row['status']!r} and cannot be assigned"
                )

            # Verify dependencies are all completed
            unmet = conn.execute(
                """SELECT td.depends_on_task_id
                   FROM task_dependencies td
                   JOIN orchestration_tasks up ON up.id = td.depends_on_task_id
                   WHERE td.task_id = ? AND up.status != 'completed'""",
                (task_id,),
            ).fetchall()
            if unmet:
                raise ConflictError(
                    f"cannot assign task prematurely; incomplete dependencies: {', '.join(r['depends_on_task_id'] for r in unmet)}"
                )

            # Check availability & workload limit atomically inside immediate transaction
            cap_row = conn.execute(
                "SELECT max_concurrent_tasks, availability_status FROM agent_capabilities WHERE agent_id = ?",
                (request.agent_id,),
            ).fetchone()
            max_load = int(cap_row["max_concurrent_tasks"]) if cap_row else 2
            avail = cap_row["availability_status"] if cap_row else "available"
            if avail in {"unavailable", "offline"}:
                raise ConflictError(f"agent {request.agent_id!r} is marked {avail}")

            current_load = int(
                conn.execute(
                    """SELECT COUNT(*) FROM orchestration_tasks
                       WHERE project_id = ? AND assigned_agent_id = ? AND id != ?
                         AND status IN ('assigned', 'in_progress', 'review')""",
                    (project_id, request.agent_id, task_id),
                ).fetchone()[0]
            )
            if current_load >= max_load:
                raise ConflictError(
                    f"agent {request.agent_id!r} has reached workload limit ({current_load}/{max_load})"
                )

            previous_agent = task_row["assigned_agent_id"]
            is_reassignment = previous_agent is not None and previous_agent != request.agent_id
            if is_reassignment:
                if not request.approval_id:
                    raise ConflictError(
                        f"task {task_id!r} is already assigned to agent {previous_agent!r}; "
                        "explicit task.reassign approval or release_to_ready recovery is required"
                    )
                self._consume_approval_in_tx(
                    conn,
                    project_id=project_id,
                    approval_id=request.approval_id,
                    action_type="task.reassign",
                    resource_id=task_id,
                    parameters={"task_id": task_id, "target_agent_id": request.agent_id},
                    consumer_human_id=human_id,
                    now_text=now_text,
                )

            # Ensure relevant_files do not carry hard active exclusive claim by a DIFFERENT agent
            relevant_files = json.loads(task_row["relevant_files_json"] or "[]")
            if relevant_files:
                active_claims = conn.execute(
                    """SELECT c.id, c.agent_id, cp.path, cp.mode
                       FROM claims c JOIN claim_paths cp ON cp.claim_id = c.id
                       WHERE c.project_id = ? AND c.status = 'active' AND c.lease_expires_at > ?""",
                    (project_id, now_text),
                ).fetchall()
                for cl in active_claims:
                    if cl["agent_id"] != request.agent_id and cl["mode"] == "exclusive":
                        if any(_safe_overlap(rf, cl["path"]) for rf in relevant_files):
                            raise ConflictError(
                                f"target file overlaps exclusive claim {cl['id']} held by agent {cl['agent_id']!r}"
                            )

            if task_row["status"] == TaskStatus.ASSIGNED.value and previous_agent == request.agent_id:
                conn.execute(
                    "UPDATE orchestration_tasks SET lease_expires_at = ?, updated_at = ? WHERE id = ?",
                    (lease_expires, now_text, task_id),
                )
            else:
                conn.execute(
                    """UPDATE task_assignments SET status = 'superseded', ended_at = ?
                       WHERE task_id = ? AND status = 'active'""",
                    (now_text, task_id),
                )
                assign_id = new_id("assign")
                rationale = {"reason": request.reason or f"{request.mode.value} assignment", "previous_agent": previous_agent}
                conn.execute(
                    """INSERT INTO task_assignments
                       (id, project_id, task_id, agent_id, mode, status, score, rationale_json, assigned_by, created_at)
                       VALUES (?, ?, ?, ?, ?, 'active', NULL, ?, ?, ?)""",
                    (
                        assign_id,
                        project_id,
                        task_id,
                        request.agent_id,
                        request.mode.value,
                        json.dumps(rationale, sort_keys=True),
                        human_id,
                        now_text,
                    ),
                )
                if is_reassignment:
                    updated = conn.execute(
                        """UPDATE orchestration_tasks
                           SET status = 'assigned', assigned_agent_id = ?, lease_expires_at = ?, updated_at = ?
                           WHERE id = ? AND status = 'assigned' AND assigned_agent_id = ?""",
                        (request.agent_id, lease_expires, now_text, task_id, previous_agent),
                    )
                else:
                    updated = conn.execute(
                        """UPDATE orchestration_tasks
                           SET status = 'assigned', assigned_agent_id = ?, lease_expires_at = ?, updated_at = ?
                           WHERE id = ? AND status = 'ready' AND assigned_agent_id IS NULL""",
                        (request.agent_id, lease_expires, now_text, task_id),
                    )
                if updated.rowcount != 1:
                    raise ConflictError(f"task {task_id!r} could not be atomically assigned due to concurrent update")
                self._record_event(
                    conn,
                    project_id,
                    "task.assigned",
                    {
                        "assignment_id": assign_id,
                        "mode": request.mode.value,
                        "reassigned_from": previous_agent,
                    },
                    now_text,
                    plan_id=plan_row["id"],
                    task_id=task_id,
                    agent_id=request.agent_id,
                )
                CoreService._create_notice(
                    conn,
                    project_id,
                    request.agent_id,
                    "task_assigned",
                    {"task_id": task_id, "plan_id": plan_row["id"], "title": task_row["title"]},
                    now_text,
                )
        return self.get_task(task_id, human_id)

    def reject_task_assignment(
        self,
        task_id: str,
        request: TaskAssignmentDecisionRequest,
        human_id: str,
    ) -> dict[str, Any]:
        now_text = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as conn:
            task_row = self._require_task(conn, task_id)
            self.core_service._require_agent(conn, task_row["project_id"], request.agent_id, human_id)
            if task_row["assigned_agent_id"] != request.agent_id or task_row["status"] not in {
                TaskStatus.ASSIGNED.value,
                TaskStatus.IN_PROGRESS.value,
            }:
                raise ConflictError("agent does not hold an active assignment on this task")
            conn.execute(
                """UPDATE task_assignments SET status = 'rejected', ended_at = ?
                   WHERE task_id = ? AND agent_id = ? AND status = 'active'""",
                (now_text, task_id, request.agent_id),
            )
            conn.execute(
                """UPDATE orchestration_tasks
                   SET status = 'ready', assigned_agent_id = NULL, lease_expires_at = NULL, updated_at = ?
                   WHERE id = ?""",
                (now_text, task_id),
            )
            self._record_event(
                conn,
                task_row["project_id"],
                "task.assignment_rejected",
                {"reason": request.reason},
                now_text,
                plan_id=task_row["plan_id"],
                task_id=task_id,
                agent_id=request.agent_id,
            )
        return self.get_task(task_id, human_id)

    # ------------------------------------------------------------------
    # Stage 6 — Dependency-Aware Scheduler
    # ------------------------------------------------------------------

    def preview_execution_plan(self, plan_id: str, human_id: str) -> dict[str, Any]:
        plan = self.get_execution_plan(plan_id, human_id)
        profiles = self.list_agent_capabilities(plan["project_id"], human_id)
        recommendations: dict[str, Any] = {}
        for task in plan["tasks"]:
            rec = self.recommend_task_assignment(task["id"], human_id, _profiles=profiles)
            top = rec["recommended_agent"]
            recommendations[task["id"]] = (
                {"agent_id": top["agent_id"], "label": top["label"], "score": top["score"], "eligible": top["eligible"]}
                if top
                else None
            )

        waves = []
        for idx, wave in enumerate(plan["waves"], start=1):
            waves.append(
                {
                    "wave": idx,
                    "parallelizable_count": len(wave),
                    "tasks": [
                        {
                            "task_id": item["task_id"],
                            "task_key": item.get("task_key"),
                            "title": item["title"],
                            "status": item["status"],
                            "priority": item["priority"],
                            "assignable": item.get("assignable", False),
                            "recommended_agent": recommendations.get(item["task_id"]),
                        }
                        for item in wave
                    ],
                }
            )
        blocking = [
            {
                "task_id": t["id"],
                "title": t["title"],
                "blocked_by": [d["task_id"] for d in t["depends_on"]],
            }
            for t in plan["tasks"]
            if t["depends_on"]
        ]
        checkpoints = [
            {"task_id": t["id"], "title": t["title"], "dependencies": t["depends_on"]}
            for t in plan["tasks"]
            if any(d["kind"] in {"contract", "integration"} for d in t["depends_on"])
        ]
        return {
            "plan_id": plan_id,
            "project_id": plan["project_id"],
            "status": plan["status"],
            "parallel_waves": waves,
            "blocking_dependencies": blocking,
            "integration_checkpoints": checkpoints,
            "duration_estimate_note": "Execution duration is intentionally omitted unless measured from historical runs.",
        }

    def activate_execution_plan(self, plan_id: str, human_id: str, *, approval_id: str | None = None) -> dict[str, Any]:
        now_text = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as conn:
            plan = self._require_plan(conn, plan_id)
            self.core_service._require_admin(conn, human_id)
            self.core_service._require_project_member(conn, plan["project_id"], human_id)
            if plan["status"] == PlanStatus.ACTIVE.value and approval_id is None:
                return self.get_execution_plan(plan_id, human_id)
            if plan["status"] not in {PlanStatus.PENDING_APPROVAL.value, PlanStatus.DRAFT.value, PlanStatus.APPROVED.value}:
                raise ConflictError(f"cannot launch plan in status {plan['status']!r}")

            if approval_id:
                self._consume_approval_in_tx(
                    conn,
                    project_id=plan["project_id"],
                    approval_id=approval_id,
                    action_type="plan.execute",
                    resource_id=plan_id,
                    parameters={"plan_id": plan_id},
                    consumer_human_id=human_id,
                    now_text=now_text,
                    subset_match=True,
                )
            elif plan["status"] != PlanStatus.APPROVED.value:
                # Look up an already-approved bound approval or require one explicitly.
                approved_row = conn.execute(
                    """SELECT id FROM approval_requests
                       WHERE project_id = ? AND action_type = 'plan.execute' AND resource_id = ? AND status = 'approved'
                       ORDER BY created_at DESC LIMIT 1""",
                    (plan["project_id"], plan_id),
                ).fetchone()
                if approved_row is None:
                    raise ConflictError(
                        "explicit human approval is required before launching an execution plan"
                    )
                self._consume_approval_in_tx(
                    conn,
                    project_id=plan["project_id"],
                    approval_id=approved_row["id"],
                    action_type="plan.execute",
                    resource_id=plan_id,
                    parameters={"plan_id": plan_id},
                    consumer_human_id=human_id,
                    now_text=now_text,
                    subset_match=True,
                )

            conn.execute(
                """UPDATE execution_plans
                   SET status = 'active', approved_by = COALESCE(approved_by, ?),
                       approved_at = COALESCE(approved_at, ?), updated_at = ?
                   WHERE id = ?""",
                (human_id, now_text, now_text, plan_id),
            )
            self._sync_plan_readiness(conn, plan_id, now_text)
            self._record_event(
                conn,
                plan["project_id"],
                "plan.activated",
                {"approved_by": human_id},
                now_text,
                plan_id=plan_id,
            )
        return self.get_execution_plan(plan_id, human_id)

    def pause_execution_plan(self, plan_id: str, human_id: str) -> dict[str, Any]:
        return self._set_plan_control_state(plan_id, human_id, target=PlanStatus.PAUSED, allowed={PlanStatus.ACTIVE})

    def resume_execution_plan(self, plan_id: str, human_id: str) -> dict[str, Any]:
        return self._set_plan_control_state(plan_id, human_id, target=PlanStatus.ACTIVE, allowed={PlanStatus.PAUSED})

    def cancel_execution_plan(self, plan_id: str, human_id: str) -> dict[str, Any]:
        now_text = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as conn:
            plan = self._require_plan(conn, plan_id)
            self.core_service._require_project_member(conn, plan["project_id"], human_id)
            if plan["status"] in {PlanStatus.COMPLETED.value, PlanStatus.CANCELLED.value}:
                raise ConflictError(f"plan {plan_id!r} is already {plan['status']!r}")
            conn.execute(
                "UPDATE execution_plans SET status = 'cancelled', updated_at = ? WHERE id = ?",
                (now_text, plan_id),
            )
            conn.execute(
                """UPDATE orchestration_tasks SET status = 'cancelled', updated_at = ?
                   WHERE plan_id = ? AND status NOT IN ('completed', 'failed', 'cancelled')""",
                (now_text, plan_id),
            )
            conn.execute(
                """UPDATE task_assignments SET status = 'revoked', ended_at = ?
                   WHERE task_id IN (SELECT id FROM orchestration_tasks WHERE plan_id = ?) AND status = 'active'""",
                (now_text, plan_id),
            )
            self._record_event(conn, plan["project_id"], "plan.cancelled", {"cancelled_by": human_id}, now_text, plan_id=plan_id)
        return self.get_execution_plan(plan_id, human_id)

    def _set_plan_control_state(self, plan_id: str, human_id: str, *, target: PlanStatus, allowed: set[PlanStatus]) -> dict[str, Any]:
        now_text = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as conn:
            plan = self._require_plan(conn, plan_id)
            self.core_service._require_project_member(conn, plan["project_id"], human_id)
            if PlanStatus(plan["status"]) not in allowed:
                raise ConflictError(f"cannot transition plan from {plan['status']!r} to {target.value!r}")
            conn.execute(
                "UPDATE execution_plans SET status = ?, updated_at = ? WHERE id = ?",
                (target.value, now_text, plan_id),
            )
            if target == PlanStatus.ACTIVE:
                self._sync_plan_readiness(conn, plan_id, now_text)
            self._record_event(conn, plan["project_id"], f"plan.{target.value}", {"actor": human_id}, now_text, plan_id=plan_id)
        return self.get_execution_plan(plan_id, human_id)

    def get_ready_tasks(self, project_id: str, human_id: str, *, plan_id: str | None = None) -> dict[str, Any]:
        now_text = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as conn:
            self.core_service._require_project_member(conn, project_id, human_id)
            if plan_id is not None:
                self._require_plan(conn, plan_id, project_id=project_id)
                self._sync_plan_readiness(conn, plan_id, now_text)
            else:
                active_plans = conn.execute(
                    "SELECT id FROM execution_plans WHERE project_id = ? AND status = 'active'",
                    (project_id,),
                ).fetchall()
                for p in active_plans:
                    self._sync_plan_readiness(conn, p["id"], now_text)

            query = """SELECT t.* FROM orchestration_tasks t
                       JOIN execution_plans p ON p.id = t.plan_id
                       WHERE t.project_id = ? AND p.status = 'active'"""
            params: list[Any] = [project_id]
            if plan_id is not None:
                query += " AND t.plan_id = ?"
                params.append(plan_id)
            query += " ORDER BY t.priority DESC, t.created_at ASC, t.id ASC"
            rows = conn.execute(query, tuple(params)).fetchall()

        ready = [self._task_dict(r) for r in rows if r["status"] == TaskStatus.READY.value]
        blocked = [self._task_dict(r) for r in rows if r["status"] in {TaskStatus.BLOCKED.value, TaskStatus.PROPOSED.value}]
        in_progress = [self._task_dict(r) for r in rows if r["status"] in {TaskStatus.ASSIGNED.value, TaskStatus.IN_PROGRESS.value}]
        review = [self._task_dict(r) for r in rows if r["status"] == TaskStatus.REVIEW.value]
        completed = [self._task_dict(r) for r in rows if r["status"] == TaskStatus.COMPLETED.value]
        return {
            "project_id": project_id,
            "plan_id": plan_id,
            "ready_tasks": ready,
            "blocked_tasks": blocked,
            "in_progress_tasks": in_progress,
            "review_tasks": review,
            "completed_tasks": completed,
        }

    # ------------------------------------------------------------------
    # Stage 7 — Agent Progress Monitoring & Heartbeats
    # ------------------------------------------------------------------

    def report_task_progress(self, task_id: str, request: TaskProgressCreate, human_id: str) -> dict[str, Any]:
        now = self.clock()
        now_text = timestamp(now)
        with self.repository.transaction(immediate=True) as conn:
            task_row = self._require_task(conn, task_id)
            project_id = task_row["project_id"]
            self.core_service._require_agent(conn, project_id, request.agent_id, human_id)

            if request.idempotency_key:
                existing = conn.execute(
                    "SELECT id FROM task_progress_events WHERE task_id = ? AND idempotency_key = ?",
                    (task_id, request.idempotency_key),
                ).fetchone()
                if existing is not None:
                    return self.get_task(task_id, human_id)

            if task_row["assigned_agent_id"] != request.agent_id:
                raise ForbiddenError("only the currently assigned agent may report progress on this task")

            plan_row = self._require_plan(conn, task_row["plan_id"])
            if plan_row["status"] == PlanStatus.PAUSED.value and request.event_kind in {"started", "progress_update"}:
                raise ConflictError("cannot advance task while execution plan is paused")

            cur_status = TaskStatus(task_row["status"])
            next_status = cur_status
            blocker_reason = task_row["blocker_reason"]
            started_at = task_row["started_at"]
            completed_at = task_row["completed_at"]
            failure_count = int(task_row["failure_count"])

            if request.event_kind == "started":
                if cur_status not in {TaskStatus.ASSIGNED.value, TaskStatus.BLOCKED.value, TaskStatus.IN_PROGRESS.value}:
                    raise ConflictError(f"cannot start task in status {cur_status.value!r}")
                next_status = TaskStatus.IN_PROGRESS
                started_at = started_at or now_text
                blocker_reason = None
            elif request.event_kind == "blocker_reported":
                if TaskStatus.BLOCKED not in ALLOWED_TASK_TRANSITIONS[cur_status] and cur_status != TaskStatus.BLOCKED:
                    raise ConflictError(f"cannot block task in status {cur_status.value!r}")
                next_status = TaskStatus.BLOCKED
                blocker_reason = request.blocker_reason or request.summary
            elif request.event_kind == "blocker_cleared":
                if cur_status == TaskStatus.BLOCKED:
                    next_status = TaskStatus.IN_PROGRESS
                    blocker_reason = None
            elif request.event_kind == "failed":
                if TaskStatus.FAILED not in ALLOWED_TASK_TRANSITIONS[cur_status]:
                    raise ConflictError(f"cannot mark task failed from status {cur_status.value!r}")
                next_status = TaskStatus.FAILED
                failure_count += 1
                blocker_reason = request.blocker_reason or request.summary
            elif request.event_kind == "completed":
                if cur_status not in {TaskStatus.REVIEW.value, TaskStatus.IN_PROGRESS.value}:
                    raise ConflictError(f"cannot complete task from status {cur_status.value!r}")
                next_status = TaskStatus.COMPLETED
                completed_at = now_text
                conn.execute(
                    "UPDATE task_assignments SET status = 'completed', ended_at = ? WHERE task_id = ? AND status = 'active'",
                    (now_text, task_id),
                )

            new_lease = (
                timestamp(now + timedelta(seconds=request.lease_seconds))
                if request.lease_seconds
                else (task_row["lease_expires_at"] or timestamp(now + timedelta(seconds=1800)))
            )

            # Merge modified files cleanly into relevant_files if not already present
            relevant_files = json.loads(task_row["relevant_files_json"] or "[]")
            if request.files_modified:
                relevant_files = sorted(set(relevant_files) | set(request.files_modified))

            conn.execute(
                """UPDATE orchestration_tasks
                   SET status = ?, blocker_reason = ?, started_at = ?, completed_at = ?,
                       failure_count = ?, last_heartbeat_at = ?, lease_expires_at = ?,
                       relevant_files_json = ?, updated_at = ?
                   WHERE id = ?""",
                (
                    next_status.value,
                    blocker_reason,
                    started_at,
                    completed_at,
                    failure_count,
                    now_text,
                    new_lease,
                    json.dumps(relevant_files),
                    now_text,
                    task_id,
                ),
            )
            conn.execute("UPDATE agents SET last_seen = ? WHERE id = ?", (now_text, request.agent_id))
            prog_id = new_id("prog")
            conn.execute(
                """INSERT INTO task_progress_events
                   (id, project_id, task_id, agent_id, event_kind, summary, payload_json, idempotency_key, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    prog_id,
                    project_id,
                    task_id,
                    request.agent_id,
                    request.event_kind,
                    request.summary,
                    json.dumps(
                        {
                            "files_modified": request.files_modified,
                            "tests_passed": request.tests_passed,
                            "blocker_reason": request.blocker_reason,
                            "metadata": request.metadata,
                        },
                        sort_keys=True,
                    ),
                    request.idempotency_key,
                    now_text,
                ),
            )
            self._record_event(
                conn,
                project_id,
                f"task.{request.event_kind}",
                {"status": next_status.value, "summary": request.summary},
                now_text,
                plan_id=task_row["plan_id"],
                task_id=task_id,
                agent_id=request.agent_id,
            )
            self._sync_plan_readiness(conn, task_row["plan_id"], now_text)
        return self.get_task(task_id, human_id)

    # ------------------------------------------------------------------
    # Stage 8 — Stalled Task Detection & Safe Recovery
    # ------------------------------------------------------------------

    def get_recovery_recommendations(
        self,
        project_id: str,
        human_id: str,
        *,
        heartbeat_timeout_seconds: int = DEFAULT_HEARTBEAT_STALL_SECONDS,
        review_timeout_seconds: int = DEFAULT_REVIEW_STALL_SECONDS,
        grace_period_seconds: int = DEFAULT_RECONNECT_GRACE_SECONDS,
    ) -> dict[str, Any]:
        now = self.clock()
        now_text = timestamp(now)
        with self.repository.read() as conn:
            self.core_service._require_project_member(conn, project_id, human_id)
            rows = conn.execute(
                """SELECT t.*, a.label AS agent_label, a.last_seen AS agent_last_seen,
                          ac.availability_status AS cap_availability
                   FROM orchestration_tasks t
                   LEFT JOIN agents a ON a.id = t.assigned_agent_id
                   LEFT JOIN agent_capabilities ac ON ac.agent_id = t.assigned_agent_id
                   WHERE t.project_id = ?
                     AND t.status IN ('assigned', 'in_progress', 'blocked', 'review', 'failed')
                   ORDER BY t.priority DESC, t.created_at ASC""",
                (project_id,),
            ).fetchall()

        alerts: list[dict[str, Any]] = []
        for row in rows:
            status_val = row["status"]
            condition: str | None = None
            recommended: str | None = None
            reason = ""
            safe_to_reassign = False

            last_hb_text = row["last_heartbeat_at"] or row["started_at"] or row["updated_at"]
            last_hb = self._parse_ts(last_hb_text)
            elapsed_hb = (now - last_hb).total_seconds() if last_hb else 0.0

            lease_dt = self._parse_ts(row["lease_expires_at"]) if row["lease_expires_at"] else None
            lease_expired = lease_dt is not None and lease_dt <= now

            if row["cap_availability"] in {"unavailable", "offline"} and status_val in {"assigned", "in_progress"}:
                condition = "agent_unavailable"
                recommended = "reassign"
                safe_to_reassign = True
                reason = f"Assigned agent {row['agent_label'] or row['assigned_agent_id']} is marked {row['cap_availability']}."
            elif status_val == TaskStatus.FAILED.value or int(row["failure_count"]) >= 2:
                condition = "task_failed"
                recommended = "reassign" if int(row["failure_count"]) >= 2 else "release_to_ready"
                safe_to_reassign = True
                reason = f"Task recorded {row['failure_count']} failure(s): {row['blocker_reason'] or 'see progress events'}."
            elif status_val == TaskStatus.BLOCKED.value:
                condition = "task_blocked"
                recommended = "notify_agent"
                reason = row["blocker_reason"] or "Task reported unresolved blocker."
            elif lease_expired and status_val in {"assigned", "in_progress"}:
                condition = "lease_expired"
                recommended = "release_to_ready"
                safe_to_reassign = True
                reason = f"Task lease expired at {row['lease_expires_at']} without renewal."
            elif status_val in {"assigned", "in_progress"} and elapsed_hb > (heartbeat_timeout_seconds + grace_period_seconds):
                condition = "agent_stalled"
                recommended = "notify_agent"
                safe_to_reassign = False
                reason = (
                    f"No task heartbeat for {int(elapsed_hb)}s (beyond {heartbeat_timeout_seconds}s + "
                    f"{grace_period_seconds}s reconnect grace period); verify before reassigning."
                )
            elif status_val == TaskStatus.REVIEW.value and elapsed_hb > review_timeout_seconds:
                condition = "stuck_in_review"
                recommended = "notify_agent"
                reason = f"Task has remained in review for {int(elapsed_hb)}s."

            if condition is not None:
                alerts.append(
                    {
                        "task_id": row["id"],
                        "plan_id": row["plan_id"],
                        "title": row["title"],
                        "status": status_val,
                        "assigned_agent_id": row["assigned_agent_id"],
                        "condition": condition,
                        "recommended_action": recommended,
                        "safe_to_reassign": safe_to_reassign,
                        "requires_approval": recommended in {"release_to_ready", "reassign"},
                        "reason": reason,
                        "last_heartbeat_at": last_hb_text,
                        "lease_expires_at": row["lease_expires_at"],
                    }
                )
        return {
            "project_id": project_id,
            "generated_at": now_text,
            "alerts": alerts,
            "policy_note": "Valid active file claims are never silently stolen; destructive recovery requires explicit approval.",
        }

    def execute_recovery_action(
        self,
        task_id: str,
        request: RecoveryActionRequest,
        human_id: str,
    ) -> dict[str, Any]:
        now_text = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as conn:
            task_row = self._require_task(conn, task_id)
            project_id = task_row["project_id"]
            self.core_service._require_project_member(conn, project_id, human_id)

            if request.action == "notify_agent":
                if not task_row["assigned_agent_id"]:
                    raise ConflictError("task has no assigned agent to notify")
                CoreService._create_notice(
                    conn,
                    project_id,
                    task_row["assigned_agent_id"],
                    "task_status_requested",
                    {"task_id": task_id, "reason": request.reason or "Status update requested by coordinator."},
                    now_text,
                )
                self._record_event(
                    conn,
                    project_id,
                    "recovery.status_requested",
                    {"reason": request.reason},
                    now_text,
                    plan_id=task_row["plan_id"],
                    task_id=task_id,
                    agent_id=task_row["assigned_agent_id"],
                )
            elif request.action == "mark_stalled":
                self._record_event(
                    conn,
                    project_id,
                    "recovery.marked_stalled",
                    {"reason": request.reason or "Task flagged as potentially stalled."},
                    now_text,
                    plan_id=task_row["plan_id"],
                    task_id=task_id,
                    agent_id=task_row["assigned_agent_id"],
                )
            else:
                # Destructive recovery (releasing/reassigning assigned work) requires admin or bound approval.
                self.core_service._require_admin(conn, human_id)
                if not request.approval_id:
                    raise ConflictError(
                        f"recovery action {request.action!r} requires an explicit bound approval_id"
                    )
                params = {
                    "task_id": task_id,
                    "action": request.action,
                    **({"target_agent_id": request.target_agent_id} if request.target_agent_id else {}),
                }
                self._consume_approval_in_tx(
                    conn,
                    project_id=project_id,
                    approval_id=request.approval_id,
                    action_type="task.recovery",
                    resource_id=task_id,
                    parameters=params,
                    consumer_human_id=human_id,
                    now_text=now_text,
                )
                previous_agent = task_row["assigned_agent_id"]
                conn.execute(
                    """UPDATE task_assignments SET status = 'revoked', ended_at = ?
                       WHERE task_id = ? AND status = 'active'""",
                    (now_text, task_id),
                )
                if request.action == "release_to_ready":
                    conn.execute(
                        """UPDATE orchestration_tasks
                           SET status = 'ready', assigned_agent_id = NULL, lease_expires_at = NULL,
                               blocker_reason = ?, updated_at = ?
                           WHERE id = ?""",
                        (request.reason or "Recovered back to ready state.", now_text, task_id),
                    )
                else:
                    if not request.target_agent_id:
                        raise ValueError("target_agent_id is required for action='reassign'")
                    agent_exists = conn.execute(
                        "SELECT 1 FROM agents WHERE id = ? AND project_id = ?",
                        (request.target_agent_id, project_id),
                    ).fetchone()
                    if agent_exists is None:
                        raise NotFoundError(f"target agent {request.target_agent_id!r} not in project")
                    lease_exp = timestamp(self.clock() + timedelta(seconds=1800))
                    conn.execute(
                        """UPDATE orchestration_tasks
                           SET status = 'assigned', assigned_agent_id = ?, lease_expires_at = ?,
                               blocker_reason = NULL, updated_at = ?
                           WHERE id = ?""",
                        (request.target_agent_id, lease_exp, now_text, task_id),
                    )
                    conn.execute(
                        """INSERT INTO task_assignments
                           (id, project_id, task_id, agent_id, mode, status, rationale_json, assigned_by, created_at)
                           VALUES (?, ?, ?, ?, 'manual', 'active', ?, ?, ?)""",
                        (
                            new_id("assign"),
                            project_id,
                            task_id,
                            request.target_agent_id,
                            json.dumps({"recovery_reassign_from": previous_agent, "reason": request.reason}),
                            human_id,
                            now_text,
                        ),
                    )
                self._record_event(
                    conn,
                    project_id,
                    f"recovery.{request.action}",
                    {"previous_agent": previous_agent, "target_agent_id": request.target_agent_id, "reason": request.reason},
                    now_text,
                    plan_id=task_row["plan_id"],
                    task_id=task_id,
                    agent_id=request.target_agent_id or previous_agent,
                )
        return self.get_task(task_id, human_id)

    # ------------------------------------------------------------------
    # Stage 9 — Multi-Agent Cross-Language Integration Coordination
    # ------------------------------------------------------------------

    def get_orchestration_risks(
        self,
        project_id: str,
        human_id: str,
        *,
        plan_id: str | None = None,
    ) -> dict[str, Any]:
        now_text = timestamp(self.clock())
        with self.repository.read() as conn:
            self.core_service._require_project_member(conn, project_id, human_id)
            if plan_id is not None:
                self._require_plan(conn, plan_id, project_id=project_id)
            task_query = "SELECT * FROM orchestration_tasks WHERE project_id = ?"
            params: list[Any] = [project_id]
            if plan_id is not None:
                task_query += " AND plan_id = ?"
                params.append(plan_id)
            tasks = [self._task_dict(r) for r in conn.execute(task_query, tuple(params)).fetchall()]
            unread_notices = int(
                conn.execute(
                    """SELECT COUNT(*) FROM notices
                       WHERE project_id = ? AND kind = 'interface_change_detected' AND read_at IS NULL""",
                    (project_id,),
                ).fetchone()[0]
            )

        coord_risks = self.intelligence_service.coordination_risks(project_id, human_id)
        compat = self.analysis_service.get_contract_compatibility(project_id, human_id)
        api_consumers = self.analysis_service.get_api_consumers(project_id, human_id)

        integration_risks: list[dict[str, Any]] = []
        for idx, left in enumerate(tasks):
            if left["status"] in {TaskStatus.COMPLETED.value, TaskStatus.CANCELLED.value}:
                continue
            for right in tasks[idx + 1 :]:
                if right["status"] in {TaskStatus.COMPLETED.value, TaskStatus.CANCELLED.value}:
                    continue
                overlap_files = sorted(
                    rf
                    for rf in left["relevant_files"]
                    if any(_safe_overlap(rf, r2) for r2 in right["relevant_files"])
                )
                if overlap_files:
                    integration_risks.append(
                        {
                            "risk_type": "overlapping_task_files",
                            "severity": "medium",
                            "tasks": [left["id"], right["id"]],
                            "files": overlap_files,
                            "reason": "Active or planned tasks touch overlapping repository paths.",
                        }
                    )

        if compat["summary"].get("breaking_count", 0) > 0:
            integration_risks.append(
                {
                    "risk_type": "cross_language_contract_break",
                    "severity": "high",
                    "breaking_changes": compat["summary"]["breaking_count"],
                    "affected_consumers": compat["summary"].get("affected_consumer_count", 0),
                    "reason": "Detected breaking API/schema changes impact downstream consumers.",
                }
            )
        if unread_notices > 0:
            integration_risks.append(
                {
                    "risk_type": "unread_interface_notices",
                    "severity": "medium",
                    "unread_count": unread_notices,
                    "reason": "Agents have unread interface-change notices requiring acknowledgment before merge.",
                }
            )

        checkpoints = []
        for ep in api_consumers["endpoints"]:
            if ep["consumers"]:
                checkpoints.append(
                    {
                        "endpoint_id": ep["endpoint_id"],
                        "providers": [p["path"] for p in ep["providers"]],
                        "consumers": [c["path"] for c in ep["consumers"]],
                        "affected_tests": [t["path"] for t in ep["affected_tests"]],
                    }
                )

        return {
            "project_id": project_id,
            "plan_id": plan_id,
            "generated_at": now_text,
            "integration_risks": integration_risks,
            "coordination_risks": coord_risks["risks"],
            "risk_breakdown": coord_risks["risk_breakdown"],
            "contract_compatibility": compat["summary"],
            "integration_checkpoints": checkpoints[:50],
        }

    # ------------------------------------------------------------------
    # Stage 10 — Human Approvals & Sandboxed Validation Pipeline
    # ------------------------------------------------------------------

    @staticmethod
    def _insert_approval_row(
        connection: Transaction,
        *,
        project_id: str,
        action_type: str,
        resource_id: str,
        parameters: dict[str, Any],
        risk_level: str,
        requested_by: str | None,
        requested_by_agent_id: str | None,
        expires_at: str,
        now_text: str,
    ) -> str:
        params_json, digest = _canonical_params_hash(parameters)
        approval_id = new_id("appr")
        connection.execute(
            """INSERT INTO approval_requests
               (id, project_id, action_type, resource_id, parameters_json, parameters_sha256,
                risk_level, status, requested_by, requested_by_agent_id, expires_at, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?)""",
            (
                approval_id,
                project_id,
                action_type,
                resource_id,
                params_json,
                digest,
                risk_level,
                requested_by,
                requested_by_agent_id,
                expires_at,
                now_text,
            ),
        )
        return approval_id

    def create_approval_request(self, request: ApprovalCreateRequest, human_id: str) -> dict[str, Any]:
        now = self.clock()
        now_text = timestamp(now)
        expires_at = timestamp(now + timedelta(seconds=request.expires_in_seconds))
        with self.repository.transaction(immediate=True) as conn:
            self.core_service._require_project_member(conn, request.project_id, human_id)
            if request.requested_by_agent_id:
                self.core_service._require_agent(
                    conn, request.project_id, request.requested_by_agent_id, human_id
                )
            approval_id = self._insert_approval_row(
                conn,
                project_id=request.project_id,
                action_type=request.action_type,
                resource_id=request.resource_id,
                parameters=request.parameters,
                risk_level=request.risk_level.value,
                requested_by=human_id,
                requested_by_agent_id=request.requested_by_agent_id,
                expires_at=expires_at,
                now_text=now_text,
            )
            self._record_event(
                conn,
                request.project_id,
                "approval.requested",
                {"approval_id": approval_id, "action_type": request.action_type, "resource_id": request.resource_id},
                now_text,
                agent_id=request.requested_by_agent_id,
            )
            row = conn.execute("SELECT * FROM approval_requests WHERE id = ?", (approval_id,)).fetchone()
        return self._approval_dict(row)

    def list_approvals(self, project_id: str, human_id: str, *, status_filter: str | None = None) -> list[dict[str, Any]]:
        now_text = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as conn:
            self.core_service._require_project_member(conn, project_id, human_id)
            conn.execute(
                """UPDATE approval_requests SET status = 'expired'
                   WHERE project_id = ? AND status IN ('pending', 'approved') AND expires_at <= ?""",
                (project_id, now_text),
            )
            query = "SELECT * FROM approval_requests WHERE project_id = ?"
            params: list[Any] = [project_id]
            if status_filter:
                query += " AND status = ?"
                params.append(status_filter)
            query += " ORDER BY created_at DESC, id DESC LIMIT 100"
            rows = conn.execute(query, tuple(params)).fetchall()
        return [self._approval_dict(r) for r in rows]

    def decide_approval(self, approval_id: str, request: ApprovalDecisionRequest, human_id: str) -> dict[str, Any]:
        now_text = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as conn:
            self.core_service._require_admin(conn, human_id)
            row = conn.execute("SELECT * FROM approval_requests WHERE id = ?", (approval_id,)).fetchone()
            if row is None:
                raise NotFoundError(f"approval request {approval_id!r} does not exist")
            self.core_service._require_project_member(conn, row["project_id"], human_id)
            if row["expires_at"] <= now_text:
                conn.execute("UPDATE approval_requests SET status = 'expired' WHERE id = ?", (approval_id,))
                raise ConflictError("approval request has expired")
            if row["status"] != ApprovalStatus.PENDING.value:
                raise ConflictError(f"approval request is already {row['status']!r} and cannot be re-decided")
            new_status = ApprovalStatus.APPROVED.value if request.approved else ApprovalStatus.REJECTED.value
            conn.execute(
                """UPDATE approval_requests
                   SET status = ?, decided_by = ?, decision_note = ?, decided_at = ?
                   WHERE id = ? AND status = 'pending'""",
                (new_status, human_id, request.note, now_text, approval_id),
            )
            self._record_event(
                conn,
                row["project_id"],
                f"approval.{new_status}",
                {"approval_id": approval_id, "action_type": row["action_type"], "resource_id": row["resource_id"]},
                now_text,
            )
            updated = conn.execute("SELECT * FROM approval_requests WHERE id = ?", (approval_id,)).fetchone()
        return self._approval_dict(updated)

    def _consume_approval_in_tx(
        self,
        conn: Transaction,
        *,
        project_id: str,
        approval_id: str,
        action_type: str,
        resource_id: str,
        parameters: dict[str, Any],
        consumer_human_id: str,
        now_text: str,
        subset_match: bool = False,
    ) -> None:
        row = conn.execute("SELECT * FROM approval_requests WHERE id = ?", (approval_id,)).fetchone()
        if row is None or row["project_id"] != project_id:
            raise NotFoundError(f"approval {approval_id!r} does not exist in project {project_id!r}")
        if row["status"] != ApprovalStatus.APPROVED.value:
            raise ConflictError(
                f"approval {approval_id!r} is in status {row['status']!r}, expected 'approved'"
            )
        if row["expires_at"] <= now_text:
            conn.execute("UPDATE approval_requests SET status = 'expired' WHERE id = ?", (approval_id,))
            raise ConflictError(f"approval {approval_id!r} has expired")
        if row["action_type"] != action_type or row["resource_id"] != resource_id:
            raise ForbiddenError(
                "approval is bound to a different action_type or resource_id"
            )
        stored_params = json.loads(row["parameters_json"] or "{}")
        if subset_match:
            if not all(stored_params.get(k) == v for k, v in parameters.items()):
                raise ForbiddenError("approval parameters do not match requested action")
        else:
            _, digest = _canonical_params_hash(parameters)
            if row["parameters_sha256"] != digest:
                raise ForbiddenError("approval parameters digest does not match requested operation")

        updated = conn.execute(
            """UPDATE approval_requests SET status = 'consumed', consumed_at = ?
               WHERE id = ? AND status = 'approved'""",
            (now_text, approval_id),
        )
        if updated.rowcount != 1:
            raise ConflictError("approval was already consumed concurrently")
        self._record_event(
            conn,
            project_id,
            "approval.consumed",
            {"approval_id": approval_id, "action_type": action_type, "resource_id": resource_id, "consumed_by": consumer_human_id},
            now_text,
        )

    def run_task_validation(
        self,
        task_id: str,
        request: ValidationRunRequest,
        human_id: str,
        *,
        checkout_root: Path | None = None,
        profiles: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        now_text = timestamp(self.clock())
        with self.repository.read() as conn:
            task_row = self._require_task(conn, task_id)
            project_id = task_row["project_id"]
            self.core_service._require_project_member(conn, project_id, human_id)
            if request.agent_id:
                self.core_service._require_agent(conn, project_id, request.agent_id, human_id)
            relevant_files = json.loads(task_row["relevant_files_json"] or "[]")
            active_claims = conn.execute(
                """SELECT c.id, c.agent_id, cp.path
                   FROM claims c JOIN claim_paths cp ON cp.claim_id = c.id
                   WHERE c.project_id = ? AND c.status = 'active' AND c.lease_expires_at > ?""",
                (project_id, now_text),
            ).fetchall()

        root = checkout_root
        if root is None:
            try:
                root = repository_checkout_path(project_id)
            except (ValueError, RuntimeError):
                root = None

        missing_files: list[str] = []
        if root is not None and root.is_dir():
            for rel in relevant_files:
                candidate = (root / rel).resolve()
                try:
                    candidate.relative_to(root.resolve())
                except ValueError:
                    missing_files.append(rel)
                    continue
                if not candidate.exists():
                    missing_files.append(rel)

        held_by_agent = {
            cl["path"] for cl in active_claims if request.agent_id and cl["agent_id"] == request.agent_id
        }
        runs: list[dict[str, Any]] = []
        all_passed = not missing_files

        for cmd_name in request.command_names:
            if root is None:
                res = {
                    "command_name": cmd_name,
                    "status": "blocked",
                    "exit_code": None,
                    "duration_ms": 0.0,
                    "output_excerpt": "AGENTVCS_REPOSITORIES_ROOT / checkout directory is not configured.",
                }
            else:
                res = run_allowlisted_validation(cmd_name, root, profiles=profiles)
            if res["status"] != "passed":
                all_passed = False
            runs.append(res)

        with self.repository.transaction(immediate=True) as conn:
            for res in runs:
                run_id = new_id("val")
                checks_meta = {
                    "missing_files": missing_files,
                    "held_claimed_paths": sorted(held_by_agent),
                }
                conn.execute(
                    """INSERT INTO validation_runs
                       (id, project_id, task_id, agent_id, command_name, status, exit_code,
                        duration_ms, output_excerpt, checks_json, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        run_id,
                        project_id,
                        task_id,
                        request.agent_id,
                        res["command_name"],
                        res["status"],
                        res["exit_code"],
                        res["duration_ms"],
                        res["output_excerpt"],
                        json.dumps(checks_meta),
                        now_text,
                    ),
                )
            if request.agent_id and runs:
                violations = sum(1 for r in runs if r["status"] != "passed")
                CoreService._append_event(
                    conn,
                    project_id,
                    "verification.recorded",
                    request.agent_id,
                    None,
                    {
                        "outcome": "passed" if all_passed else "failed",
                        "task_id": task_id,
                        "commands": [r["command_name"] for r in runs],
                        "violation_count": violations,
                    },
                    now_text,
                )
            self._record_event(
                conn,
                project_id,
                "validation.completed",
                {
                    "passed": all_passed,
                    "commands": [r["command_name"] for r in runs],
                    "missing_files": missing_files,
                },
                now_text,
                plan_id=task_row["plan_id"],
                task_id=task_id,
                agent_id=request.agent_id,
            )
        return {
            "task_id": task_id,
            "passed": all_passed,
            "missing_files": missing_files,
            "held_claimed_paths": sorted(held_by_agent),
            "runs": runs,
        }

    def submit_task_for_review(
        self,
        task_id: str,
        request: TaskReviewSubmitRequest,
        human_id: str,
        *,
        checkout_root: Path | None = None,
        profiles: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        with self.repository.read() as conn:
            task_row = self._require_task(conn, task_id)
            project_id = task_row["project_id"]
            self.core_service._require_agent(conn, project_id, request.agent_id, human_id)
            if task_row["assigned_agent_id"] != request.agent_id:
                raise ForbiddenError("only the assigned agent can submit this task for review")
            if task_row["status"] not in {TaskStatus.IN_PROGRESS.value, TaskStatus.ASSIGNED.value}:
                raise ConflictError(f"cannot submit task in status {task_row['status']!r}")

        validation_report: dict[str, Any] | None = None
        validation_ok = True
        if request.validation_commands:
            validation_report = self.run_task_validation(
                task_id,
                ValidationRunRequest(agent_id=request.agent_id, command_names=request.validation_commands),
                human_id,
                checkout_root=checkout_root,
                profiles=profiles,
            )
            validation_ok = validation_report["passed"]

        now_text = timestamp(self.clock())
        new_status = TaskStatus.REVIEW if validation_ok else TaskStatus.FAILED
        with self.repository.transaction(immediate=True) as conn:
            task_row = self._require_task(conn, task_id)
            failure_count = int(task_row["failure_count"]) + (0 if validation_ok else 1)
            conn.execute(
                """UPDATE orchestration_tasks
                   SET status = ?, failure_count = ?, last_heartbeat_at = ?, updated_at = ?,
                       blocker_reason = ?
                   WHERE id = ?""",
                (
                    new_status.value,
                    failure_count,
                    now_text,
                    now_text,
                    None if validation_ok else "Validation pipeline checks failed.",
                    task_id,
                ),
            )
            conn.execute(
                """INSERT INTO task_progress_events
                   (id, project_id, task_id, agent_id, event_kind, summary, payload_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    new_id("prog"),
                    project_id,
                    task_id,
                    request.agent_id,
                    "submitted_for_review" if validation_ok else "failed",
                    request.summary,
                    json.dumps({"validation_report": validation_report}, sort_keys=True),
                    now_text,
                ),
            )
            self._record_event(
                conn,
                project_id,
                "task.submitted_for_review" if validation_ok else "task.validation_failed",
                {"passed": validation_ok, "summary": request.summary},
                now_text,
                plan_id=task_row["plan_id"],
                task_id=task_id,
                agent_id=request.agent_id,
            )
        task_data = self.get_task(task_id, human_id)
        if validation_report is not None:
            task_data["latest_validation"] = validation_report
        return task_data

    def decide_task_review(
        self,
        task_id: str,
        request: TaskReviewDecisionRequest,
        human_id: str,
    ) -> dict[str, Any]:
        now_text = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as conn:
            task_row = self._require_task(conn, task_id)
            project_id = task_row["project_id"]
            self.core_service._require_project_member(conn, project_id, human_id)
            if task_row["status"] != TaskStatus.REVIEW.value:
                raise ConflictError(f"task {task_id!r} is in state {task_row['status']!r}, expected 'review'")
            if request.approved:
                conn.execute(
                    """UPDATE orchestration_tasks
                       SET status = 'completed', completed_at = ?, updated_at = ?
                       WHERE id = ?""",
                    (now_text, now_text, task_id),
                )
                conn.execute(
                    """UPDATE task_assignments SET status = 'completed', ended_at = ?
                       WHERE task_id = ? AND status = 'active'""",
                    (now_text, task_id),
                )
            else:
                conn.execute(
                    """UPDATE orchestration_tasks
                       SET status = 'in_progress', blocker_reason = ?, updated_at = ?
                       WHERE id = ?""",
                    (request.note or "Rework requested during review.", now_text, task_id),
                )
            self._record_event(
                conn,
                project_id,
                "task.completed" if request.approved else "task.rework_requested",
                {"approved": request.approved, "note": request.note, "reviewer": human_id},
                now_text,
                plan_id=task_row["plan_id"],
                task_id=task_id,
                agent_id=task_row["assigned_agent_id"],
            )
            self._sync_plan_readiness(conn, task_row["plan_id"], now_text)
        return self.get_task(task_id, human_id)
