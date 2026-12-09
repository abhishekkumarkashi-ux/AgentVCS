"""Thin REST adapters for project, agent, claim, and event services."""

import os
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from server.models.schemas import (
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
    HeartbeatRequest,
    HeartbeatResult,
    LedgerRead,
    ProjectCreate,
    ProjectMemberRead,
    ProjectRead,
    ProtectedPathCreate,
    ReleaseRequest,
    ReleaseResult,
    NoticeRead,
)
from server.integrations.github import GitHubWebhookError, parse_github_delivery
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


def current_human(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    service: CoreService = Depends(get_service),
) -> dict:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Bearer token required")
    human = service.authenticate(credentials.credentials)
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
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error


@router.get("/auth/me")
def identity(human: dict = Depends(current_human)) -> dict[str, str | bool]:
    return {
        "id": human["id"],
        "name": human["name"],
        "is_admin": bool(human["is_admin"]),
    }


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
    _admin: dict = Depends(require_admin),
) -> HumanProvisionedRead:
    try:
        human, token = service.create_human(body.name)
    except AgentVCSError as error:
        raise_http_error(error)
    return HumanProvisionedRead(**human, token=token)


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
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error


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
    human: dict = Depends(current_human),
) -> list[EventRead]:
    try:
        return service.list_events(project_id, since, limit, human_id=human["id"])
    except AgentVCSError as error:
        raise_http_error(error)
