"""Project, agent, claim, lease, and event services for Phase 1."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import secrets
import sqlite3
from typing import Any
from uuid import uuid4

from server.models.schemas import (
    AgentCreate,
    AgentRead,
    CheckResult,
    ClaimConflict,
    ClaimCreate,
    ClaimList,
    ClaimPathRead,
    ClaimRead,
    ClaimResult,
    ClaimResultStatus,
    ClaimWarning,
    ConflictOwner,
    EventRead,
    HeartbeatResult,
    ProjectCreate,
    ProjectRead,
    ReleaseResult,
)
from server.services.paths import normalize_path, normalize_policy_pattern, paths_overlap, policy_matches
from server.storage.interfaces import Repository, Transaction

DEFAULT_LEASE_SECONDS = 1800
ACTIVE_CLAIM_STATUSES = ("active",)


class AgentVCSError(Exception):
    """Base error for expected application failures."""


class NotFoundError(AgentVCSError):
    pass


class ForbiddenError(AgentVCSError):
    pass


class ConflictError(AgentVCSError):
    pass


class ClaimUnavailableError(AgentVCSError):
    pass


class DuplicateError(AgentVCSError):
    pass


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


class CoreService:
    def __init__(self, repository: Repository, clock=utc_now) -> None:
        self.repository = repository
        self.clock = clock

    def initialize(self, project_name: str, human_name: str) -> tuple[dict[str, Any], str, ProjectRead]:
        token = secrets.token_urlsafe(32)
        human_id = new_id("h")
        project_id = new_id("p")
        now = timestamp(self.clock())
        try:
            with self.repository.transaction(immediate=True) as connection:
                if connection.execute("SELECT 1 FROM humans LIMIT 1").fetchone() is not None:
                    raise DuplicateError("database already contains a human; initialization is one-time")
                if connection.execute("SELECT 1 FROM projects LIMIT 1").fetchone() is not None:
                    raise DuplicateError("database already contains a project; initialization is one-time")
                connection.execute(
                    """INSERT INTO humans (id, name, token_hash, is_admin, created_at)
                       VALUES (?, ?, ?, 1, ?)""",
                    (human_id, human_name, self.hash_token(token), now),
                )
                connection.execute(
                    """INSERT INTO projects (id, name, repo_url, default_branch, created_at)
                       VALUES (?, ?, NULL, 'main', ?)""",
                    (project_id, project_name, now),
                )
                self._append_event(
                    connection,
                    project_id,
                    "project.created",
                    None,
                    None,
                    {"name": project_name, "repo_url": None, "initialized": True},
                    now,
                )
        except sqlite3.IntegrityError as exc:
            raise DuplicateError("initial project or administrator could not be created") from exc
        human = {"id": human_id, "name": human_name, "is_admin": True}
        project = ProjectRead(
            id=project_id,
            name=project_name,
            repo_url=None,
            default_branch="main",
            created_at=now,
        )
        return human, token, project

    def create_human(self, name: str, *, is_admin: bool = False) -> tuple[dict[str, Any], str]:
        token = secrets.token_urlsafe(32)
        human_id = new_id("h")
        created_at = timestamp(self.clock())
        try:
            with self.repository.transaction(immediate=True) as connection:
                connection.execute(
                    "INSERT INTO humans (id, name, token_hash, is_admin, created_at) VALUES (?, ?, ?, ?, ?)",
                    (human_id, name, self.hash_token(token), int(is_admin), created_at),
                )
        except sqlite3.IntegrityError as exc:
            raise DuplicateError("human could not be created due to a duplicate record") from exc
        return {"id": human_id, "name": name, "is_admin": is_admin}, token

    @staticmethod
    def hash_token(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def authenticate(self, token: str) -> dict[str, Any] | None:
        with self.repository.read() as connection:
            row = connection.execute(
                "SELECT id, name, is_admin FROM humans WHERE token_hash = ?",
                (self.hash_token(token),),
            ).fetchone()
        return dict(row) if row else None

    def create_project(self, request: ProjectCreate) -> ProjectRead:
        project_id = new_id("p")
        created_at = timestamp(self.clock())
        try:
            with self.repository.transaction(immediate=True) as connection:
                connection.execute(
                    """INSERT INTO projects (id, name, repo_url, default_branch, created_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    (project_id, request.name, request.repo_url, request.default_branch, created_at),
                )
                self._append_event(
                    connection,
                    project_id,
                    "project.created",
                    None,
                    None,
                    {"name": request.name, "repo_url": request.repo_url},
                    created_at,
                )
        except sqlite3.IntegrityError as exc:
            raise DuplicateError("a project with this name and repository URL already exists") from exc
        return ProjectRead(
            id=project_id,
            name=request.name,
            repo_url=request.repo_url,
            default_branch=request.default_branch,
            created_at=created_at,
        )

    def register_agent(self, request: AgentCreate, human_id: str) -> AgentRead:
        now = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as connection:
            project = connection.execute("SELECT id FROM projects WHERE id = ?", (request.project_id,)).fetchone()
            if project is None:
                raise NotFoundError(f"project {request.project_id!r} does not exist")
            existing = connection.execute(
                """SELECT id, project_id, human_id, tool, label, last_seen
                   FROM agents WHERE project_id = ? AND human_id = ? AND tool = ? AND label = ?""",
                (request.project_id, human_id, request.tool, request.label),
            ).fetchone()
            if existing is not None:
                connection.execute("UPDATE agents SET last_seen = ? WHERE id = ?", (now, existing["id"]))
                self._append_event(
                    connection,
                    request.project_id,
                    "agent.session",
                    existing["id"],
                    None,
                    {"tool": request.tool, "label": request.label, "refreshed": True},
                    now,
                )
                return AgentRead(**{**dict(existing), "last_seen": now})
            agent_id = new_id("a")
            connection.execute(
                """INSERT INTO agents (id, project_id, human_id, tool, label, last_seen)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (agent_id, request.project_id, human_id, request.tool, request.label, now),
            )
            self._append_event(
                connection,
                request.project_id,
                "agent.session",
                agent_id,
                None,
                {"tool": request.tool, "label": request.label, "refreshed": False},
                now,
            )
            return AgentRead(
                id=agent_id,
                project_id=request.project_id,
                human_id=human_id,
                tool=request.tool,
                label=request.label,
                last_seen=now,
            )

    def add_protected_path(self, project_id: str, pattern: str) -> None:
        pattern = normalize_policy_pattern(pattern)
        now = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as connection:
            self._require_project(connection, project_id)
            try:
                connection.execute(
                    "INSERT INTO path_policies (project_id, pattern, policy) VALUES (?, ?, 'protected')",
                    (project_id, pattern),
                )
            except sqlite3.IntegrityError as exc:
                raise DuplicateError(f"protected path {pattern!r} is already configured") from exc
            self._append_event(
                connection,
                project_id,
                "path.protected",
                None,
                None,
                {"pattern": pattern},
                now,
            )

    def list_protected_paths(self, project_id: str) -> list[str]:
        with self.repository.read() as connection:
            self._require_project(connection, project_id)
            rows = connection.execute(
                "SELECT pattern FROM path_policies WHERE project_id = ? ORDER BY pattern",
                (project_id,),
            ).fetchall()
        return [row["pattern"] for row in rows]

    def claim(self, request: ClaimCreate, human_id: str) -> ClaimResult:
        now = self.clock()
        now_text = timestamp(now)
        expires_at = timestamp(now + timedelta(seconds=request.lease_seconds))
        with self.repository.transaction(immediate=True) as connection:
            self._require_agent(connection, request.project_id, request.agent_id, human_id)
            connection.execute(
                "UPDATE agents SET last_seen = ? WHERE id = ?",
                (now_text, request.agent_id),
            )
            self._expire_claims(connection, request.project_id, now_text)
            policies = [
                row["pattern"]
                for row in connection.execute(
                    "SELECT pattern FROM path_policies WHERE project_id = ?",
                    (request.project_id,),
                ).fetchall()
            ]
            pending_paths = [
                path for path in request.paths
                if any(policy_matches(pattern, path) for pattern in policies)
            ]

            active = self._active_paths(connection, request.project_id)
            conflicts: list[ClaimConflict] = []
            warnings: list[ClaimWarning] = []
            pending_notices: list[tuple[str, str, str]] = []
            for requested_path in request.paths:
                for held in active:
                    if held["agent_id"] == request.agent_id or not paths_overlap(requested_path, held["path"]):
                        continue
                    if request.mode == "exclusive" and held["mode"] == "exclusive":
                        conflicts.append(
                            ClaimConflict(
                                path=requested_path,
                                held_by=ConflictOwner(
                                    agent=held["agent_id"],
                                    human=held["human_name"],
                                    tool=held["tool"],
                                    label=held["label"],
                                    intent=held["intent"],
                                    lease_expires_at=held["lease_expires_at"],
                                ),
                            )
                        )
                    elif request.mode != "shared" or held["mode"] != "shared":
                        kind = (
                            "shared_dependents"
                            if request.mode == "exclusive" and held["mode"] == "shared"
                            else "exclusive_owner"
                        )
                        warning = ClaimWarning(
                            kind=kind,
                            path=requested_path,
                            agents=[held["agent_id"]],
                        )
                        if warning not in warnings:
                            warnings.append(warning)
                        if request.mode == "exclusive" and held["mode"] == "shared":
                            pending_notices.append(
                                (held["agent_id"], requested_path, held["claim_id"])
                            )

            if conflicts:
                self._append_event(
                    connection,
                    request.project_id,
                    "claim.contested",
                    request.agent_id,
                    None,
                    {
                        "paths": request.paths,
                        "mode": request.mode.value,
                        "conflicts": [conflict.model_dump(mode="json") for conflict in conflicts],
                    },
                    now_text,
                )
                return ClaimResult(
                    status=ClaimResultStatus.CONTESTED,
                    conflicts=conflicts,
                    warnings=warnings,
                    suggestion="Choose non-overlapping paths or ask the claim owner before editing.",
                )

            active_agent_claims = connection.execute(
                """SELECT c.id, c.lease_expires_at
                   FROM claims c WHERE c.project_id = ? AND c.agent_id = ? AND c.status = 'active'
                   ORDER BY c.created_at""",
                (request.project_id, request.agent_id),
            ).fetchall()
            matching_claim_ids: list[str] = []
            for claim_row in active_agent_claims:
                claim_paths = connection.execute(
                    "SELECT path, mode FROM claim_paths WHERE claim_id = ?",
                    (claim_row["id"],),
                ).fetchall()
                if any(
                    paths_overlap(requested, current["path"])
                    for requested in request.paths
                    for current in claim_paths
                ):
                    matching_claim_ids.append(claim_row["id"])

            existing_claim_id = matching_claim_ids[0] if matching_claim_ids else None
            claim_id = existing_claim_id or new_id("c")
            reused = existing_claim_id is not None
            if reused:
                connection.execute(
                    """UPDATE claims SET intent = ?, task = ?, branch = ?, base_sha = ?,
                       lease_expires_at = ? WHERE id = ?""",
                    (
                        request.intent,
                        request.task,
                        request.branch,
                        request.base_sha,
                        expires_at,
                        claim_id,
                    ),
                )
                for merged_claim_id in matching_claim_ids[1:]:
                    previous_paths = connection.execute(
                        "SELECT path, mode FROM claim_paths WHERE claim_id = ?",
                        (merged_claim_id,),
                    ).fetchall()
                    for previous_path in previous_paths:
                        connection.execute(
                            """INSERT INTO claim_paths (claim_id, path, mode) VALUES (?, ?, ?)
                               ON CONFLICT(claim_id, path) DO NOTHING""",
                            (claim_id, previous_path["path"], previous_path["mode"]),
                        )
                    connection.execute(
                        """UPDATE claims SET status = 'done', released_at = ?, summary = ?
                           WHERE id = ?""",
                        (now_text, f"Merged into {claim_id}", merged_claim_id),
                    )
                    self._append_event(
                        connection,
                        request.project_id,
                        "claim.merged",
                        request.agent_id,
                        merged_claim_id,
                        {"merged_into": claim_id},
                        now_text,
                    )
            else:
                status = "pending_approval" if pending_paths else "active"
                connection.execute(
                    """INSERT INTO claims (
                           id, project_id, agent_id, branch, base_sha, task, intent, status,
                           lease_expires_at, created_at
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        claim_id,
                        request.project_id,
                        request.agent_id,
                        request.branch,
                        request.base_sha,
                        request.task,
                        request.intent,
                        status,
                        expires_at,
                        now_text,
                    ),
                )

            for path in request.paths:
                connection.execute(
                    """INSERT INTO claim_paths (claim_id, path, mode) VALUES (?, ?, ?)
                       ON CONFLICT(claim_id, path) DO UPDATE SET mode = excluded.mode""",
                    (claim_id, path, request.mode.value),
                )

            if pending_paths:
                connection.execute(
                    "UPDATE claims SET status = 'pending_approval' WHERE id = ?",
                    (claim_id,),
                )
                self._append_event(
                    connection,
                    request.project_id,
                    "claim.approval_requested",
                    request.agent_id,
                    claim_id,
                    {"protected_paths": pending_paths},
                    now_text,
                )
                self._append_event(
                    connection,
                    request.project_id,
                    "claim.protected_rejected",
                    request.agent_id,
                    claim_id,
                    {"protected_paths": pending_paths, "reason": "human approval required"},
                    now_text,
                )
                return ClaimResult(
                    status=ClaimResultStatus.NEEDS_APPROVAL,
                    claim_id=claim_id,
                    warnings=warnings,
                    suggestion="Wait for a project administrator to approve this protected-path claim.",
                    reused=reused,
                )

            self._append_event(
                connection,
                request.project_id,
                "claim.created" if not reused else "claim.renewed",
                request.agent_id,
                claim_id,
                {
                    "paths": request.paths,
                    "mode": request.mode.value,
                    "intent": request.intent,
                    "lease_expires_at": expires_at,
                    "reused": reused,
                    "warnings": [warning.model_dump(mode="json") for warning in warnings],
                },
                now_text,
            )
            if not reused:
                self._take_over_stale_claims(connection, request.project_id, claim_id, request.paths, now_text)
            for target_agent, affected_path, affected_claim in pending_notices:
                self._create_notice(
                    connection,
                    request.project_id,
                    target_agent,
                    "claim_overlap",
                    {
                        "path": affected_path,
                        "claim_id": affected_claim,
                        "intent": request.intent,
                    },
                    now_text,
                )
            return ClaimResult(
                status=ClaimResultStatus.GRANTED_WITH_WARNINGS if warnings else ClaimResultStatus.GRANTED,
                claim_id=claim_id,
                warnings=warnings,
                reused=reused,
            )

    def check(
        self,
        project_id: str,
        paths: list[str],
        mode: str,
        agent_id: str | None = None,
        human_id: str | None = None,
    ) -> CheckResult:
        paths = [normalize_path(path) for path in paths]
        if not paths:
            raise ValueError("at least one path is required")
        if mode not in ("exclusive", "shared"):
            raise ValueError("claim mode must be 'exclusive' or 'shared'")
        now_text = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as connection:
            self._require_project(connection, project_id)
            if agent_id is not None:
                if human_id is None:
                    raise ForbiddenError("human identity is required when checking as an agent")
                self._require_agent(connection, project_id, agent_id, human_id)
            self._expire_claims(connection, project_id, now_text)
            policies = [
                row["pattern"]
                for row in connection.execute(
                    "SELECT pattern FROM path_policies WHERE project_id = ?",
                    (project_id,),
                ).fetchall()
            ]
            protected = any(
                policy_matches(pattern, path)
                for pattern in policies
                for path in paths
            )
            conflicts: list[ClaimConflict] = []
            warnings: list[ClaimWarning] = []
            for requested_path in paths:
                for held in self._active_paths(connection, project_id):
                    if (agent_id is not None and held["agent_id"] == agent_id) or not paths_overlap(
                        requested_path, held["path"]
                    ):
                        continue
                    if mode == "exclusive" and held["mode"] == "exclusive":
                        conflicts.append(
                            ClaimConflict(
                                path=requested_path,
                                held_by=ConflictOwner(
                                    agent=held["agent_id"],
                                    human=held["human_name"],
                                    tool=held["tool"],
                                    label=held["label"],
                                    intent=held["intent"],
                                    lease_expires_at=held["lease_expires_at"],
                                ),
                            )
                        )
                    elif mode != "shared" or held["mode"] != "shared":
                        kind = "shared_dependents" if mode == "exclusive" else "exclusive_owner"
                        warning = ClaimWarning(kind=kind, path=requested_path, agents=[held["agent_id"]])
                        if warning not in warnings:
                            warnings.append(warning)
            return CheckResult(
                allowed=not conflicts and not protected,
                conflicts=conflicts,
                warnings=warnings,
                needs_approval=protected,
            )

    def heartbeat(self, claim_id: str, agent_id: str, human_id: str, lease_seconds: int) -> HeartbeatResult:
        now = self.clock()
        now_text = timestamp(now)
        expires_at = timestamp(now + timedelta(seconds=lease_seconds))
        with self.repository.transaction(immediate=True) as connection:
            row = connection.execute(
                "SELECT * FROM claims WHERE id = ?",
                (claim_id,),
            ).fetchone()
            if row is None:
                raise NotFoundError(f"claim {claim_id!r} does not exist")
            self._require_agent(connection, row["project_id"], agent_id, human_id)
            self._expire_claims(connection, row["project_id"], now_text)
            row = connection.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
            if row["agent_id"] != agent_id:
                raise ForbiddenError("only the claim owner may renew this lease")
            if row["status"] != "active":
                raise ClaimUnavailableError(f"cannot renew a {row['status']} claim")
            connection.execute(
                "UPDATE claims SET lease_expires_at = ? WHERE id = ?",
                (expires_at, claim_id),
            )
            connection.execute("UPDATE agents SET last_seen = ? WHERE id = ?", (now_text, agent_id))
            self._append_event(
                connection,
                row["project_id"],
                "claim.renewed",
                agent_id,
                claim_id,
                {"lease_expires_at": expires_at},
                now_text,
            )
            return HeartbeatResult(
                claim_id=claim_id,
                status="active",
                lease_expires_at=expires_at,
            )

    def release(self, claim_id: str, agent_id: str, human_id: str, summary: str) -> ReleaseResult:
        now_text = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as connection:
            row = connection.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
            if row is None:
                raise NotFoundError(f"claim {claim_id!r} does not exist")
            self._require_agent(connection, row["project_id"], agent_id, human_id)
            self._expire_claims(connection, row["project_id"], now_text)
            row = connection.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
            if row["agent_id"] != agent_id:
                raise ForbiddenError("only the claim owner may release this claim")
            if row["status"] == "done":
                return ReleaseResult(
                    claim_id=claim_id,
                    status="done",
                    released_at=row["released_at"],
                    already_released=True,
                )
            if row["status"] != "active":
                raise ClaimUnavailableError(f"cannot release a {row['status']} claim")
            connection.execute(
                """UPDATE claims SET status = 'done', released_at = ?, summary = ?
                   WHERE id = ?""",
                (now_text, summary, claim_id),
            )
            connection.execute("UPDATE agents SET last_seen = ? WHERE id = ?", (now_text, agent_id))
            self._append_event(
                connection,
                row["project_id"],
                "claim.released",
                agent_id,
                claim_id,
                {"summary": summary},
                now_text,
            )
            return ReleaseResult(claim_id=claim_id, status="done", released_at=now_text)

    def approve_claim(self, claim_id: str, admin_human_id: str) -> ClaimRead:
        now_text = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as connection:
            self._require_admin(connection, admin_human_id)
            row = connection.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
            if row is None:
                raise NotFoundError(f"claim {claim_id!r} does not exist")
            self._expire_claims(connection, row["project_id"], now_text)
            row = connection.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
            if row["status"] != "pending_approval":
                raise ConflictError(f"claim is {row['status']}; only pending claims can be approved")
            claim_paths = connection.execute(
                "SELECT path, mode FROM claim_paths WHERE claim_id = ?",
                (claim_id,),
            ).fetchall()
            for requested in claim_paths:
                if requested["mode"] == "exclusive":
                    for held in self._active_paths(connection, row["project_id"]):
                        if held["agent_id"] != row["agent_id"] and held["mode"] == "exclusive" and paths_overlap(
                            requested["path"], held["path"]
                        ):
                            raise ConflictError(
                                f"cannot approve: {requested['path']!r} is exclusively claimed by {held['agent_id']}"
                            )
            connection.execute("UPDATE claims SET status = 'active' WHERE id = ?", (claim_id,))
            self._append_event(
                connection,
                row["project_id"],
                "claim.approved",
                row["agent_id"],
                claim_id,
                {"approved_by": admin_human_id},
                now_text,
            )
            return self._claim_by_id(connection, claim_id)

    def list_claims(self, project_id: str, statuses: list[str] | None = None) -> ClaimList:
        now_text = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as connection:
            self._require_project(connection, project_id)
            self._expire_claims(connection, project_id, now_text)
            if statuses:
                allowed = {"active", "stale", "done", "abandoned", "pending_approval"}
                if any(status not in allowed for status in statuses):
                    raise ValueError("unknown claim status")
                placeholders = ",".join("?" for _ in statuses)
                rows = connection.execute(
                    f"SELECT id FROM claims WHERE project_id = ? AND status IN ({placeholders}) ORDER BY created_at, id",
                    (project_id, *statuses),
                ).fetchall()
            else:
                rows = connection.execute(
                    """SELECT id FROM claims WHERE project_id = ? AND status = 'active'
                       ORDER BY created_at, id""",
                    (project_id,),
                ).fetchall()
            return ClaimList(claims=[self._claim_by_id(connection, row["id"]) for row in rows])

    def list_events(self, project_id: str, since: int = 0, limit: int = 500) -> list[EventRead]:
        if since < 0 or limit < 1:
            raise ValueError("event cursor must be non-negative and limit must be positive")
        with self.repository.read() as connection:
            self._require_project(connection, project_id)
            rows = connection.execute(
                """SELECT seq, project_id, type, agent_id, claim_id, payload_json, ts
                   FROM events WHERE project_id = ? AND seq > ? ORDER BY seq LIMIT ?""",
                (project_id, since, limit),
            ).fetchall()
        return [
            EventRead(
                seq=row["seq"],
                project_id=row["project_id"],
                type=row["type"],
                agent_id=row["agent_id"],
                claim_id=row["claim_id"],
                payload=json.loads(row["payload_json"]),
                ts=row["ts"],
            )
            for row in rows
        ]

    def _expire_claims(self, connection: Transaction, project_id: str, now_text: str) -> None:
        expired = connection.execute(
            """SELECT id, agent_id FROM claims
               WHERE project_id = ? AND status IN ('active', 'pending_approval')
                 AND lease_expires_at <= ?""",
            (project_id, now_text),
        ).fetchall()
        for row in expired:
            connection.execute("UPDATE claims SET status = 'stale' WHERE id = ?", (row["id"],))
            self._append_event(
                connection,
                project_id,
                "claim.stale",
                row["agent_id"],
                row["id"],
                {"reason": "lease expired"},
                now_text,
            )

    def _take_over_stale_claims(
        self,
        connection: Transaction,
        project_id: str,
        new_claim_id: str,
        requested_paths: list[str],
        now_text: str,
    ) -> None:
        stale = connection.execute(
            """SELECT DISTINCT c.id, c.agent_id FROM claims c
               JOIN claim_paths cp ON cp.claim_id = c.id
               WHERE c.project_id = ? AND c.status = 'stale'""",
            (project_id,),
        ).fetchall()
        for row in stale:
            paths = connection.execute(
                "SELECT path FROM claim_paths WHERE claim_id = ?",
                (row["id"],),
            ).fetchall()
            if not any(paths_overlap(path, old["path"]) for path in requested_paths for old in paths):
                continue
            connection.execute("UPDATE claims SET status = 'abandoned' WHERE id = ?", (row["id"],))
            self._append_event(
                connection,
                project_id,
                "claim.abandoned",
                row["agent_id"],
                row["id"],
                {"reason": "taken over by a new claim", "taken_over_by": new_claim_id},
                now_text,
            )
            self._create_notice(
                connection,
                project_id,
                row["agent_id"],
                "claim_taken_over",
                {"claim_id": row["id"], "taken_over_by": new_claim_id},
                now_text,
            )

    def _active_paths(self, connection: Transaction, project_id: str) -> list[dict[str, Any]]:
        rows = connection.execute(
            """SELECT c.id AS claim_id, c.agent_id, c.intent, c.lease_expires_at,
                      cp.path, cp.mode, h.name AS human_name, a.tool, a.label
               FROM claims c
               JOIN claim_paths cp ON cp.claim_id = c.id
               JOIN agents a ON a.id = c.agent_id
               JOIN humans h ON h.id = a.human_id
               WHERE c.project_id = ? AND c.status = 'active'""",
            (project_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def _claim_by_id(self, connection: Transaction, claim_id: str) -> ClaimRead:
        row = connection.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"claim {claim_id!r} does not exist")
        paths = connection.execute(
            "SELECT path, mode FROM claim_paths WHERE claim_id = ? ORDER BY path",
            (claim_id,),
        ).fetchall()
        return ClaimRead(
            **dict(row),
            paths=[ClaimPathRead(path=path["path"], mode=path["mode"]) for path in paths],
        )

    def _require_project(self, connection: Transaction, project_id: str) -> None:
        if connection.execute("SELECT 1 FROM projects WHERE id = ?", (project_id,)).fetchone() is None:
            raise NotFoundError(f"project {project_id!r} does not exist")

    def _require_agent(
        self,
        connection: Transaction,
        project_id: str,
        agent_id: str,
        human_id: str,
    ) -> dict[str, Any]:
        row = connection.execute(
            "SELECT * FROM agents WHERE id = ? AND project_id = ?",
            (agent_id, project_id),
        ).fetchone()
        if row is None:
            raise NotFoundError(f"agent {agent_id!r} does not exist in project {project_id!r}")
        if row["human_id"] != human_id:
            raise ForbiddenError("agent belongs to a different human")
        return dict(row)

    def _require_admin(self, connection: Transaction, human_id: str) -> None:
        row = connection.execute("SELECT is_admin FROM humans WHERE id = ?", (human_id,)).fetchone()
        if row is None:
            raise NotFoundError("human does not exist")
        if not row["is_admin"]:
            raise ForbiddenError("project administrator privileges are required")

    @staticmethod
    def _append_event(
        connection: Transaction,
        project_id: str,
        event_type: str,
        agent_id: str | None,
        claim_id: str | None,
        payload: dict[str, Any],
        event_time: str,
    ) -> int:
        cursor = connection.execute(
            """INSERT INTO events (project_id, type, agent_id, claim_id, payload_json, ts)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (project_id, event_type, agent_id, claim_id, json.dumps(payload, sort_keys=True), event_time),
        )
        return int(cursor.lastrowid)

    def _create_notice(
        self,
        connection: Transaction,
        project_id: str,
        target_agent: str,
        kind: str,
        payload: dict[str, Any],
        event_time: str,
    ) -> None:
        connection.execute(
            """INSERT INTO notices (id, project_id, to_agent, kind, payload_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (new_id("n"), project_id, target_agent, kind, json.dumps(payload, sort_keys=True), event_time),
        )
        self._append_event(
            connection,
            project_id,
            "notice.created",
            target_agent,
            None,
            {"kind": kind, **payload},
            event_time,
        )
