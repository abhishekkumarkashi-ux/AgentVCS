"""Project-scoped REST endpoints for Phase 11 autonomous orchestration."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from server.api.routes import current_human, raise_http_error, require_admin
from server.orchestration.schemas import (
    AgentCapabilityUpsert,
    ApprovalCreateRequest,
    ApprovalDecisionRequest,
    ExecutionPlanCreate,
    RecoveryActionRequest,
    TaskAssignRequest,
    TaskAssignmentDecisionRequest,
    TaskProgressCreate,
    TaskReviewDecisionRequest,
    TaskReviewSubmitRequest,
    ValidationRunRequest,
)
from server.orchestration.service import (
    DEFAULT_HEARTBEAT_STALL_SECONDS,
    DEFAULT_RECONNECT_GRACE_SECONDS,
    DEFAULT_REVIEW_STALL_SECONDS,
    OrchestrationService,
)
from server.services.core import AgentVCSError

orchestration_router = APIRouter(prefix="/orchestration", tags=["orchestration"])


def get_orchestration_service(request: Request) -> OrchestrationService:
    return request.app.state.orchestration_service


class PlanActivateRequest(BaseModel):
    approval_id: str | None = Field(default=None, max_length=200)


@orchestration_router.post("/plans", status_code=status.HTTP_201_CREATED)
def create_plan_route(
    body: ExecutionPlanCreate,
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return service.create_execution_plan(body, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@orchestration_router.get("/plans")
def list_plans_route(
    project_id: str = Query(min_length=1, max_length=200),
    limit: int = Query(default=50, ge=1, le=200),
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> list[dict]:
    try:
        return service.list_execution_plans(project_id, human["id"], limit=limit)
    except AgentVCSError as error:
        raise_http_error(error)


@orchestration_router.get("/plans/{plan_id}")
def get_plan_route(
    plan_id: str,
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return service.get_execution_plan(plan_id, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@orchestration_router.get("/plans/{plan_id}/preview")
def preview_plan_route(
    plan_id: str,
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return service.preview_execution_plan(plan_id, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@orchestration_router.post("/plans/{plan_id}/activate")
def activate_plan_route(
    plan_id: str,
    body: PlanActivateRequest | None = None,
    service: OrchestrationService = Depends(get_orchestration_service),
    admin: dict = Depends(require_admin),
) -> dict:
    try:
        approval_id = body.approval_id if body is not None else None
        return service.activate_execution_plan(plan_id, admin["id"], approval_id=approval_id)
    except AgentVCSError as error:
        raise_http_error(error)


@orchestration_router.post("/plans/{plan_id}/pause")
def pause_plan_route(
    plan_id: str,
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return service.pause_execution_plan(plan_id, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@orchestration_router.post("/plans/{plan_id}/resume")
def resume_plan_route(
    plan_id: str,
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return service.resume_execution_plan(plan_id, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@orchestration_router.post("/plans/{plan_id}/cancel")
def cancel_plan_route(
    plan_id: str,
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return service.cancel_execution_plan(plan_id, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@orchestration_router.get("/tasks/ready")
def ready_tasks_route(
    project_id: str = Query(min_length=1, max_length=200),
    plan_id: str | None = Query(default=None, max_length=200),
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return service.get_ready_tasks(project_id, human["id"], plan_id=plan_id)
    except AgentVCSError as error:
        raise_http_error(error)


@orchestration_router.get("/tasks/{task_id}")
def get_task_route(
    task_id: str,
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return service.get_task(task_id, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@orchestration_router.get("/tasks/{task_id}/recommend")
def recommend_assignment_route(
    task_id: str,
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return service.recommend_task_assignment(task_id, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@orchestration_router.post("/tasks/{task_id}/assign")
def assign_task_route(
    task_id: str,
    body: TaskAssignRequest,
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return service.assign_task(task_id, body, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@orchestration_router.post("/tasks/{task_id}/reject")
def reject_assignment_route(
    task_id: str,
    body: TaskAssignmentDecisionRequest,
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return service.reject_task_assignment(task_id, body, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@orchestration_router.post("/tasks/{task_id}/progress")
def report_progress_route(
    task_id: str,
    body: TaskProgressCreate,
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return service.report_task_progress(task_id, body, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@orchestration_router.post("/tasks/{task_id}/validate")
def validate_task_route(
    task_id: str,
    body: ValidationRunRequest,
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return service.run_task_validation(task_id, body, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@orchestration_router.post("/tasks/{task_id}/submit-review")
def submit_review_route(
    task_id: str,
    body: TaskReviewSubmitRequest,
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return service.submit_task_for_review(task_id, body, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@orchestration_router.post("/tasks/{task_id}/review")
def decide_review_route(
    task_id: str,
    body: TaskReviewDecisionRequest,
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return service.decide_task_review(task_id, body, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@orchestration_router.get("/capabilities")
def list_capabilities_route(
    project_id: str = Query(min_length=1, max_length=200),
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> list[dict]:
    try:
        return service.list_agent_capabilities(project_id, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@orchestration_router.put("/agents/{agent_id}/capabilities")
def upsert_capabilities_route(
    agent_id: str,
    body: AgentCapabilityUpsert,
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return service.upsert_agent_capabilities(agent_id, body, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@orchestration_router.get("/agents/{agent_id}/capabilities")
def get_capabilities_route(
    agent_id: str,
    project_id: str = Query(min_length=1, max_length=200),
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return service.get_agent_capability_profile(project_id, agent_id, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@orchestration_router.get("/recovery")
def recovery_recommendations_route(
    project_id: str = Query(min_length=1, max_length=200),
    heartbeat_timeout_seconds: int = Query(default=DEFAULT_HEARTBEAT_STALL_SECONDS, ge=10, le=86400),
    review_timeout_seconds: int = Query(default=DEFAULT_REVIEW_STALL_SECONDS, ge=10, le=86400),
    grace_period_seconds: int = Query(default=DEFAULT_RECONNECT_GRACE_SECONDS, ge=0, le=3600),
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return service.get_recovery_recommendations(
            project_id,
            human["id"],
            heartbeat_timeout_seconds=heartbeat_timeout_seconds,
            review_timeout_seconds=review_timeout_seconds,
            grace_period_seconds=grace_period_seconds,
        )
    except AgentVCSError as error:
        raise_http_error(error)


@orchestration_router.post("/tasks/{task_id}/recover")
def execute_recovery_route(
    task_id: str,
    body: RecoveryActionRequest,
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return service.execute_recovery_action(task_id, body, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@orchestration_router.get("/risks")
def orchestration_risks_route(
    project_id: str = Query(min_length=1, max_length=200),
    plan_id: str | None = Query(default=None, max_length=200),
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return service.get_orchestration_risks(project_id, human["id"], plan_id=plan_id)
    except AgentVCSError as error:
        raise_http_error(error)


@orchestration_router.post("/approvals", status_code=status.HTTP_201_CREATED)
def create_approval_route(
    body: ApprovalCreateRequest,
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return service.create_approval_request(body, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@orchestration_router.get("/approvals")
def list_approvals_route(
    project_id: str = Query(min_length=1, max_length=200),
    status_filter: str | None = Query(default=None, alias="status", max_length=40),
    service: OrchestrationService = Depends(get_orchestration_service),
    human: dict = Depends(current_human),
) -> list[dict]:
    try:
        return service.list_approvals(project_id, human["id"], status_filter=status_filter)
    except AgentVCSError as error:
        raise_http_error(error)


@orchestration_router.post("/approvals/{approval_id}/decide")
def decide_approval_route(
    approval_id: str,
    body: ApprovalDecisionRequest,
    service: OrchestrationService = Depends(get_orchestration_service),
    admin: dict = Depends(require_admin),
) -> dict:
    try:
        return service.decide_approval(approval_id, body, admin["id"])
    except AgentVCSError as error:
        raise_http_error(error)
