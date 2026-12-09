"""GitHub webhook signature, replay, and payload validation."""

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import json
import re
from typing import Mapping
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError


_MAX_PAYLOAD_BYTES = 25 * 1024 * 1024
_MAX_TIMESTAMP_SKEW_SECONDS = 300


class GitHubWebhookError(ValueError):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class GitHubDelivery:
    delivery_id: str
    event_type: str
    repository: str
    payload_sha256: str
    branch: str | None
    action: str | None = None
    merged: bool = False
    pull_request_number: int | None = None


class _RepositoryPayload(BaseModel):
    full_name: str = Field(min_length=3, max_length=400)
    model_config = ConfigDict(extra="allow")


class _PushPayload(BaseModel):
    repository: _RepositoryPayload
    ref: str = Field(min_length=1, max_length=1000)
    deleted: bool = False
    model_config = ConfigDict(extra="allow")


class _DeletePayload(BaseModel):
    repository: _RepositoryPayload
    ref: str = Field(min_length=1, max_length=1000)
    ref_type: str
    model_config = ConfigDict(extra="allow")


class _PullRequestBranch(BaseModel):
    ref: str = Field(min_length=1, max_length=1000)
    repo: _RepositoryPayload | None = None
    model_config = ConfigDict(extra="allow")


class _PullRequestDetails(BaseModel):
    number: int = Field(ge=1)
    merged: bool = False
    head: _PullRequestBranch
    base: _PullRequestBranch
    model_config = ConfigDict(extra="allow")


class _PullRequestPayload(BaseModel):
    repository: _RepositoryPayload
    action: str = Field(min_length=1, max_length=100)
    pull_request: _PullRequestDetails
    model_config = ConfigDict(extra="allow")


def parse_github_delivery(
    headers: Mapping[str, str],
    raw_body: bytes,
    secret: str | None,
    *,
    now: datetime | None = None,
) -> GitHubDelivery:
    if not secret:
        raise GitHubWebhookError(503, "GitHub webhook secret is not configured")
    if len(raw_body) > _MAX_PAYLOAD_BYTES:
        raise GitHubWebhookError(413, "GitHub webhook payload exceeds the 25 MiB limit")

    signature = headers.get("x-hub-signature-256", "")
    expected = "sha256=" + hmac.new(
        secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    if not signature or not hmac.compare_digest(expected, signature):
        raise GitHubWebhookError(401, "invalid GitHub webhook signature")

    delivery_id = headers.get("x-github-delivery", "")
    try:
        parsed_delivery_id = UUID(delivery_id)
    except (ValueError, AttributeError) as error:
        raise GitHubWebhookError(400, "X-GitHub-Delivery must be a UUID") from error
    if str(parsed_delivery_id) != delivery_id.lower():
        raise GitHubWebhookError(400, "X-GitHub-Delivery must use canonical UUID syntax")

    timestamp_header = headers.get("x-agentvcs-timestamp")
    if timestamp_header is not None:
        try:
            request_timestamp = int(timestamp_header)
        except ValueError as error:
            raise GitHubWebhookError(400, "X-AgentVCS-Timestamp must be Unix seconds") from error
        current_time = (now or datetime.now(timezone.utc)).timestamp()
        if abs(current_time - request_timestamp) > _MAX_TIMESTAMP_SKEW_SECONDS:
            raise GitHubWebhookError(400, "webhook timestamp is outside the allowed five-minute window")

    event_type = headers.get("x-github-event", "")
    if event_type not in {"push", "pull_request", "delete"}:
        raise GitHubWebhookError(422, "unsupported GitHub event type")

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise GitHubWebhookError(400, "webhook body must be valid UTF-8 JSON") from error
    if not isinstance(payload, dict):
        raise GitHubWebhookError(400, "webhook body must be a JSON object")

    try:
        if event_type == "push":
            parsed = _PushPayload.model_validate(payload)
            branch = _branch_from_ref(parsed.ref)
            if parsed.deleted:
                event_type = "delete"
            action = None
            merged = False
            pull_request_number = None
        elif event_type == "delete":
            parsed = _DeletePayload.model_validate(payload)
            branch = _validate_branch(parsed.ref) if parsed.ref_type == "branch" else None
            action = None
            merged = False
            pull_request_number = None
        else:
            parsed = _PullRequestPayload.model_validate(payload)
            if parsed.pull_request.base.repo is None:
                raise GitHubWebhookError(422, "pull request payload is missing its base repository")
            if (
                parsed.pull_request.base.repo.full_name.casefold()
                != parsed.repository.full_name.casefold()
            ):
                raise GitHubWebhookError(422, "pull request base repository does not match the event repository")
            branch = _validate_branch(parsed.pull_request.head.ref)
            action = parsed.action
            merged = parsed.pull_request.merged
            pull_request_number = parsed.pull_request.number
    except ValidationError as error:
        raise GitHubWebhookError(422, "invalid payload shape for the declared GitHub event") from error

    repository = parsed.repository.full_name
    if not re.fullmatch(r"[^/\s]+/[^/\s]+", repository):
        raise GitHubWebhookError(422, "repository.full_name must be an owner/repository name")
    return GitHubDelivery(
        delivery_id=str(parsed_delivery_id),
        event_type=event_type,
        repository=repository,
        payload_sha256=hashlib.sha256(raw_body).hexdigest(),
        branch=branch,
        action=action,
        merged=merged,
        pull_request_number=pull_request_number,
    )


def _branch_from_ref(ref: str) -> str | None:
    prefix = "refs/heads/"
    if not ref.startswith(prefix):
        return None
    return _validate_branch(ref[len(prefix) :])


def _validate_branch(branch: str) -> str:
    if (
        not branch
        or len(branch) > 255
        or branch.startswith("/")
        or branch.endswith("/")
        or branch.endswith(".")
        or "//" in branch
        or ".." in branch
        or "@{" in branch
        or re.search(r"[\x00-\x20\x7f~^:?*\\\[]", branch)
    ):
        raise GitHubWebhookError(422, "invalid branch name in GitHub payload")
    if any(segment.startswith(".") or segment.endswith(".lock") for segment in branch.split("/")):
        raise GitHubWebhookError(422, "invalid branch name in GitHub payload")
    return branch
