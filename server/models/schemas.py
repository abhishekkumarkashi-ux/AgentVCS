"""Pydantic request and response schemas for Phase 1."""

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from server.services.paths import normalize_path, normalize_policy_pattern


class ClaimMode(StrEnum):
    EXCLUSIVE = "exclusive"
    SHARED = "shared"


class ClaimStatus(StrEnum):
    ACTIVE = "active"
    STALE = "stale"
    DONE = "done"
    ABANDONED = "abandoned"
    PENDING_APPROVAL = "pending_approval"


class ClaimResultStatus(StrEnum):
    GRANTED = "granted"
    GRANTED_WITH_WARNINGS = "granted_with_warnings"
    CONTESTED = "contested"
    NEEDS_APPROVAL = "needs_approval"


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    repo_url: str | None = Field(default=None, max_length=2048)
    default_branch: str = Field(default="main", min_length=1, max_length=200)


class ProjectRead(BaseModel):
    id: str
    name: str
    repo_url: str | None
    default_branch: str
    created_at: datetime


class HumanRead(BaseModel):
    id: str
    name: str
    is_admin: bool


class HumanCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class HumanProvisionedRead(HumanRead):
    token: str


class ProjectMemberRead(BaseModel):
    project_id: str
    human_id: str
    human_name: str
    granted_by: str | None
    granted_at: datetime


class AgentCreate(BaseModel):
    project_id: str = Field(min_length=1)
    tool: str = Field(min_length=1, max_length=80)
    label: str = Field(default="default", min_length=1, max_length=200)


class AgentRead(BaseModel):
    id: str
    project_id: str
    human_id: str
    tool: str
    label: str
    last_seen: datetime | None = None


class ClaimCreate(BaseModel):
    project_id: str = Field(min_length=1)
    agent_id: str = Field(min_length=1)
    paths: list[str] = Field(min_length=1, max_length=500)
    mode: ClaimMode = ClaimMode.EXCLUSIVE
    intent: str = Field(min_length=1, max_length=2000)
    task: str = Field(default="", max_length=2000)
    branch: str | None = Field(default=None, max_length=500)
    base_sha: str | None = Field(default=None, max_length=200)
    lease_seconds: int = Field(default=1800, ge=1, le=604800)

    @field_validator("paths")
    @classmethod
    def validate_paths(cls, paths: list[str]) -> list[str]:
        normalized = [normalize_path(path) for path in paths]
        if len(set(normalized)) != len(normalized):
            raise ValueError("paths must not contain duplicates after normalization")
        return normalized


class ClaimCheck(BaseModel):
    project_id: str = Field(min_length=1)
    paths: list[str] = Field(min_length=1, max_length=500)
    mode: ClaimMode = ClaimMode.EXCLUSIVE
    agent_id: str | None = None

    @field_validator("paths")
    @classmethod
    def validate_paths(cls, paths: list[str]) -> list[str]:
        normalized = [normalize_path(path) for path in paths]
        if len(set(normalized)) != len(normalized):
            raise ValueError("paths must not contain duplicates after normalization")
        return normalized


class HeartbeatRequest(BaseModel):
    agent_id: str
    lease_seconds: int = Field(default=1800, ge=1, le=604800)


class ReleaseRequest(BaseModel):
    agent_id: str
    summary: str = Field(default="", max_length=4000)


class ConflictOwner(BaseModel):
    agent: str
    human: str
    tool: str
    label: str
    intent: str
    lease_expires_at: datetime


class ClaimConflict(BaseModel):
    path: str
    held_by: ConflictOwner


class ClaimWarning(BaseModel):
    kind: str
    path: str
    agents: list[str]


class ClaimResult(BaseModel):
    status: ClaimResultStatus
    claim_id: str | None = None
    paths: list[str] = Field(default_factory=list)
    lease_expires_at: datetime | None = None
    conflicts: list[ClaimConflict] = Field(default_factory=list)
    warnings: list[ClaimWarning] = Field(default_factory=list)
    suggestion: str | None = None
    reused: bool = False


class ClaimPathRead(BaseModel):
    path: str
    mode: ClaimMode


class ClaimRead(BaseModel):
    id: str
    project_id: str
    agent_id: str
    branch: str | None
    base_sha: str | None
    task: str
    intent: str
    status: ClaimStatus
    lease_expires_at: datetime
    created_at: datetime
    released_at: datetime | None
    summary: str | None
    paths: list[ClaimPathRead]


class ClaimList(BaseModel):
    claims: list[ClaimRead]


class CheckResult(BaseModel):
    allowed: bool
    conflicts: list[ClaimConflict] = Field(default_factory=list)
    warnings: list[ClaimWarning] = Field(default_factory=list)
    needs_approval: bool = False


class HeartbeatResult(BaseModel):
    claim_id: str
    status: ClaimStatus
    lease_expires_at: datetime


class ReleaseResult(BaseModel):
    claim_id: str
    status: ClaimStatus
    released_at: datetime
    already_released: bool = False


class ProtectedPathCreate(BaseModel):
    pattern: str = Field(min_length=1, max_length=500)

    @field_validator("pattern")
    @classmethod
    def validate_pattern(cls, pattern: str) -> str:
        return normalize_policy_pattern(pattern)


class EventRead(BaseModel):
    seq: int
    project_id: str
    type: str
    agent_id: str | None
    claim_id: str | None
    payload: dict[str, Any]
    ts: datetime

    model_config = ConfigDict(from_attributes=True)


class ContractKind(StrEnum):
    SIGNATURE = "signature"
    ROUTE = "route"
    SCHEMA = "schema"
    CONFIG = "config"
    OTHER = "other"


class ContractCreate(BaseModel):
    project_id: str = Field(min_length=1)
    agent_id: str = Field(min_length=1)
    claim_id: str | None = None
    target: str = Field(min_length=1, max_length=1000)
    kind: ContractKind
    before: str = Field(default="", max_length=4000)
    after: str = Field(min_length=1, max_length=4000)
    expected_impact: str = Field(min_length=1, max_length=4000)


class ContractRead(BaseModel):
    id: str
    project_id: str
    claim_id: str | None
    agent_id: str
    target: str
    kind: ContractKind
    before: str
    after: str
    expected_impact: str
    status: str
    likely_impact: dict[str, Any]
    created_at: datetime


class DecisionCreate(BaseModel):
    project_id: str = Field(min_length=1)
    agent_id: str = Field(min_length=1)
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(min_length=1, max_length=4000)
    reasoning: str = Field(min_length=1, max_length=4000)
    related_files: list[str] = Field(default_factory=list, max_length=100)

    @field_validator("related_files")
    @classmethod
    def validate_related_files(cls, paths: list[str]) -> list[str]:
        normalized = [normalize_path(path) for path in paths]
        if len(set(normalized)) != len(normalized):
            raise ValueError("related_files must not contain duplicates after normalization")
        return normalized


class DecisionRead(BaseModel):
    id: str
    project_id: str
    agent_id: str
    title: str
    description: str
    reasoning: str
    related_files: list[str]
    created_at: datetime


class NoticeRead(BaseModel):
    id: str
    project_id: str
    to_agent: str
    kind: str
    payload: dict[str, Any]
    created_at: datetime
    read_at: datetime | None


class LedgerRead(BaseModel):
    project_id: str
    claims: list[ClaimRead]
    agents: list[dict[str, Any]]
    contracts: list[ContractRead]
    decisions: list[DecisionRead]
    recent_events: list[EventRead]


class AnalysisRequest(BaseModel):
    project_id: str = Field(min_length=1, max_length=200)
    exclusions: list[str] = Field(default_factory=list, max_length=100)

    @field_validator("exclusions")
    @classmethod
    def validate_exclusions(cls, exclusions: list[str]) -> list[str]:
        if any(not pattern or len(pattern) > 1000 for pattern in exclusions):
            raise ValueError("each exclusion must contain 1 to 1000 characters")
        return exclusions


class BlastRadiusRequest(BaseModel):
    project_id: str = Field(min_length=1, max_length=200)
    changed_paths: list[str] = Field(min_length=1, max_length=500)
    depth: int = Field(default=5, ge=1, le=20)

    @field_validator("changed_paths")
    @classmethod
    def validate_changed_paths(cls, paths: list[str]) -> list[str]:
        normalized = [normalize_path(path) for path in paths]
        if len(set(normalized)) != len(normalized):
            raise ValueError("changed_paths must not contain duplicates after normalization")
        return normalized


class AnalysisRunRead(BaseModel):
    snapshot_id: str
    project_id: str
    created_at: datetime
    file_count: int
    parsed_count: int
    reused_count: int
    deleted_files: list[str]
    warnings: list[dict[str, Any]] = Field(default_factory=list)
    graph: dict[str, Any]
    contract_changes: list[dict[str, Any]]


class AnalysisGraphRead(BaseModel):
    snapshot_id: str | None
    nodes: list[dict[str, Any]]
    edges: list[dict[str, Any]]
    truncated: bool = False


class ContractChangesRead(BaseModel):
    snapshot_id: str | None
    changes: list[dict[str, Any]]
    history: list[dict[str, Any]]


class ContractInspectionRead(BaseModel):
    snapshot_id: str | None
    target: str
    contracts: list[dict[str, Any]]
    dependents: list[dict[str, Any]]


class BlastRadiusRead(BaseModel):
    snapshot_id: str | None
    truncated: bool = False
    changed_files: list[str]
    affected_files: list[dict[str, Any]]
    affected_agents: list[str]
    agent_claims: list[dict[str, Any]]
    depth: int
    confidence_note: str


class DashboardOverviewRead(BaseModel):
    project: ProjectRead
    active_agents: int
    agents: list[dict[str, Any]]
    claims: list[ClaimRead]
    inbox: list[NoticeRead]
    events: list[EventRead]
    analysis: dict[str, Any] | None
    coordination_status: str
