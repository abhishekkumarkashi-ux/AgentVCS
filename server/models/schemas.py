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
