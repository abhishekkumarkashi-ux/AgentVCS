"""Thin REST adapters for project, agent, claim, and event services."""

import asyncio
import json
import os
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.concurrency import run_in_threadpool

from server.analysis.service import AnalysisService
from server.config import analysis_checkout_path as repository_checkout_path, resolved_repositories_root
from server.intelligence.service import IntelligenceService
from server.observability import check_readiness
from server.models.schemas import (
    AnalysisGraphRead,
    AnalysisRequest,
    AnalysisRunRead,
    ApiConsumersRead,
    AuthAuditEventRead,
    BlastRadiusRead,
    BlastRadiusRequest,
    ContractCompatibilityRead,
    AgentCreate,
    AgentRead,
    ClaimCheck,
    ClaimCreate,
    ClaimList,
    ClaimRead,
    ClaimResult,
    ContractCreate,
    ContractRead,
    DecisionCreate,
    DecisionRead,
    EventRead,
    HumanCreate,
    HumanProvisionedRead,
    HumanSummaryRead,
    HeartbeatRequest,
    HeartbeatResult,
    LedgerRead,
    ProjectConnectRead,
    ProjectConnectRequest,
    ProjectCreate,
    ProjectMemberRead,
    ProjectRead,
    ProjectSyncRequest,
    ProtectedPathCreate,
    ReleaseRequest,
    ReleaseResult,
    RepoSyncResult,
    NoticeRead,
    ContractChangesRead,
    ContractInspectionRead,
    DashboardOverviewRead,
    AgentReliabilityRead,
    BriefDetail,
    CoordinationRiskRead,
    MergeForecastRead,
    MergeForecastRequest,
    PreClaimContextRead,
    PreClaimContextRequest,
    ReplayRead,
    ReplayRequest,
    SituationalBriefRead,
    SituationalBriefRequest,
    TokenCreate,
    TokenProvisionedRead,
    TokenRead,
    TokenRevokeRequest,
    TokenRevokeResult,
    TokenRotateRequest,
    TokenRotateResult,
    VerificationRecordRequest,
)
from server.integrations.github import GitHubWebhookError, parse_github_delivery
from server.integrations.github_sync import (
    parse_github_repo_input,
    sync_project_checkout,
)
from server.services.core import (
    AgentVCSError,
    ClaimUnavailableError,
    ConflictError,
    CoreService,
    DuplicateError,
    ForbiddenError,
    NotFoundError,
)

router = APIRouter()
bearer_scheme = HTTPBearer(auto_error=False)


def get_service(request: Request) -> CoreService:
    return request.app.state.service


def get_analysis_service(request: Request) -> AnalysisService:
    return request.app.state.analysis_service


def get_intelligence_service(request: Request) -> IntelligenceService:
    return request.app.state.intelligence_service


def current_human(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    service: CoreService = Depends(get_service),
) -> dict:
    if "authorization" not in request.headers:
        session = request.app.state.dashboard_sessions.authenticated(request)
        if session:
            human = service.session_human(session.token_id)
            if human:
                return human
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Bearer token required")
    token = credentials.credentials
    if not token or len(token) > 512 or any(ch.isspace() or ord(ch) < 32 for ch in token):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token")
    human = service.authenticate(token)
    if human is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token")
    return human


def require_admin(human: dict = Depends(current_human)) -> dict:
    if not human["is_admin"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administrator privileges required")
    return human


def raise_http_error(error: AgentVCSError) -> None:
    if isinstance(error, NotFoundError):
        code = status.HTTP_404_NOT_FOUND
    elif isinstance(error, ForbiddenError):
        code = status.HTTP_403_FORBIDDEN
    elif isinstance(error, ClaimUnavailableError):
        code = status.HTTP_409_CONFLICT
    elif isinstance(error, (ConflictError, DuplicateError)):
        code = status.HTTP_409_CONFLICT
    else:
        code = status.HTTP_400_BAD_REQUEST
    raise HTTPException(status_code=code, detail=str(error)) from error


@router.get("/healthz")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/", include_in_schema=False)
def public_home() -> RedirectResponse:
    return RedirectResponse(url="/dashboard", status_code=status.HTTP_302_FOUND)


@router.get("/readyz")
def readiness(request: Request) -> JSONResponse:
    ready, payload = check_readiness(request.app.state.repository)
    code = status.HTTP_200_OK if ready else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(status_code=code, content=payload)


@router.get("/metrics")
def operational_metrics(
    request: Request,
    _admin: dict = Depends(require_admin),
) -> dict:
    return request.app.state.metrics.snapshot(request.app.state.repository)


@router.post("/dashboard/session", include_in_schema=False)
def start_session(request: Request, response: Response, human: dict = Depends(current_human)):
    return {"nonce": request.app.state.dashboard_sessions.create(request, response, human["token_id"])}


@router.post("/analysis", response_model=AnalysisRunRead)
async def analyze_repository(
    body: AnalysisRequest,
    service: CoreService = Depends(get_service),
    analysis: AnalysisService = Depends(get_analysis_service),
    human: dict = Depends(current_human),
) -> AnalysisRunRead:
    try:
        service.list_claims(body.project_id, human_id=human["id"])
        root = repository_checkout_path(body.project_id)
        result = await run_in_threadpool(
            analysis.analyze_project,
            body.project_id,
            human["id"],
            root,
            body.exclusions,
        )
        return AnalysisRunRead(**result)
    except AgentVCSError as error:
        raise_http_error(error)
    except RuntimeError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error
    except FileNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="configured checkout for this project does not exist",
        ) from error
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error
    except OSError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="configured checkout for this project could not be accessed",
        ) from error


@router.get("/analysis/graph", response_model=AnalysisGraphRead)
def dependency_graph(
    project_id: str = Query(min_length=1, max_length=200),
    language: str | None = Query(default=None, max_length=40),
    node_type: str | None = Query(default=None, max_length=40),
    dependency_type: str | None = Query(default=None, max_length=60),
    limit: int | None = Query(default=None, ge=1, le=2000),
    offset: int = Query(default=0, ge=0, le=50000),
    summary_only: bool = Query(default=False),
    analysis: AnalysisService = Depends(get_analysis_service),
    human: dict = Depends(current_human),
) -> AnalysisGraphRead:
    try:
        return AnalysisGraphRead(
            **analysis.get_graph(
                project_id,
                human["id"],
                language=language,
                node_type=node_type,
                dependency_type=dependency_type,
                limit=limit,
                offset=offset,
                summary_only=summary_only,
            )
        )
    except AgentVCSError as error:
        raise_http_error(error)


@router.get("/analysis/api-consumers", response_model=ApiConsumersRead)
def analysis_api_consumers(
    project_id: str = Query(min_length=1, max_length=200),
    method: str | None = Query(default=None, max_length=16),
    path: str | None = Query(default=None, max_length=300),
    language: str | None = Query(default=None, max_length=40),
    analysis: AnalysisService = Depends(get_analysis_service),
    human: dict = Depends(current_human),
) -> ApiConsumersRead:
    try:
        return ApiConsumersRead(
            **analysis.get_api_consumers(
                project_id,
                human["id"],
                method=method,
                path=path,
                language=language,
            )
        )
    except AgentVCSError as error:
        raise_http_error(error)


@router.get("/analysis/contract-compatibility", response_model=ContractCompatibilityRead)
def analysis_contract_compatibility(
    project_id: str = Query(min_length=1, max_length=200),
    analysis: AnalysisService = Depends(get_analysis_service),
    human: dict = Depends(current_human),
) -> ContractCompatibilityRead:
    try:
        return ContractCompatibilityRead(
            **analysis.get_contract_compatibility(project_id, human["id"])
        )
    except AgentVCSError as error:
        raise_http_error(error)


@router.get("/analysis/dependencies")
def file_dependencies(
    project_id: str = Query(min_length=1, max_length=200),
    path: str = Query(min_length=1, max_length=1000),
    analysis: AnalysisService = Depends(get_analysis_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return analysis.get_file_dependencies(project_id, human["id"], path)
    except AgentVCSError as error:
        raise_http_error(error)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)) from error


@router.get("/analysis/contracts", response_model=ContractChangesRead)
def analysis_contract_changes(
    project_id: str = Query(min_length=1, max_length=200),
    analysis: AnalysisService = Depends(get_analysis_service),
    human: dict = Depends(current_human),
) -> ContractChangesRead:
    try:
        return ContractChangesRead(
            **analysis.get_contract_changes(project_id, human["id"])
        )
    except AgentVCSError as error:
        raise_http_error(error)


@router.get("/analysis/contracts/inspect", response_model=ContractInspectionRead)
def inspect_analysis_contract(
    project_id: str = Query(min_length=1, max_length=200),
    target: str = Query(min_length=1, max_length=1000),
    analysis: AnalysisService = Depends(get_analysis_service),
    human: dict = Depends(current_human),
) -> ContractInspectionRead:
    try:
        return ContractInspectionRead(
            **analysis.inspect_contract(project_id, human["id"], target)
        )
    except AgentVCSError as error:
        raise_http_error(error)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)) from error


@router.post("/analysis/blast-radius", response_model=BlastRadiusRead)
def analysis_blast_radius(
    body: BlastRadiusRequest,
    analysis: AnalysisService = Depends(get_analysis_service),
    human: dict = Depends(current_human),
) -> BlastRadiusRead:
    try:
        return BlastRadiusRead(
            **analysis.calculate_blast_radius(
                body.project_id,
                human["id"],
                body.changed_paths,
                body.depth,
            )
        )
    except AgentVCSError as error:
        raise_http_error(error)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)) from error


@router.get("/dashboard/overview", response_model=DashboardOverviewRead)
def dashboard_overview(
    project_id: str = Query(min_length=1, max_length=200),
    service: CoreService = Depends(get_service),
    analysis: AnalysisService = Depends(get_analysis_service),
    human: dict = Depends(current_human),
) -> DashboardOverviewRead:
    try:
        return DashboardOverviewRead(
            can_approve=bool(human["is_admin"]),
            **analysis.dashboard_overview(project_id, human["id"], service)
        )
    except AgentVCSError as error:
        raise_http_error(error)


@router.get("/dashboard/activity")
def dashboard_activity(
    project_id: str = Query(min_length=1, max_length=200),
    limit: int = Query(default=100, ge=1, le=500),
    analysis: AnalysisService = Depends(get_analysis_service),
    human: dict = Depends(current_human),
) -> list[dict]:
    try:
        return analysis.dashboard_activity(project_id, human["id"], limit)
    except AgentVCSError as error:
        raise_http_error(error)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get("/stream")
async def event_stream(
    request: Request,
    project_id: str = Query(min_length=1, max_length=200),
    since: int = Query(default=0, ge=0),
    service: CoreService = Depends(get_service),
    analysis: AnalysisService = Depends(get_analysis_service),
    human: dict = Depends(current_human),
) -> StreamingResponse:
    last_event_id = request.headers.get("last-event-id")
    if last_event_id is not None:
        try:
            since = int(last_event_id)
        except ValueError as error:
            raise HTTPException(status_code=400, detail="Last-Event-ID must be an integer") from error
        if since < 0:
            raise HTTPException(status_code=400, detail="Last-Event-ID must be non-negative")
    try:
        await run_in_threadpool(
            service.list_events,
            project_id,
            since,
            1,
            human_id=human["id"],
        )
    except AgentVCSError as error:
        raise_http_error(error)

    max_sse = int(os.environ.get("AGENTVCS_MAX_SSE_CONNECTIONS", "100"))
    metrics = getattr(request.app.state, "metrics", None)
    if metrics is not None and not metrics.try_acquire_sse(max_sse):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="maximum concurrent SSE streams reached",
        )

    async def stream():
        cursor = since
        try:
            while not await request.is_disconnected():
                if ("authorization" not in request.headers
                        and not request.app.state.dashboard_sessions.authenticated(request)):
                    yield "event: access-revoked\ndata: {}\n\n"
                    break
                if not await run_in_threadpool(service.session_human, human["token_id"]):
                    yield "event: access-revoked\ndata: {}\n\n"
                    break
                try:
                    events = await run_in_threadpool(
                        service.list_events,
                        project_id,
                        cursor,
                        200,
                        human_id=human["id"],
                    )
                except AgentVCSError:
                    yield "event: access-revoked\ndata: {}\n\n"
                    break
                for event in events:
                    cursor = event.seq
                    payload = event.model_dump(mode="json")
                    payload["payload"] = analysis.sanitize_dashboard_value(payload["payload"])
                    yield (
                        f"id: {event.seq}\n"
                        f"event: {event.type}\n"
                        f"data: {json.dumps(payload, separators=(',', ':'))}\n\n"
                    )
                if not events:
                    yield ": keep-alive\n\n"
                await asyncio.sleep(1)
        finally:
            if metrics is not None:
                metrics.release_sse()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.post("/intelligence/merge-forecasts", response_model=MergeForecastRead)
async def forecast_merge(
    body: MergeForecastRequest,
    service: IntelligenceService = Depends(get_intelligence_service),
    human: dict = Depends(current_human),
) -> MergeForecastRead:
    try:
        await run_in_threadpool(service.core_service.get_project, body.project_id, human["id"])
        root = repository_checkout_path(body.project_id)
        report = await run_in_threadpool(
            service.forecast_merge,
            body.project_id,
            human["id"],
            body.source_branch,
            body.target_branch,
            root,
        )
        return MergeForecastRead(**report)
    except AgentVCSError as error:
        raise_http_error(error)
    except RuntimeError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except FileNotFoundError as error:
        raise HTTPException(
            status_code=404,
            detail="configured checkout for this project does not exist",
        ) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except OSError as error:
        raise HTTPException(
            status_code=503,
            detail="configured checkout for this project could not be accessed",
        ) from error


@router.get("/intelligence/merge-forecasts", response_model=list[MergeForecastRead])
def list_merge_forecasts(
    project_id: str = Query(min_length=1, max_length=200),
    limit: int = Query(default=20, ge=1, le=100),
    service: IntelligenceService = Depends(get_intelligence_service),
    human: dict = Depends(current_human),
) -> list[MergeForecastRead]:
    try:
        return [
            MergeForecastRead(**item)
            for item in service.list_merge_forecasts(project_id, human["id"], limit)
        ]
    except AgentVCSError as error:
        raise_http_error(error)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get(
    "/intelligence/merge-forecasts/{forecast_id}",
    response_model=MergeForecastRead,
)
def get_merge_forecast(
    forecast_id: str,
    project_id: str = Query(min_length=1, max_length=200),
    service: IntelligenceService = Depends(get_intelligence_service),
    human: dict = Depends(current_human),
) -> MergeForecastRead:
    try:
        return MergeForecastRead(
            **service.get_merge_forecast(project_id, forecast_id, human["id"])
        )
    except AgentVCSError as error:
        raise_http_error(error)


@router.get(
    "/intelligence/agents/{agent_id}/reliability",
    response_model=AgentReliabilityRead,
)
def agent_reliability(
    agent_id: str,
    project_id: str = Query(min_length=1, max_length=200),
    period_days: int = Query(default=90, ge=1, le=3650),
    as_of_event_id: int | None = Query(default=None, ge=1),
    service: IntelligenceService = Depends(get_intelligence_service),
    human: dict = Depends(current_human),
) -> AgentReliabilityRead:
    try:
        return AgentReliabilityRead(
            **service.reliability_report(
                project_id,
                agent_id,
                human["id"],
                period_days=period_days,
                as_of_event_id=as_of_event_id,
            )
        )
    except AgentVCSError as error:
        raise_http_error(error)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/intelligence/verification", status_code=status.HTTP_201_CREATED)
def record_verification(
    body: VerificationRecordRequest,
    service: IntelligenceService = Depends(get_intelligence_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return service.record_verification(body, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@router.get("/intelligence/agents/{agent_id}/reliability/evidence")
def agent_reliability_evidence(
    agent_id: str,
    project_id: str = Query(min_length=1, max_length=200),
    after_event_id: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    service: IntelligenceService = Depends(get_intelligence_service),
    human: dict = Depends(current_human),
) -> dict:
    try:
        return service.reliability_evidence(
            project_id,
            agent_id,
            human["id"],
            after_event_id=after_event_id,
            limit=limit,
        )
    except AgentVCSError as error:
        raise_http_error(error)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/intelligence/replay", response_model=ReplayRead)
def replay_events(
    body: ReplayRequest,
    service: IntelligenceService = Depends(get_intelligence_service),
    human: dict = Depends(current_human),
) -> ReplayRead:
    try:
        return ReplayRead(**service.replay(body, human["id"]))
    except AgentVCSError as error:
        raise_http_error(error)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/intelligence/brief", response_model=SituationalBriefRead)
def situational_brief(
    body: SituationalBriefRequest,
    service: IntelligenceService = Depends(get_intelligence_service),
    human: dict = Depends(current_human),
) -> SituationalBriefRead:
    try:
        return SituationalBriefRead(
            **service.situational_brief(
                body.project_id,
                body.agent_id,
                human["id"],
                body.task,
                body.paths,
                body.detail_level,
            )
        )
    except AgentVCSError as error:
        raise_http_error(error)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/intelligence/pre-claim-context", response_model=PreClaimContextRead)
def pre_claim_context_route(
    body: PreClaimContextRequest,
    service: IntelligenceService = Depends(get_intelligence_service),
    human: dict = Depends(current_human),
) -> PreClaimContextRead:
    try:
        return PreClaimContextRead(
            **service.pre_claim_context(
                body.project_id,
                human["id"],
                body.paths,
                agent_id=body.agent_id,
            )
        )
    except AgentVCSError as error:
        raise_http_error(error)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get("/intelligence/coordination-risks", response_model=CoordinationRiskRead)
def coordination_risks(
    project_id: str = Query(min_length=1, max_length=200),
    service: IntelligenceService = Depends(get_intelligence_service),
    human: dict = Depends(current_human),
) -> CoordinationRiskRead:
    try:
        return CoordinationRiskRead(
            **service.coordination_risks(project_id, human["id"])
        )
    except AgentVCSError as error:
        raise_http_error(error)


@router.post("/webhooks/github", status_code=status.HTTP_202_ACCEPTED)
async def github_webhook(
    request: Request,
    service: CoreService = Depends(get_service),
) -> dict:
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail="application/json is required")
    raw_body = await request.body()
    try:
        delivery = parse_github_delivery(
            request.headers,
            raw_body,
            os.environ.get("AGENTVCS_GITHUB_WEBHOOK_SECRET"),
        )
        return service.process_github_delivery(
            delivery_id=delivery.delivery_id,
            event_type=delivery.event_type,
            repository=delivery.repository,
            payload_sha256=delivery.payload_sha256,
            branch=delivery.branch,
            action=delivery.action,
            merged=delivery.merged,
            pull_request_number=delivery.pull_request_number,
        )
    except GitHubWebhookError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    except (AgentVCSError, ValueError) as error:
        if isinstance(error, AgentVCSError):
            raise_http_error(error)
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)) from error


@router.get("/auth/me")
def identity(human: dict = Depends(current_human)) -> dict[str, str | bool]:
    return {
        "id": human["id"],
        "name": human["name"],
        "is_admin": bool(human["is_admin"]),
    }


@router.get("/projects", response_model=list[ProjectRead])
def list_projects(
    service: CoreService = Depends(get_service),
    human: dict = Depends(current_human),
) -> list[ProjectRead]:
    try:
        return service.list_projects(human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@router.post("/projects/connect", response_model=ProjectConnectRead)
async def connect_github_project(
    body: ProjectConnectRequest,
    service: CoreService = Depends(get_service),
    analysis: AnalysisService = Depends(get_analysis_service),
    human: dict = Depends(current_human),
) -> ProjectConnectRead:
    try:
        repo_ref = parse_github_repo_input(body.repo_url)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)) from error

    requested_branch = body.default_branch.strip() if body.default_branch else None
    project_name = body.name.strip() if body.name else f"{repo_ref.owner}/{repo_ref.repo}"
    initial_branch = requested_branch or repo_ref.branch_hint or "main"
    try:
        project, created = service.connect_project_by_repo(
            repo_slug=repo_ref.slug,
            canonical_url=repo_ref.canonical_url,
            default_name=project_name,
            default_branch=initial_branch,
            human_id=human["id"],
        )
    except AgentVCSError as error:
        raise_http_error(error)

    sync_data: dict
    checkout_root = None
    if body.sync:
        try:
            checkout_root = resolved_repositories_root(create=True)
            sync_data = await run_in_threadpool(
                sync_project_checkout,
                project.id,
                repo_ref.canonical_url,
                default_branch=requested_branch or repo_ref.branch_hint,
                repositories_root=checkout_root,
            )
        except (RuntimeError, ValueError) as error:
            sync_data = {
                "ok": False,
                "status": "failed",
                "branch": project.default_branch,
                "error": str(error)[:240],
            }
        except OSError:
            sync_data = {
                "ok": False,
                "status": "failed",
                "branch": project.default_branch,
                "error": "repository directory could not be accessed",
            }
        if (
            sync_data.get("ok")
            and not requested_branch
            and sync_data.get("branch")
            and sync_data["branch"] != project.default_branch
        ):
            project = service.update_project_default_branch(project.id, sync_data["branch"])
    else:
        sync_data = {
            "ok": True,
            "status": "skipped",
            "branch": project.default_branch,
            "error": None,
        }

    analysis_payload: dict | None = None
    analysis_error: str | None = None
    if body.auto_analyze and sync_data.get("ok") and sync_data.get("status") != "skipped" and checkout_root is not None:
        try:
            analysis_run = await run_in_threadpool(
                analysis.analyze_project,
                project.id,
                human["id"],
                checkout_root / project.id,
            )
            analysis_payload = {
                "snapshot_id": analysis_run["snapshot_id"],
                "file_count": analysis_run["file_count"],
                "warning_count": len(analysis_run.get("warnings", [])),
                "breaking_change_count": sum(
                    1 for change in analysis_run.get("contract_changes", []) if change.get("breaking")
                ),
            }
        except (AgentVCSError, ValueError, RuntimeError) as error:
            analysis_error = str(error)[:240]
        except OSError:
            analysis_error = "repository directory could not be accessed"

    return ProjectConnectRead(
        project=project,
        created=created,
        repo_slug=repo_ref.slug,
        web_url=repo_ref.web_url,
        sync=RepoSyncResult(**sync_data),
        analysis=analysis_payload,
        analysis_error=analysis_error,
    )


@router.get("/projects/{project_id}", response_model=ProjectRead)
def get_project(
    project_id: str,
    service: CoreService = Depends(get_service),
    human: dict = Depends(current_human),
) -> ProjectRead:
    try:
        return service.get_project(project_id, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@router.post("/projects/{project_id}/sync", response_model=ProjectConnectRead)
async def sync_project_repo(
    project_id: str,
    body: ProjectSyncRequest | None = None,
    service: CoreService = Depends(get_service),
    analysis: AnalysisService = Depends(get_analysis_service),
    human: dict = Depends(current_human),
) -> ProjectConnectRead:
    try:
        project = service.get_project(project_id, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)
    if not project.repo_url:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="project does not have a GitHub repository URL configured",
        )
    try:
        repo_ref = parse_github_repo_input(project.repo_url)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)) from error

    try:
        checkout_root = resolved_repositories_root(create=True)
        sync_data = await run_in_threadpool(
            sync_project_checkout,
            project.id,
            repo_ref.canonical_url,
            default_branch=project.default_branch,
            repositories_root=checkout_root,
        )
    except (RuntimeError, ValueError) as error:
        sync_data = {
            "ok": False,
            "status": "failed",
            "branch": project.default_branch,
            "error": str(error)[:240],
        }
        checkout_root = None
    except OSError:
        sync_data = {
            "ok": False,
            "status": "failed",
            "branch": project.default_branch,
            "error": "repository directory could not be accessed",
        }
        checkout_root = None

    auto_analyze = True if body is None else body.auto_analyze
    analysis_payload: dict | None = None
    analysis_error: str | None = None
    if auto_analyze and sync_data.get("ok") and checkout_root is not None:
        try:
            analysis_run = await run_in_threadpool(
                analysis.analyze_project,
                project.id,
                human["id"],
                checkout_root / project.id,
            )
            analysis_payload = {
                "snapshot_id": analysis_run["snapshot_id"],
                "file_count": analysis_run["file_count"],
                "warning_count": len(analysis_run.get("warnings", [])),
                "breaking_change_count": sum(
                    1 for change in analysis_run.get("contract_changes", []) if change.get("breaking")
                ),
            }
        except (AgentVCSError, ValueError, RuntimeError) as error:
            analysis_error = str(error)[:240]
        except OSError:
            analysis_error = "repository directory could not be accessed"

    return ProjectConnectRead(
        project=project,
        created=False,
        repo_slug=repo_ref.slug,
        web_url=repo_ref.web_url,
        sync=RepoSyncResult(**sync_data),
        analysis=analysis_payload,
        analysis_error=analysis_error,
    )


@router.post("/projects", response_model=ProjectRead, status_code=status.HTTP_201_CREATED)
def create_project(
    body: ProjectCreate,
    service: CoreService = Depends(get_service),
    human: dict = Depends(require_admin),
) -> ProjectRead:
    try:
        return service.create_project(body, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@router.post("/humans", response_model=HumanProvisionedRead, status_code=status.HTTP_201_CREATED)
def create_human(
    body: HumanCreate,
    service: CoreService = Depends(get_service),
    admin: dict = Depends(require_admin),
) -> HumanProvisionedRead:
    try:
        human, token = service.create_human(body.name, created_by=admin["id"])
    except AgentVCSError as error:
        raise_http_error(error)
    return HumanProvisionedRead(**human, token=token)


@router.get("/humans", response_model=list[HumanSummaryRead])
def list_humans(
    service: CoreService = Depends(get_service),
    admin: dict = Depends(require_admin),
) -> list[HumanSummaryRead]:
    try:
        return [HumanSummaryRead(**row) for row in service.list_humans(admin["id"])]
    except AgentVCSError as error:
        raise_http_error(error)


@router.get("/humans/{human_id}/tokens", response_model=list[TokenRead])
def list_human_tokens(
    human_id: str,
    service: CoreService = Depends(get_service),
    admin: dict = Depends(require_admin),
) -> list[TokenRead]:
    try:
        return [
            TokenRead(**row)
            for row in service.list_human_tokens(human_id, admin["id"])
        ]
    except AgentVCSError as error:
        raise_http_error(error)


@router.post(
    "/humans/{human_id}/tokens",
    response_model=TokenProvisionedRead,
    status_code=status.HTTP_201_CREATED,
)
def create_human_token(
    human_id: str,
    body: TokenCreate,
    service: CoreService = Depends(get_service),
    admin: dict = Depends(require_admin),
) -> TokenProvisionedRead:
    try:
        record, token = service.create_human_token(human_id, body.label, admin["id"])
    except AgentVCSError as error:
        raise_http_error(error)
    return TokenProvisionedRead(**record, token=token)


@router.post("/humans/{human_id}/tokens/rotate", response_model=TokenRotateResult)
def rotate_human_token(
    human_id: str,
    body: TokenRotateRequest,
    service: CoreService = Depends(get_service),
    admin: dict = Depends(require_admin),
) -> TokenRotateResult:
    try:
        record, token, revoked_ids = service.rotate_human_token(
            human_id,
            body.label,
            admin["id"],
            reason=body.reason,
        )
    except AgentVCSError as error:
        raise_http_error(error)
    return TokenRotateResult(
        token_record=TokenRead(**record),
        token=token,
        revoked_token_ids=revoked_ids,
    )


@router.post("/tokens/{token_id}/revoke", response_model=TokenRevokeResult)
def revoke_token(
    token_id: str,
    body: TokenRevokeRequest,
    service: CoreService = Depends(get_service),
    admin: dict = Depends(require_admin),
) -> TokenRevokeResult:
    try:
        record, already_revoked = service.revoke_token(
            token_id,
            admin["id"],
            reason=body.reason,
            current_token_id=admin.get("token_id"),
            allow_current=body.allow_current,
        )
    except AgentVCSError as error:
        raise_http_error(error)
    return TokenRevokeResult(
        token_record=TokenRead(**record),
        already_revoked=already_revoked,
    )


@router.get("/auth/audit", response_model=list[AuthAuditEventRead])
def auth_audit_events(
    limit: int = Query(default=100, ge=1, le=500),
    service: CoreService = Depends(get_service),
    admin: dict = Depends(require_admin),
) -> list[AuthAuditEventRead]:
    try:
        return [
            AuthAuditEventRead(**row)
            for row in service.list_auth_audit_events(admin["id"], limit=limit)
        ]
    except AgentVCSError as error:
        raise_http_error(error)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/agents/session", response_model=AgentRead, status_code=status.HTTP_201_CREATED)
def register_agent(
    body: AgentCreate,
    service: CoreService = Depends(get_service),
    human: dict = Depends(current_human),
) -> AgentRead:
    try:
        return service.register_agent(body, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@router.get("/ledger", response_model=LedgerRead)
def get_ledger(
    project_id: str = Query(min_length=1),
    agent_id: str = Query(min_length=1),
    service: CoreService = Depends(get_service),
    human: dict = Depends(current_human),
) -> LedgerRead:
    try:
        return LedgerRead(**service.get_ledger(project_id, agent_id, human["id"]))
    except AgentVCSError as error:
        raise_http_error(error)


@router.post(
    "/claims",
    response_model=ClaimResult,
    responses={202: {"model": ClaimResult}, 409: {"model": ClaimResult}},
)
def create_claim(
    body: ClaimCreate,
    service: CoreService = Depends(get_service),
    human: dict = Depends(current_human),
) -> JSONResponse | ClaimResult:
    try:
        result = service.claim(body, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)
    if result.status == "contested":
        return JSONResponse(status_code=status.HTTP_409_CONFLICT, content=result.model_dump(mode="json"))
    if result.status == "needs_approval":
        return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content=result.model_dump(mode="json"))
    return result


@router.post("/claims/check")
def check_claim(
    body: ClaimCheck,
    service: CoreService = Depends(get_service),
    _human: dict = Depends(current_human),
) -> dict:
    try:
        return service.check(
            body.project_id,
            body.paths,
            body.mode.value,
            body.agent_id,
            _human["id"],
        ).model_dump(mode="json")
    except AgentVCSError as error:
        raise_http_error(error)


@router.get("/claims", response_model=ClaimList)
def list_claims(
    project_id: str = Query(min_length=1),
    status_filter: Annotated[list[str] | None, Query(alias="status")] = None,
    service: CoreService = Depends(get_service),
    human: dict = Depends(current_human),
) -> ClaimList:
    try:
        return service.list_claims(project_id, status_filter, human_id=human["id"])
    except (AgentVCSError, ValueError) as error:
        if isinstance(error, AgentVCSError):
            raise_http_error(error)
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)) from error


@router.post("/claims/{claim_id}/heartbeat", response_model=HeartbeatResult)
def heartbeat(
    claim_id: str,
    body: HeartbeatRequest,
    service: CoreService = Depends(get_service),
    human: dict = Depends(current_human),
) -> HeartbeatResult:
    try:
        return service.heartbeat(claim_id, body.agent_id, human["id"], body.lease_seconds)
    except AgentVCSError as error:
        raise_http_error(error)


@router.post("/claims/{claim_id}/release", response_model=ReleaseResult)
def release(
    claim_id: str,
    body: ReleaseRequest,
    service: CoreService = Depends(get_service),
    human: dict = Depends(current_human),
) -> ReleaseResult:
    try:
        return service.release(claim_id, body.agent_id, human["id"], body.summary)
    except AgentVCSError as error:
        raise_http_error(error)


@router.post("/claims/{claim_id}/approve", response_model=ClaimRead)
def approve_claim(
    claim_id: str,
    service: CoreService = Depends(get_service),
    human: dict = Depends(require_admin),
) -> ClaimRead:
    try:
        return service.approve_claim(claim_id, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@router.post("/projects/{project_id}/protected-paths", status_code=status.HTTP_201_CREATED)
def add_protected_path(
    project_id: str,
    body: ProtectedPathCreate,
    service: CoreService = Depends(get_service),
    _human: dict = Depends(require_admin),
) -> dict[str, str]:
    try:
        service.add_protected_path(project_id, body.pattern)
    except AgentVCSError as error:
        raise_http_error(error)
    return {"project_id": project_id, "pattern": body.pattern, "policy": "protected"}


@router.get("/projects/{project_id}/protected-paths")
def list_protected_paths(
    project_id: str,
    service: CoreService = Depends(get_service),
    human: dict = Depends(current_human),
) -> dict[str, list[str]]:
    try:
        return {"protected_paths": service.list_protected_paths(project_id, human["id"])}
    except AgentVCSError as error:
        raise_http_error(error)


@router.get("/projects/{project_id}/members", response_model=list[ProjectMemberRead])
def list_project_members(
    project_id: str,
    service: CoreService = Depends(get_service),
    admin: dict = Depends(require_admin),
) -> list[ProjectMemberRead]:
    try:
        return service.list_project_members(project_id, admin["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@router.put(
    "/projects/{project_id}/members/{human_id}",
    response_model=ProjectMemberRead,
)
def add_project_member(
    project_id: str,
    human_id: str,
    service: CoreService = Depends(get_service),
    admin: dict = Depends(require_admin),
) -> ProjectMemberRead:
    try:
        return service.add_project_member(project_id, human_id, admin["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@router.delete(
    "/projects/{project_id}/members/{human_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def remove_project_member(
    project_id: str,
    human_id: str,
    service: CoreService = Depends(get_service),
    admin: dict = Depends(require_admin),
) -> Response:
    try:
        service.remove_project_member(project_id, human_id, admin["id"])
    except AgentVCSError as error:
        raise_http_error(error)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/contracts", response_model=ContractRead, status_code=status.HTTP_201_CREATED)
def declare_contract(
    body: ContractCreate,
    service: CoreService = Depends(get_service),
    human: dict = Depends(current_human),
) -> ContractRead:
    try:
        return service.declare_interface_change(body, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@router.get("/inbox", response_model=list[NoticeRead])
def inbox(
    project_id: str = Query(min_length=1),
    agent_id: str = Query(min_length=1),
    unread_only: bool = Query(default=True),
    mark_read: bool = Query(default=True),
    limit: int = Query(default=100, ge=1, le=500),
    service: CoreService = Depends(get_service),
    human: dict = Depends(current_human),
) -> list[NoticeRead]:
    try:
        return service.list_inbox(
            project_id,
            agent_id,
            human["id"],
            unread_only=unread_only,
            mark_read=mark_read,
            limit=limit,
        )
    except AgentVCSError as error:
        raise_http_error(error)


@router.post("/decisions", response_model=DecisionRead, status_code=status.HTTP_201_CREATED)
def log_decision(
    body: DecisionCreate,
    service: CoreService = Depends(get_service),
    human: dict = Depends(current_human),
) -> DecisionRead:
    try:
        return service.log_decision(body, human["id"])
    except AgentVCSError as error:
        raise_http_error(error)


@router.get("/events", response_model=list[EventRead])
def events(
    project_id: str = Query(min_length=1),
    since: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=2000),
    service: CoreService = Depends(get_service),
    analysis: AnalysisService = Depends(get_analysis_service),
    human: dict = Depends(current_human),
) -> list[EventRead]:
    try:
        items = service.list_events(project_id, since, limit, human_id=human["id"])
        return [
            item.model_copy(
                update={"payload": analysis.sanitize_dashboard_value(item.payload)}
            )
            for item in items
        ]
    except AgentVCSError as error:
        raise_http_error(error)
