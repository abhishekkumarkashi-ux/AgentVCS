"""Pydantic schemas and enums for Phase 11 autonomous orchestration."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from server.services.paths import normalize_path

MAX_PLAN_TASKS = 50


class TaskStatus(StrEnum):
    PROPOSED = "proposed"
    READY = "ready"
    ASSIGNED = "assigned"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    REVIEW = "review"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class PlanStatus(StrEnum):
    DRAFT = "draft"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class CapabilityAvailability(StrEnum):
    AVAILABLE = "available"
    BUSY = "busy"
    UNAVAILABLE = "unavailable"
    OFFLINE = "offline"


class TaskComplexity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class OrchestrationRiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class DependencyKind(StrEnum):
    COMPLETION = "completion"
    CONTRACT = "contract"
    INTEGRATION = "integration"


class AssignmentMode(StrEnum):
    RECOMMENDED = "recommended"
    MANUAL = "manual"
    AUTO_APPROVED = "auto_approved"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CONSUMED = "consumed"


ALLOWED_TASK_TRANSITIONS: dict[TaskStatus, set[TaskStatus]] = {
    TaskStatus.PROPOSED: {TaskStatus.READY, TaskStatus.BLOCKED, TaskStatus.CANCELLED},
    TaskStatus.READY: {TaskStatus.ASSIGNED, TaskStatus.BLOCKED, TaskStatus.CANCELLED},
    TaskStatus.ASSIGNED: {
        TaskStatus.IN_PROGRESS,
        TaskStatus.READY,
        TaskStatus.BLOCKED,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
    },
    TaskStatus.IN_PROGRESS: {
        TaskStatus.REVIEW,
        TaskStatus.BLOCKED,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
        TaskStatus.READY,
    },
    TaskStatus.BLOCKED: {
        TaskStatus.READY,
        TaskStatus.IN_PROGRESS,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
    },
    TaskStatus.REVIEW: {
        TaskStatus.COMPLETED,
        TaskStatus.IN_PROGRESS,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
    },
    TaskStatus.FAILED: {TaskStatus.READY, TaskStatus.CANCELLED},
    TaskStatus.COMPLETED: set(),
    TaskStatus.CANCELLED: set(),
}


def _normalize_task_files(paths: list[str]) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in paths:
        norm = normalize_path(raw)
        if norm not in seen:
            seen.add(norm)
            cleaned.append(norm)
    return cleaned


class TaskDraftSpec(BaseModel):
    key: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_.-]+$")
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=4000)
    acceptance_criteria: list[str] = Field(default_factory=list, max_length=25)
    required_capabilities: list[str] = Field(default_factory=list, max_length=20)
    relevant_files: list[str] = Field(default_factory=list, max_length=100)
    depends_on: list[str] = Field(default_factory=list, max_length=25)
    dependency_kind: DependencyKind = DependencyKind.COMPLETION
    parent_key: str | None = Field(default=None, max_length=80)
    priority: int = Field(default=50, ge=1, le=100)
    estimated_complexity: TaskComplexity = TaskComplexity.MEDIUM
    risk_level: OrchestrationRiskLevel = OrchestrationRiskLevel.MEDIUM
    lease_seconds: int = Field(default=1800, ge=60, le=604800)

    @field_validator("relevant_files")
    @classmethod
    def validate_files(cls, value: list[str]) -> list[str]:
        return _normalize_task_files(value)

    @field_validator("required_capabilities")
    @classmethod
    def validate_caps(cls, value: list[str]) -> list[str]:
        return sorted({item.strip().lower().replace(" ", "_") for item in value if item.strip()})


class ExecutionPlanCreate(BaseModel):
    project_id: str = Field(min_length=1, max_length=200)
    title: str | None = Field(default=None, min_length=1, max_length=200)
    goal: str = Field(min_length=3, max_length=4000)
    tasks: list[TaskDraftSpec] | None = Field(default=None, max_length=MAX_PLAN_TASKS)
    request_approval: bool = True
    config: dict[str, Any] = Field(default_factory=dict)


class AgentCapabilityUpsert(BaseModel):
    project_id: str = Field(min_length=1, max_length=200)
    declared_skills: list[str] = Field(default_factory=list, max_length=25)
    max_concurrent_tasks: int = Field(default=2, ge=1, le=20)
    availability_status: CapabilityAvailability = CapabilityAvailability.AVAILABLE
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("declared_skills")
    @classmethod
    def normalize_skills(cls, value: list[str]) -> list[str]:
        return sorted({item.strip().lower().replace(" ", "_") for item in value if item.strip()})


class TaskAssignRequest(BaseModel):
    agent_id: str = Field(min_length=1, max_length=200)
    mode: AssignmentMode = AssignmentMode.MANUAL
    lease_seconds: int = Field(default=1800, ge=60, le=604800)
    approval_id: str | None = Field(default=None, max_length=200)
    reason: str = Field(default="", max_length=1000)


class TaskAssignmentDecisionRequest(BaseModel):
    agent_id: str = Field(min_length=1, max_length=200)
    reason: str = Field(default="", max_length=1000)


class TaskProgressCreate(BaseModel):
    agent_id: str = Field(min_length=1, max_length=200)
    event_kind: Literal[
        "started",
        "progress_update",
        "files_modified",
        "claim_acquired",
        "blocker_reported",
        "blocker_cleared",
        "tests_executed",
        "submitted_for_review",
        "completed",
        "failed",
        "heartbeat",
    ]
    summary: str = Field(min_length=1, max_length=2000)
    files_modified: list[str] = Field(default_factory=list, max_length=100)
    tests_passed: bool | None = None
    blocker_reason: str | None = Field(default=None, max_length=1000)
    lease_seconds: int | None = Field(default=None, ge=60, le=604800)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("files_modified")
    @classmethod
    def normalize_modified(cls, value: list[str]) -> list[str]:
        return _normalize_task_files(value)


class TaskReviewSubmitRequest(BaseModel):
    agent_id: str = Field(min_length=1, max_length=200)
    summary: str = Field(min_length=1, max_length=2000)
    validation_commands: list[str] = Field(default_factory=list, max_length=10)
    run_git_verification: bool = True


class TaskReviewDecisionRequest(BaseModel):
    approved: bool
    note: str = Field(default="", max_length=2000)


class ApprovalCreateRequest(BaseModel):
    project_id: str = Field(min_length=1, max_length=200)
    action_type: str = Field(min_length=1, max_length=100)
    resource_id: str = Field(min_length=1, max_length=200)
    parameters: dict[str, Any] = Field(default_factory=dict)
    risk_level: OrchestrationRiskLevel = OrchestrationRiskLevel.MEDIUM
    expires_in_seconds: int = Field(default=3600, ge=60, le=604800)
    requested_by_agent_id: str | None = Field(default=None, max_length=200)


class ApprovalDecisionRequest(BaseModel):
    approved: bool
    note: str = Field(default="", max_length=2000)


class ValidationRunRequest(BaseModel):
    agent_id: str | None = Field(default=None, max_length=200)
    command_names: list[str] = Field(default_factory=lambda: ["pytest_unit"], max_length=10)


class RecoveryActionRequest(BaseModel):
    action: Literal["notify_agent", "mark_stalled", "release_to_ready", "reassign"]
    target_agent_id: str | None = Field(default=None, max_length=200)
    approval_id: str | None = Field(default=None, max_length=200)
    reason: str = Field(default="", max_length=1000)
