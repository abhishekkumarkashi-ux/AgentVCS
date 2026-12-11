"""Deterministic, cycle-checked goal decomposition and wave planning engine."""

from __future__ import annotations

from collections import deque
from typing import Any

from server.orchestration.schemas import (
    DependencyKind,
    MAX_PLAN_TASKS,
    OrchestrationRiskLevel,
    TaskComplexity,
    TaskDraftSpec,
)


def validate_task_dag(tasks: list[TaskDraftSpec]) -> dict[str, list[str]]:
    """Validate unique task keys, dependency references, and cycle freedom via Kahn's sort."""
    if not tasks:
        raise ValueError("execution plan must contain at least one task")
    if len(tasks) > MAX_PLAN_TASKS:
        raise ValueError(f"execution plan exceeds maximum of {MAX_PLAN_TASKS} tasks")

    by_key: dict[str, TaskDraftSpec] = {}
    for task in tasks:
        if task.key in by_key:
            raise ValueError(f"duplicate task key in plan: {task.key!r}")
        by_key[task.key] = task

    dependents: dict[str, list[str]] = {task.key: [] for task in tasks}
    in_degree: dict[str, int] = {task.key: 0 for task in tasks}

    for task in tasks:
        if task.parent_key is not None:
            if task.parent_key == task.key:
                raise ValueError(f"task {task.key!r} cannot be its own parent")
            if task.parent_key not in by_key:
                raise ValueError(f"task {task.key!r} references unknown parent {task.parent_key!r}")
        seen_deps: set[str] = set()
        for dep in task.depends_on:
            if dep == task.key:
                raise ValueError(f"task {task.key!r} cannot depend on itself")
            if dep not in by_key:
                raise ValueError(f"task {task.key!r} depends on unknown task {dep!r}")
            if dep in seen_deps:
                raise ValueError(f"task {task.key!r} lists duplicate dependency {dep!r}")
            seen_deps.add(dep)
            dependents[dep].append(task.key)
            in_degree[task.key] += 1

    queue = deque(sorted(k for k, deg in in_degree.items() if deg == 0))
    visited = 0
    while queue:
        current = queue.popleft()
        visited += 1
        for nxt in sorted(dependents[current]):
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                queue.append(nxt)

    if visited != len(tasks):
        cyclic = sorted(k for k, deg in in_degree.items() if deg > 0)
        raise ValueError(f"dependency cycle detected involving tasks: {', '.join(cyclic)}")
    return dependents


def compute_parallel_waves(tasks: list[dict[str, Any]], deps: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Group tasks into topological execution waves with priority ordering inside each wave."""
    by_id = {t["id"]: t for t in tasks}
    in_degree: dict[str, int] = {t["id"]: 0 for t in tasks}
    downstream: dict[str, list[str]] = {t["id"]: [] for t in tasks}
    for edge in deps:
        tid = edge["task_id"]
        up = edge["depends_on_task_id"]
        if tid in by_id and up in by_id:
            in_degree[tid] += 1
            downstream[up].append(tid)

    current_wave = sorted(
        (tid for tid, deg in in_degree.items() if deg == 0),
        key=lambda tid: (-int(by_id[tid]["priority"]), by_id[tid]["title"], tid),
    )
    waves: list[list[dict[str, Any]]] = []
    seen = 0
    while current_wave:
        waves.append([by_id[tid] for tid in current_wave])
        seen += len(current_wave)
        next_candidates: list[str] = []
        for tid in current_wave:
            for child in downstream[tid]:
                in_degree[child] -= 1
                if in_degree[child] == 0:
                    next_candidates.append(child)
        current_wave = sorted(
            next_candidates,
            key=lambda tid: (-int(by_id[tid]["priority"]), by_id[tid]["title"], tid),
        )
    if seen != len(tasks):
        raise ValueError("cannot compute execution waves for a cyclic task graph")
    return waves


def _select_matching_files(known_files: list[str], markers: tuple[str, ...], *, exclude_tests: bool = True) -> list[str]:
    matches: list[str] = []
    for path in sorted(known_files):
        lower = path.lower()
        if exclude_tests and ("/tests/" in lower or lower.startswith("tests/") or ".test." in lower or "test_" in lower):
            continue
        if any(marker in lower for marker in markers):
            matches.append(path)
    return matches[:12]


def decompose_goal(
    goal: str,
    *,
    known_files: list[str] | None = None,
    custom_tasks: list[TaskDraftSpec] | None = None,
) -> list[TaskDraftSpec]:
    """Convert a high-level goal into a deterministic, cycle-free task graph."""
    if custom_tasks is not None:
        validate_task_dag(custom_tasks)
        return custom_tasks

    goal_clean = goal.strip()
    if not goal_clean:
        raise ValueError("goal must not be empty")
    lower = goal_clean.lower()
    files = sorted(known_files or [])

    want_db = any(w in lower for w in ("database", "schema", "model", "migration", "sqlite", "postgres", "auth", "task", "priority"))
    want_backend = any(w in lower for w in ("backend", "api", "endpoint", "auth", "login", "server", "route", "service", "feature", "priority", "task"))
    want_frontend = any(w in lower for w in ("frontend", "ui", "page", "react", "component", "dashboard", "login", "interface", "priority"))
    want_tests = True
    want_security = any(w in lower for w in ("auth", "login", "security", "token", "permission"))
    want_docs = any(w in lower for w in ("doc", "readme", "guide", "feature"))
    want_devops = any(w in lower for w in ("docker", "deploy", "ci", "pipeline"))

    if not any((want_db, want_backend, want_frontend, want_devops)):
        want_backend = True

    specs: list[TaskDraftSpec] = []
    contract_upstream: str | None = None

    if want_db:
        db_files = _select_matching_files(files, ("database", "repository", "schemas", "models", "migration"))
        specs.append(
            TaskDraftSpec(
                key="data_models",
                title="Design data models and persistence layer",
                description=f"Define or update database schema, persistence helpers, and validation models for: {goal_clean}",
                acceptance_criteria=[
                    "Schema migrations or data models preserve backward compatibility",
                    "Validation schemas enforce required bounds and defaults",
                ],
                required_capabilities=["database", "python_backend"],
                relevant_files=db_files,
                priority=90,
                estimated_complexity=TaskComplexity.MEDIUM,
                risk_level=OrchestrationRiskLevel.HIGH if "auth" in lower else OrchestrationRiskLevel.MEDIUM,
            )
        )
        contract_upstream = "data_models"

    if want_backend:
        be_files = _select_matching_files(files, ("routes", "api", "auth", "app.py", "service"))
        be_deps = ["data_models"] if want_db else []
        specs.append(
            TaskDraftSpec(
                key="backend_api",
                title="Implement backend API and interface contracts",
                description=f"Implement backend routes, business logic, and OpenAPI/response contracts for: {goal_clean}",
                acceptance_criteria=[
                    "REST endpoints enforce auth and input validation",
                    "Interface changes are declared and OpenAPI schema stays consistent",
                ],
                required_capabilities=["python_backend"],
                relevant_files=be_files,
                depends_on=be_deps,
                dependency_kind=DependencyKind.COMPLETION,
                priority=85,
                estimated_complexity=TaskComplexity.HIGH,
                risk_level=OrchestrationRiskLevel.HIGH if "auth" in lower else OrchestrationRiskLevel.MEDIUM,
            )
        )
        contract_upstream = "backend_api"

    if want_frontend:
        type_files = _select_matching_files(files, ("types/", "openapi"))
        if type_files:
            specs.append(
                TaskDraftSpec(
                    key="frontend_types",
                    title="Define frontend TypeScript types and UI contract shapes",
                    description=f"Prepare TypeScript interfaces and UI helpers in parallel before wiring API calls for: {goal_clean}",
                    acceptance_criteria=[
                        "TypeScript types match agreed API schema shapes",
                        "Components handle optional and fallback fields safely",
                    ],
                    required_capabilities=["js_ts", "react_frontend"],
                    relevant_files=type_files,
                    depends_on=[],
                    priority=75,
                    estimated_complexity=TaskComplexity.LOW,
                    risk_level=OrchestrationRiskLevel.LOW,
                )
            )
        fe_files = _select_matching_files(files, ("frontend/src/api", "frontend/src/components", "frontend/src/app"))
        fe_deps = []
        if want_backend:
            fe_deps.append("backend_api")
        if any(s.key == "frontend_types" for s in specs):
            fe_deps.append("frontend_types")
        specs.append(
            TaskDraftSpec(
                key="frontend_ui",
                title="Build frontend UI and integrate backend API",
                description=f"Implement frontend components, API client calls, and error handling for: {goal_clean}",
                acceptance_criteria=[
                    "Frontend client calls match backend endpoint routes and schemas",
                    "Production Vite/frontend build completes with zero errors",
                ],
                required_capabilities=["react_frontend", "js_ts"],
                relevant_files=fe_files,
                depends_on=fe_deps,
                dependency_kind=DependencyKind.CONTRACT if want_backend else DependencyKind.COMPLETION,
                priority=80,
                estimated_complexity=TaskComplexity.MEDIUM,
                risk_level=OrchestrationRiskLevel.MEDIUM,
            )
        )

    integration_deps: list[str] = []
    if want_backend:
        integration_deps.append("backend_api")
    elif contract_upstream:
        integration_deps.append(contract_upstream)
    if want_frontend:
        integration_deps.append("frontend_ui")

    if want_security:
        sec_files = _select_matching_files(files, ("auth", "security", "routes"))
        specs.append(
            TaskDraftSpec(
                key="security_review",
                title="Verify authentication, isolation, and input security controls",
                description=f"Audit authorization checks, token handling, and error responses for: {goal_clean}",
                acceptance_criteria=[
                    "Unauthorized callers receive 401/403",
                    "No tokens or secrets are exposed in responses or logs",
                ],
                required_capabilities=["security_review"],
                relevant_files=sec_files,
                depends_on=list(integration_deps),
                dependency_kind=DependencyKind.INTEGRATION,
                priority=70,
                estimated_complexity=TaskComplexity.MEDIUM,
                risk_level=OrchestrationRiskLevel.HIGH,
            )
        )
        integration_deps = ["security_review"]

    if want_tests:
        test_files = [p for p in files if "/tests/" in p.lower() or p.lower().startswith("tests/") or ".test." in p.lower()][:12]
        specs.append(
            TaskDraftSpec(
                key="integration_tests",
                title="Add and execute automated integration and regression tests",
                description=f"Write and run backend, frontend, and end-to-end tests validating: {goal_clean}",
                acceptance_criteria=[
                    "Unit and integration tests pass",
                    "No regressions in existing test suite",
                ],
                required_capabilities=["testing_qa"],
                relevant_files=test_files,
                depends_on=list(integration_deps),
                dependency_kind=DependencyKind.INTEGRATION,
                priority=65,
                estimated_complexity=TaskComplexity.MEDIUM,
                risk_level=OrchestrationRiskLevel.MEDIUM,
            )
        )

    if want_devops:
        ops_files = _select_matching_files(files, ("dockerfile", "compose", ".github", "pyproject"))
        specs.append(
            TaskDraftSpec(
                key="deployment_checks",
                title="Validate container build and deployment readiness",
                description=f"Verify configuration, packaging, and Docker build readiness for: {goal_clean}",
                acceptance_criteria=[
                    "Configuration validation passes without secrets in repo",
                ],
                required_capabilities=["devops"],
                relevant_files=ops_files,
                depends_on=["integration_tests"] if want_tests else list(integration_deps),
                dependency_kind=DependencyKind.INTEGRATION,
                priority=55,
                estimated_complexity=TaskComplexity.LOW,
                risk_level=OrchestrationRiskLevel.MEDIUM,
            )
        )

    if want_docs:
        doc_files = _select_matching_files(files, ("readme", "docs/"))
        specs.append(
            TaskDraftSpec(
                key="documentation",
                title="Update architecture and usage documentation",
                description=f"Document APIs, workflows, and verification commands for: {goal_clean}",
                acceptance_criteria=["Documentation matches actual verified implementation"],
                required_capabilities=["documentation"],
                relevant_files=doc_files,
                depends_on=[],
                priority=40,
                estimated_complexity=TaskComplexity.LOW,
                risk_level=OrchestrationRiskLevel.LOW,
            )
        )

    validate_task_dag(specs)
    return specs
