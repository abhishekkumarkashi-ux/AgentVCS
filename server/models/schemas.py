"""Pydantic request and response schemas for Phase 1."""

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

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


class ProjectConnectRequest(BaseModel):
    repo_url: str = Field(min_length=3, max_length=2048)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    default_branch: str | None = Field(default=None, min_length=1, max_length=200)
    sync: bool = True
    auto_analyze: bool = True


class ProjectSyncRequest(BaseModel):
    auto_analyze: bool = True


class RepoSyncResult(BaseModel):
    ok: bool
    status: Literal["cloned", "updated", "skipped", "failed"]
    branch: str | None = None
    error: str | None = None


class ProjectConnectRead(BaseModel):
    project: ProjectRead
    created: bool
    repo_slug: str
    web_url: str
    sync: RepoSyncResult
    analysis: dict[str, Any] | None = None
    analysis_error: str | None = None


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
        dedup_keys = [path.rstrip("/") for path in normalized]
        if len(set(dedup_keys)) != len(dedup_keys):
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
        dedup_keys = [path.rstrip("/") for path in normalized]
        if len(set(dedup_keys)) != len(dedup_keys):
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
    event_version: int = 1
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
    endpoints: list[dict[str, Any]] = Field(default_factory=list)
    unresolved: list[dict[str, Any]] = Field(default_factory=list)
    truncated: bool = False
    total_nodes: int | None = None
    total_edges: int | None = None
    languages: dict[str, int] = Field(default_factory=dict)
    dependency_types: dict[str, int] = Field(default_factory=dict)


class ApiConsumersRead(BaseModel):
    snapshot_id: str | None
    endpoints: list[dict[str, Any]] = Field(default_factory=list)
    total_endpoints: int = 0
    truncated: bool = False


class ContractCompatibilityRead(BaseModel):
    snapshot_id: str | None
    created_at: datetime | None = None
    summary: dict[str, Any] = Field(default_factory=dict)
    changes: list[dict[str, Any]] = Field(default_factory=list)
    affected_claims: list[dict[str, Any]] = Field(default_factory=list)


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
    direct_dependencies: list[dict[str, Any]] = Field(default_factory=list)
    indirect_dependencies: list[dict[str, Any]] = Field(default_factory=list)
    cross_language_dependencies: list[dict[str, Any]] = Field(default_factory=list)
    api_consumers: list[dict[str, Any]] = Field(default_factory=list)
    affected_tests: list[dict[str, Any]] = Field(default_factory=list)
    affected_agents: list[str]
    agent_claims: list[dict[str, Any]]
    depth: int
    confidence_note: str


class DashboardOverviewRead(BaseModel):
    pending_claims: list[ClaimRead] = Field(default_factory=list)
    can_approve: bool = False
    project: ProjectRead
    active_agents: int
    agents: list[dict[str, Any]]
    claims: list[ClaimRead]
    inbox: list[NoticeRead]
    events: list[EventRead]
    analysis: dict[str, Any] | None
    coordination_status: str


class BriefDetail(StrEnum):
    COMPACT = "compact"
    STANDARD = "standard"
    DETAILED = "detailed"


class MergeForecastRequest(BaseModel):
    project_id: str = Field(min_length=1, max_length=200)
    source_branch: str = Field(min_length=1, max_length=255)
    target_branch: str | None = Field(default=None, min_length=1, max_length=255)


class MergeForecastRead(BaseModel):
    forecast_id: str
    project_id: str
    source_branch: str
    target_branch: str
    created_at: datetime
    status: str
    risk_level: str
    confidence: str
    merge_base: str | None = None
    source_sha: str | None = None
    target_sha: str | None = None
    changed_files: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    conflicting_files: list[str] = Field(default_factory=list)
    overlapping_files: list[dict[str, Any]] = Field(default_factory=list)
    overlapping_changes: list[dict[str, Any]] = Field(default_factory=list)
    related_claims: list[dict[str, Any]] = Field(default_factory=list)
    affected_agents: list[str] = Field(default_factory=list)
    contract_changes: list[dict[str, Any]] = Field(default_factory=list)
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    explanations: list[str] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    drift_observations: list[dict[str, Any]] = Field(default_factory=list)


class AgentReliabilityRead(BaseModel):
    project_id: str
    agent_id: str
    score: float | None
    confidence: str
    period_start: datetime
    period_end: datetime
    observations: int
    positive_evidence: list[dict[str, Any]] = Field(default_factory=list)
    negative_evidence: list[dict[str, Any]] = Field(default_factory=list)
    neutral_evidence: list[dict[str, Any]] = Field(default_factory=list)
    factor_totals: dict[str, float] = Field(default_factory=dict)
    formula: str
    truncated: bool = False


class ReplayRequest(BaseModel):
    project_id: str = Field(min_length=1, max_length=200)
    after_event_id: int = Field(default=0, ge=0)
    through_event_id: int | None = Field(default=None, ge=1)
    from_event_id: int | None = Field(default=None, ge=1)
    from_timestamp: datetime | None = None
    to_timestamp: datetime | None = None
    limit: int = Field(default=200, ge=1, le=500)

    @field_validator("from_timestamp", "to_timestamp")
    @classmethod
    def require_aware_timestamp(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("replay timestamps must include a timezone")
        return value

    @model_validator(mode="after")
    def validate_replay_range(self):
        if (
            self.from_event_id is not None
            and self.through_event_id is not None
            and self.from_event_id > self.through_event_id
        ):
            raise ValueError("from_event_id must not exceed through_event_id")
        if (
            self.from_timestamp is not None
            and self.to_timestamp is not None
            and self.from_timestamp > self.to_timestamp
        ):
            raise ValueError("from_timestamp must not exceed to_timestamp")
        return self


class ReplayStateRead(BaseModel):
    project: dict[str, Any] | None = None
    agents: list[dict[str, Any]] = Field(default_factory=list)
    claims: list[dict[str, Any]] = Field(default_factory=list)
    notices: list[dict[str, Any]] = Field(default_factory=list)
    contracts: list[dict[str, Any]] = Field(default_factory=list)
    decisions: list[dict[str, Any]] = Field(default_factory=list)
    through_event_id: int = 0
    historical: bool = True
    incomplete: bool = False


class ReplayRead(BaseModel):
    project_id: str
    events: list[EventRead]
    state: ReplayStateRead
    warnings: list[str] = Field(default_factory=list)
    has_more: bool = False
    next_event_id: int | None = None


class SituationalBriefRequest(BaseModel):
    project_id: str = Field(min_length=1, max_length=200)
    agent_id: str = Field(min_length=1, max_length=200)
    task: str = Field(default="", max_length=2000)
    paths: list[str] = Field(default_factory=list, max_length=100)
    detail_level: BriefDetail = BriefDetail.STANDARD

    @field_validator("paths")
    @classmethod
    def validate_brief_paths(cls, paths: list[str]) -> list[str]:
        normalized = [normalize_path(path) for path in paths]
        if len(set(normalized)) != len(normalized):
            raise ValueError("paths must not contain duplicates after normalization")
        return normalized


class SituationalBriefRead(BaseModel):
    project_id: str
    agent_id: str
    task: str
    detail_level: BriefDetail
    sections: dict[str, Any]
    content_safety: dict[str, Any] = Field(default_factory=dict)
    recommended_actions: list[str]
    text: str
    uncertainties: list[str] = Field(default_factory=list)


class PreClaimContextRequest(BaseModel):
    project_id: str = Field(min_length=1, max_length=200)
    paths: list[str] = Field(min_length=1, max_length=200)
    agent_id: str | None = Field(default=None, max_length=200)

    @field_validator("paths")
    @classmethod
    def validate_context_paths(cls, paths: list[str]) -> list[str]:
        normalized = [normalize_path(path) for path in paths]
        if len(set(normalized)) != len(normalized):
            raise ValueError("paths must not contain duplicates after normalization")
        return normalized


class PreClaimContextRead(BaseModel):
    project_id: str
    generated_at: datetime
    paths: list[str]
    safe_to_claim: bool
    existing_owners: list[dict[str, Any]] = Field(default_factory=list)
    related_files: list[dict[str, Any]] = Field(default_factory=list)
    related_api_contracts: list[dict[str, Any]] = Field(default_factory=list)
    active_dependent_claims: list[dict[str, Any]] = Field(default_factory=list)
    recent_contract_changes: list[dict[str, Any]] = Field(default_factory=list)
    hard_conflicts: list[dict[str, Any]] = Field(default_factory=list)
    advisory_dependency_risks: list[dict[str, Any]] = Field(default_factory=list)
    contract_compatibility_risks: list[dict[str, Any]] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)


class CoordinationRiskRead(BaseModel):
    project_id: str
    generated_at: datetime
    risks: list[dict[str, Any]]
    risk_breakdown: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)


class VerificationRecordRequest(BaseModel):
    project_id: str = Field(min_length=1, max_length=200)
    agent_id: str = Field(min_length=1, max_length=200)
    passed: bool
    branch: str | None = Field(default=None, max_length=255)
    mode: Literal["staged", "worktree", "all", "revision-range"]
    changed_file_count: int = Field(ge=0, le=5000)
    violation_count: int = Field(ge=0, le=5000)

    @model_validator(mode="after")
    def validate_verification_counts(self):
        if self.passed == (self.violation_count > 0):
            raise ValueError("passed must match whether the report contains violations")
        return self


class HumanSummaryRead(BaseModel):
    id: str
    name: str
    is_admin: bool
    created_at: datetime
    active_token_count: int = 0


class TokenCreate(BaseModel):
    label: str = Field(default="additional", min_length=1, max_length=120)


class TokenRead(BaseModel):
    id: str
    human_id: str
    label: str
    token_prefix: str
    created_by: str | None = None
    created_at: datetime
    revoked_at: datetime | None = None
    revoked_by: str | None = None
    revoke_reason: str | None = None


class TokenProvisionedRead(TokenRead):
    token: str


class TokenRotateRequest(BaseModel):
    label: str = Field(default="rotated", min_length=1, max_length=120)
    reason: str = Field(default="rotated", min_length=1, max_length=300)


class TokenRotateResult(BaseModel):
    token_record: TokenRead
    token: str
    revoked_token_ids: list[str] = Field(default_factory=list)


class TokenRevokeRequest(BaseModel):
    reason: str = Field(default="revoked", min_length=1, max_length=300)
    allow_current: bool = False


class TokenRevokeResult(BaseModel):
    token_record: TokenRead
    already_revoked: bool = False


class AuthAuditEventRead(BaseModel):
    id: int
    event_type: str
    actor_human_id: str | None = None
    target_human_id: str | None = None
    token_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    ts: datetime
