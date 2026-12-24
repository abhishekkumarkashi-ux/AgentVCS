"""Project, agent, claim, lease, and event services for Phase 1."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import secrets
import sqlite3
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from server.analysis.graph import blast_radius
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
    ContractCreate,
    ContractRead,
    DecisionCreate,
    DecisionRead,
    EventRead,
    HeartbeatResult,
    ProjectMemberRead,
    ProjectCreate,
    ProjectRead,
    ReleaseResult,
    NoticeRead,
)
from server.services.paths import normalize_path, normalize_policy_pattern, paths_overlap, policy_matches
from server.storage.interfaces import DatabaseIntegrityError, Repository, Transaction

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
        token_id = new_id("tok")
        token_hash = self.hash_token(token)
        token_prefix = self._token_prefix(token)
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
                    (human_id, human_name, token_hash, now),
                )
                connection.execute(
                    """INSERT INTO human_tokens (
                           id, human_id, label, token_hash, token_prefix, created_by, created_at
                       ) VALUES (?, ?, 'initial', ?, ?, ?, ?)""",
                    (token_id, human_id, token_hash, token_prefix, human_id, now),
                )
                connection.execute(
                    """INSERT INTO projects (id, name, repo_url, default_branch, created_at)
                       VALUES (?, ?, NULL, 'main', ?)""",
                    (project_id, project_name, now),
                )
                connection.execute(
                    """INSERT INTO project_members (project_id, human_id, granted_by, granted_at)
                       VALUES (?, ?, ?, ?)""",
                    (project_id, human_id, human_id, now),
                )
                self._append_auth_audit(
                    connection,
                    "token.created",
                    human_id,
                    human_id,
                    token_id,
                    {"label": "initial", "initial_admin": True},
                    now,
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
        except (sqlite3.IntegrityError, DatabaseIntegrityError) as exc:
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

    def create_human(
        self,
        name: str,
        *,
        is_admin: bool = False,
        created_by: str | None = None,
    ) -> tuple[dict[str, Any], str]:
        token = secrets.token_urlsafe(32)
        token_id = new_id("tok")
        token_hash = self.hash_token(token)
        token_prefix = self._token_prefix(token)
        human_id = new_id("h")
        created_at = timestamp(self.clock())
        try:
            with self.repository.transaction(immediate=True) as connection:
                connection.execute(
                    "INSERT INTO humans (id, name, token_hash, is_admin, created_at) VALUES (?, ?, ?, ?, ?)",
                    (human_id, name, token_hash, int(is_admin), created_at),
                )
                connection.execute(
                    """INSERT INTO human_tokens (
                           id, human_id, label, token_hash, token_prefix, created_by, created_at
                       ) VALUES (?, ?, 'initial', ?, ?, ?, ?)""",
                    (token_id, human_id, token_hash, token_prefix, created_by or human_id, created_at),
                )
                self._append_auth_audit(
                    connection,
                    "human.created",
                    created_by,
                    human_id,
                    token_id,
                    {"is_admin": bool(is_admin)},
                    created_at,
                )
                self._append_auth_audit(
                    connection,
                    "token.created",
                    created_by,
                    human_id,
                    token_id,
                    {"label": "initial"},
                    created_at,
                )
        except (sqlite3.IntegrityError, DatabaseIntegrityError) as exc:
            raise DuplicateError("human could not be created due to a duplicate record") from exc
        return {"id": human_id, "name": name, "is_admin": is_admin}, token

    @staticmethod
    def hash_token(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    @staticmethod
    def _token_prefix(token: str) -> str:
        return token[:8] if len(token) >= 8 else token

    def authenticate(self, token: str) -> dict[str, Any] | None:
        token_hash = self.hash_token(token)
        with self.repository.read() as connection:
            row = connection.execute(
                """SELECT h.id, h.name, h.is_admin, ht.id AS token_id
                   FROM human_tokens ht
                   JOIN humans h ON h.id = ht.human_id
                   WHERE ht.token_hash = ? AND ht.revoked_at IS NULL""",
                (token_hash,),
            ).fetchone()
        return dict(row) if row else None

    def session_human(self, token_id: str) -> dict[str, Any] | None:
        """Recheck revocation and current privileges on every browser request."""
        with self.repository.read() as connection:
            row = connection.execute(
                """SELECT h.id, h.name, h.is_admin, ht.id AS token_id
                   FROM human_tokens ht JOIN humans h ON h.id = ht.human_id
                   WHERE ht.id = ? AND ht.revoked_at IS NULL""",
                (token_id,),
            ).fetchone()
        return dict(row) if row else None

    def list_humans(self, requester_id: str) -> list[dict[str, Any]]:
        with self.repository.read() as connection:
            self._require_admin(connection, requester_id)
            rows = connection.execute(
                """SELECT h.id, h.name, h.is_admin, h.created_at,
                          COUNT(CASE WHEN ht.revoked_at IS NULL THEN 1 END) AS active_token_count
                   FROM humans h
                   LEFT JOIN human_tokens ht ON ht.human_id = h.id
                   GROUP BY h.id, h.name, h.is_admin, h.created_at
                   ORDER BY h.created_at, h.id"""
            ).fetchall()
        return [
            {
                "id": row["id"],
                "name": row["name"],
                "is_admin": bool(row["is_admin"]),
                "created_at": row["created_at"],
                "active_token_count": int(row["active_token_count"]),
            }
            for row in rows
        ]

    def list_human_tokens(self, target_human_id: str, requester_id: str) -> list[dict[str, Any]]:
        with self.repository.read() as connection:
            self._require_admin(connection, requester_id)
            self._require_human(connection, target_human_id)
            rows = connection.execute(
                """SELECT id, human_id, label, token_prefix, created_by, created_at,
                          revoked_at, revoked_by, revoke_reason
                   FROM human_tokens
                   WHERE human_id = ?
                   ORDER BY created_at DESC, id DESC""",
                (target_human_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def create_human_token(
        self,
        target_human_id: str,
        label: str,
        actor_human_id: str,
    ) -> tuple[dict[str, Any], str]:
        token = secrets.token_urlsafe(32)
        token_id = new_id("tok")
        token_hash = self.hash_token(token)
        token_prefix = self._token_prefix(token)
        now_text = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as connection:
            self._require_admin(connection, actor_human_id)
            self._require_human(connection, target_human_id)
            connection.execute(
                """INSERT INTO human_tokens (
                       id, human_id, label, token_hash, token_prefix, created_by, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (token_id, target_human_id, label, token_hash, token_prefix, actor_human_id, now_text),
            )
            self._append_auth_audit(
                connection,
                "token.created",
                actor_human_id,
                target_human_id,
                token_id,
                {"label": label},
                now_text,
            )
            row = connection.execute(
                """SELECT id, human_id, label, token_prefix, created_by, created_at,
                          revoked_at, revoked_by, revoke_reason
                   FROM human_tokens WHERE id = ?""",
                (token_id,),
            ).fetchone()
        return dict(row), token

    def rotate_human_token(
        self,
        target_human_id: str,
        label: str,
        actor_human_id: str,
        *,
        reason: str = "rotated",
    ) -> tuple[dict[str, Any], str, list[str]]:
        token = secrets.token_urlsafe(32)
        token_id = new_id("tok")
        token_hash = self.hash_token(token)
        token_prefix = self._token_prefix(token)
        now_text = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as connection:
            self._require_admin(connection, actor_human_id)
            self._require_human(connection, target_human_id)
            active_rows = connection.execute(
                """SELECT id FROM human_tokens
                   WHERE human_id = ? AND revoked_at IS NULL
                   ORDER BY created_at, id""",
                (target_human_id,),
            ).fetchall()
            revoked_ids = [row["id"] for row in active_rows]
            for old_id in revoked_ids:
                connection.execute(
                    """UPDATE human_tokens
                       SET revoked_at = ?, revoked_by = ?, revoke_reason = ?
                       WHERE id = ?""",
                    (now_text, actor_human_id, reason, old_id),
                )
                self._append_auth_audit(
                    connection,
                    "token.revoked",
                    actor_human_id,
                    target_human_id,
                    old_id,
                    {"reason": reason, "replaced_by": token_id},
                    now_text,
                )
            connection.execute(
                """INSERT INTO human_tokens (
                       id, human_id, label, token_hash, token_prefix, created_by, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (token_id, target_human_id, label, token_hash, token_prefix, actor_human_id, now_text),
            )
            connection.execute(
                "UPDATE humans SET token_hash = ? WHERE id = ?",
                (token_hash, target_human_id),
            )
            self._append_auth_audit(
                connection,
                "token.rotated",
                actor_human_id,
                target_human_id,
                token_id,
                {"label": label, "reason": reason, "revoked_token_ids": revoked_ids},
                now_text,
            )
            row = connection.execute(
                """SELECT id, human_id, label, token_prefix, created_by, created_at,
                          revoked_at, revoked_by, revoke_reason
                   FROM human_tokens WHERE id = ?""",
                (token_id,),
            ).fetchone()
        return dict(row), token, revoked_ids

    def revoke_token(
        self,
        token_id: str,
        actor_human_id: str,
        *,
        reason: str = "revoked",
        current_token_id: str | None = None,
        allow_current: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        now_text = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as connection:
            self._require_admin(connection, actor_human_id)
            row = connection.execute(
                """SELECT id, human_id, label, token_hash, token_prefix, created_by, created_at,
                          revoked_at, revoked_by, revoke_reason
                   FROM human_tokens WHERE id = ?""",
                (token_id,),
            ).fetchone()
            if row is None:
                raise NotFoundError(f"token {token_id!r} does not exist")
            if row["revoked_at"] is not None:
                record = dict(row)
                record.pop("token_hash", None)
                return record, True
            if current_token_id is not None and token_id == current_token_id and not allow_current:
                raise ConflictError(
                    "cannot revoke the bearer token currently authenticating this request; "
                    "rotate the token or pass allow_current=true"
                )
            connection.execute(
                """UPDATE human_tokens
                   SET revoked_at = ?, revoked_by = ?, revoke_reason = ?
                   WHERE id = ?""",
                (now_text, actor_human_id, reason, token_id),
            )
            replacement = connection.execute(
                """SELECT token_hash FROM human_tokens
                   WHERE human_id = ? AND revoked_at IS NULL
                   ORDER BY created_at DESC, id DESC LIMIT 1""",
                (row["human_id"],),
            ).fetchone()
            connection.execute(
                "UPDATE humans SET token_hash = ? WHERE id = ? AND token_hash = ?",
                (
                    replacement["token_hash"] if replacement else f"revoked:{token_id}",
                    row["human_id"],
                    row["token_hash"],
                ),
            )
            self._append_auth_audit(
                connection,
                "token.revoked",
                actor_human_id,
                row["human_id"],
                token_id,
                {"reason": reason},
                now_text,
            )
            updated = connection.execute(
                """SELECT id, human_id, label, token_prefix, created_by, created_at,
                          revoked_at, revoked_by, revoke_reason
                   FROM human_tokens WHERE id = ?""",
                (token_id,),
            ).fetchone()
        return dict(updated), False

    def recover_admin_token(
        self,
        *,
        human_id: str | None = None,
        label: str = "recovery",
        revoke_existing: bool = True,
    ) -> tuple[dict[str, Any], dict[str, Any], str, list[str]]:
        """Trusted local administrator recovery; never expose on an unauthenticated HTTP route."""
        token = secrets.token_urlsafe(32)
        token_id = new_id("tok")
        token_hash = self.hash_token(token)
        token_prefix = self._token_prefix(token)
        now_text = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as connection:
            if human_id is not None:
                admin = connection.execute(
                    "SELECT id, name, is_admin FROM humans WHERE id = ?",
                    (human_id,),
                ).fetchone()
                if admin is None:
                    raise NotFoundError(f"human {human_id!r} does not exist")
                if not admin["is_admin"]:
                    raise ForbiddenError(f"human {human_id!r} is not an administrator")
            else:
                admins = connection.execute(
                    "SELECT id, name, is_admin FROM humans WHERE is_admin = 1 ORDER BY created_at, id"
                ).fetchall()
                if not admins:
                    raise NotFoundError("no administrator account exists; run avcs init first")
                if len(admins) > 1:
                    raise ConflictError(
                        "multiple administrator accounts exist; specify --human-id to select one"
                    )
                admin = admins[0]
            target_id = admin["id"]
            revoked_ids: list[str] = []
            if revoke_existing:
                active_rows = connection.execute(
                    """SELECT id FROM human_tokens
                       WHERE human_id = ? AND revoked_at IS NULL
                       ORDER BY created_at, id""",
                    (target_id,),
                ).fetchall()
                revoked_ids = [row["id"] for row in active_rows]
                for old_id in revoked_ids:
                    connection.execute(
                        """UPDATE human_tokens
                           SET revoked_at = ?, revoked_by = ?, revoke_reason = 'admin_recovery'
                           WHERE id = ?""",
                        (now_text, target_id, old_id),
                    )
                    self._append_auth_audit(
                        connection,
                        "token.revoked",
                        target_id,
                        target_id,
                        old_id,
                        {"reason": "admin_recovery", "replaced_by": token_id},
                        now_text,
                    )
            connection.execute(
                """INSERT INTO human_tokens (
                       id, human_id, label, token_hash, token_prefix, created_by, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (token_id, target_id, label, token_hash, token_prefix, target_id, now_text),
            )
            connection.execute(
                "UPDATE humans SET token_hash = ? WHERE id = ?",
                (token_hash, target_id),
            )
            self._append_auth_audit(
                connection,
                "admin.token_recovered",
                target_id,
                target_id,
                token_id,
                {"label": label, "revoked_token_ids": revoked_ids},
                now_text,
            )
            token_row = connection.execute(
                """SELECT id, human_id, label, token_prefix, created_by, created_at,
                          revoked_at, revoked_by, revoke_reason
                   FROM human_tokens WHERE id = ?""",
                (token_id,),
            ).fetchone()
        return (
            {"id": admin["id"], "name": admin["name"], "is_admin": bool(admin["is_admin"])},
            dict(token_row),
            token,
            revoked_ids,
        )

    def list_auth_audit_events(self, requester_id: str, limit: int = 100) -> list[dict[str, Any]]:
        if not 1 <= limit <= 500:
            raise ValueError("audit limit must be between 1 and 500")
        with self.repository.read() as connection:
            self._require_admin(connection, requester_id)
            rows = connection.execute(
                """SELECT id, event_type, actor_human_id, target_human_id, token_id, metadata_json, ts
                   FROM auth_audit_events
                   ORDER BY id DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return [
            {
                "id": row["id"],
                "event_type": row["event_type"],
                "actor_human_id": row["actor_human_id"],
                "target_human_id": row["target_human_id"],
                "token_id": row["token_id"],
                "metadata": json.loads(row["metadata_json"]),
                "ts": row["ts"],
            }
            for row in rows
        ]

    def create_project(self, request: ProjectCreate, creator_human_id: str) -> ProjectRead:
        project_id = new_id("p")
        created_at = timestamp(self.clock())
        try:
            with self.repository.transaction(immediate=True) as connection:
                self._require_admin(connection, creator_human_id)
                connection.execute(
                    """INSERT INTO projects (id, name, repo_url, default_branch, created_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    (project_id, request.name, request.repo_url, request.default_branch, created_at),
                )
                connection.execute(
                    """INSERT INTO project_members (project_id, human_id, granted_by, granted_at)
                       VALUES (?, ?, ?, ?)""",
                    (project_id, creator_human_id, creator_human_id, created_at),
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
        except (sqlite3.IntegrityError, DatabaseIntegrityError) as exc:
            raise DuplicateError("a project with this name and repository URL already exists") from exc
        return ProjectRead(
            id=project_id,
            name=request.name,
            repo_url=request.repo_url,
            default_branch=request.default_branch,
            created_at=created_at,
        )

    def list_projects(self, human_id: str) -> list[ProjectRead]:
        """List projects accessible to the authenticated human."""
        with self.repository.read() as connection:
            human = connection.execute(
                "SELECT is_admin FROM humans WHERE id = ?",
                (human_id,),
            ).fetchone()
            if human is None:
                raise NotFoundError("authenticated human does not exist")
            if bool(human["is_admin"]):
                rows = connection.execute(
                    "SELECT id, name, repo_url, default_branch, created_at FROM projects ORDER BY created_at DESC, id DESC"
                ).fetchall()
            else:
                rows = connection.execute(
                    """SELECT p.id, p.name, p.repo_url, p.default_branch, p.created_at
                       FROM projects p
                       JOIN project_members pm ON pm.project_id = p.id
                       WHERE pm.human_id = ?
                       ORDER BY p.created_at DESC, p.id DESC""",
                    (human_id,),
                ).fetchall()
        return [ProjectRead(**dict(row)) for row in rows]

    def get_project(self, project_id: str, human_id: str) -> ProjectRead:
        with self.repository.read() as connection:
            self._require_project_member(connection, project_id, human_id)
            row = connection.execute(
                "SELECT id, name, repo_url, default_branch, created_at FROM projects WHERE id = ?",
                (project_id,),
            ).fetchone()
        return ProjectRead(**dict(row))

    def connect_project_by_repo(
        self,
        *,
        repo_slug: str,
        canonical_url: str,
        default_name: str,
        default_branch: str,
        human_id: str,
    ) -> tuple[ProjectRead, bool]:
        """Return an existing project matching ``repo_slug`` or create one for admins."""
        created_at = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as connection:
            human = connection.execute(
                "SELECT is_admin FROM humans WHERE id = ?",
                (human_id,),
            ).fetchone()
            if human is None:
                raise NotFoundError("authenticated human does not exist")
            is_admin = bool(human["is_admin"])
            rows = connection.execute(
                "SELECT id, name, repo_url, default_branch, created_at FROM projects WHERE repo_url IS NOT NULL ORDER BY created_at ASC, id ASC"
            ).fetchall()
            matching = [row for row in rows if self._repository_slug(row["repo_url"]) == repo_slug]
            if len(matching) > 1:
                raise ConflictError(
                    f"GitHub repository {repo_slug!r} is associated with multiple projects"
                )
            if matching:
                existing = matching[0]
                is_member = (
                    connection.execute(
                        "SELECT 1 FROM project_members WHERE project_id = ? AND human_id = ?",
                        (existing["id"], human_id),
                    ).fetchone()
                    is not None
                )
                if not is_member:
                    if not is_admin:
                        raise ForbiddenError("human is not a member of this project")
                    connection.execute(
                        """INSERT OR IGNORE INTO project_members
                           (project_id, human_id, granted_by, granted_at) VALUES (?, ?, ?, ?)""",
                        (existing["id"], human_id, human_id, created_at),
                    )
                return ProjectRead(**dict(existing)), False

            if not is_admin:
                raise ForbiddenError("only an administrator can connect a new repository")
            project_id = new_id("p")
            connection.execute(
                """INSERT INTO projects (id, name, repo_url, default_branch, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (project_id, default_name, canonical_url, default_branch, created_at),
            )
            connection.execute(
                """INSERT INTO project_members (project_id, human_id, granted_by, granted_at)
                   VALUES (?, ?, ?, ?)""",
                (project_id, human_id, human_id, created_at),
            )
            self._append_event(
                connection,
                project_id,
                "project.created",
                None,
                None,
                {"name": default_name, "repo_url": canonical_url, "source": "github_connect"},
                created_at,
            )
            return (
                ProjectRead(
                    id=project_id,
                    name=default_name,
                    repo_url=canonical_url,
                    default_branch=default_branch,
                    created_at=created_at,
                ),
                True,
            )

    def update_project_default_branch(self, project_id: str, default_branch: str) -> ProjectRead:
        with self.repository.transaction(immediate=True) as connection:
            self._require_project(connection, project_id)
            connection.execute(
                "UPDATE projects SET default_branch = ? WHERE id = ?",
                (default_branch, project_id),
            )
            row = connection.execute(
                "SELECT id, name, repo_url, default_branch, created_at FROM projects WHERE id = ?",
                (project_id,),
            ).fetchone()
        return ProjectRead(**dict(row))

    def add_project_member(
        self,
        project_id: str,
        human_id: str,
        granted_by: str,
    ) -> ProjectMemberRead:
        granted_at = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as connection:
            self._require_admin(connection, granted_by)
            self._require_project(connection, project_id)
            if connection.execute("SELECT 1 FROM humans WHERE id = ?", (human_id,)).fetchone() is None:
                raise NotFoundError(f"human {human_id!r} does not exist")
            inserted = connection.execute(
                """INSERT OR IGNORE INTO project_members
                   (project_id, human_id, granted_by, granted_at) VALUES (?, ?, ?, ?)""",
                (project_id, human_id, granted_by, granted_at),
            )
            member = connection.execute(
                """SELECT pm.project_id, pm.human_id, h.name AS human_name,
                          pm.granted_by, pm.granted_at
                   FROM project_members pm JOIN humans h ON h.id = pm.human_id
                   WHERE pm.project_id = ? AND pm.human_id = ?""",
                (project_id, human_id),
            ).fetchone()
            if inserted.rowcount == 1:
                self._append_event(
                    connection,
                    project_id,
                    "project.member_added",
                    None,
                    None,
                    {"human_id": human_id, "granted_by": granted_by},
                    granted_at,
                )
            return ProjectMemberRead(**dict(member))

    def list_project_members(self, project_id: str, requester_id: str) -> list[ProjectMemberRead]:
        with self.repository.read() as connection:
            self._require_admin(connection, requester_id)
            self._require_project(connection, project_id)
            rows = connection.execute(
                """SELECT pm.project_id, pm.human_id, h.name AS human_name,
                          pm.granted_by, pm.granted_at
                   FROM project_members pm JOIN humans h ON h.id = pm.human_id
                   WHERE pm.project_id = ? ORDER BY h.name, pm.human_id""",
                (project_id,),
            ).fetchall()
        return [ProjectMemberRead(**dict(row)) for row in rows]

    def remove_project_member(self, project_id: str, human_id: str, removed_by: str) -> None:
        now_text = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as connection:
            self._require_admin(connection, removed_by)
            self._require_project(connection, project_id)
            member = connection.execute(
                "SELECT 1 FROM project_members WHERE project_id = ? AND human_id = ?",
                (project_id, human_id),
            ).fetchone()
            if member is None:
                raise NotFoundError(f"human {human_id!r} is not a member of project {project_id!r}")
            claims = connection.execute(
                """SELECT c.id, c.agent_id FROM claims c
                   JOIN agents a ON a.id = c.agent_id
                   WHERE c.project_id = ? AND a.human_id = ?
                     AND c.status IN ('active', 'pending_approval')""",
                (project_id, human_id),
            ).fetchall()
            for claim in claims:
                connection.execute("UPDATE claims SET status = 'stale' WHERE id = ?", (claim["id"],))
                self._append_event(
                    connection,
                    project_id,
                    "claim.stale",
                    claim["agent_id"],
                    claim["id"],
                    {"reason": "project membership revoked"},
                    now_text,
                )
            connection.execute(
                "DELETE FROM project_members WHERE project_id = ? AND human_id = ?",
                (project_id, human_id),
            )
            self._append_event(
                connection,
                project_id,
                "project.member_removed",
                None,
                None,
                {"human_id": human_id, "removed_by": removed_by},
                now_text,
            )

    def register_agent(self, request: AgentCreate, human_id: str) -> AgentRead:
        now = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as connection:
            self._require_project_member(connection, request.project_id, human_id)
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
                    {
                        "tool": request.tool,
                        "label": request.label,
                        "human_id": human_id,
                        "refreshed": True,
                    },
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
                {
                    "tool": request.tool,
                    "label": request.label,
                    "human_id": human_id,
                    "refreshed": False,
                },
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
            except (sqlite3.IntegrityError, DatabaseIntegrityError) as exc:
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

    def list_protected_paths(self, project_id: str, human_id: str) -> list[str]:
        with self.repository.read() as connection:
            self._require_project_member(connection, project_id, human_id)
            rows = connection.execute(
                "SELECT pattern FROM path_policies WHERE project_id = ? ORDER BY pattern",
                (project_id,),
            ).fetchall()
        return [row["pattern"] for row in rows]

    def get_ledger(
        self,
        project_id: str,
        agent_id: str,
        human_id: str,
        event_limit: int = 25,
    ) -> dict[str, Any]:
        with self.repository.transaction(immediate=True) as connection:
            self._require_agent(connection, project_id, agent_id, human_id)

        claims = self.list_claims(project_id, human_id=human_id).claims
        with self.repository.read() as connection:
            agents = connection.execute(
                """SELECT a.id, a.human_id, h.name AS human, a.tool, a.label, a.last_seen
                   FROM agents a JOIN humans h ON h.id = a.human_id
                   WHERE a.project_id = ? ORDER BY a.last_seen DESC, a.id""",
                (project_id,),
            ).fetchall()
            contracts = connection.execute(
                """SELECT * FROM contracts WHERE project_id = ?
                   ORDER BY created_at DESC, id DESC LIMIT 20""",
                (project_id,),
            ).fetchall()
            decisions = connection.execute(
                """SELECT * FROM decisions WHERE project_id = ?
                   ORDER BY created_at DESC, id DESC LIMIT 20""",
                (project_id,),
            ).fetchall()
            recent_events = connection.execute(
                """SELECT seq, project_id, type, agent_id, claim_id, payload_json, ts,
                          event_version
                   FROM events WHERE project_id = ? ORDER BY seq DESC LIMIT ?""",
                (project_id, event_limit),
            ).fetchall()
        return {
            "project_id": project_id,
            "claims": [claim.model_dump(mode="json") for claim in claims],
            "agents": [dict(agent) for agent in agents],
            "contracts": [self._contract_record(row) for row in contracts],
            "decisions": [self._decision_record(row) for row in decisions],
            "recent_events": [
                EventRead(
                    seq=row["seq"],
                    project_id=row["project_id"],
                    event_version=row["event_version"],
                    type=row["type"],
                    agent_id=row["agent_id"],
                    claim_id=row["claim_id"],
                    payload=json.loads(row["payload_json"]),
                    ts=row["ts"],
                ).model_dump(mode="json")
                for row in reversed(recent_events)
            ],
        }

    def declare_interface_change(self, request: ContractCreate, human_id: str) -> ContractRead:
        now_text = timestamp(self.clock())
        contract_id = new_id("ct")
        with self.repository.transaction(immediate=True) as connection:
            self._require_agent(connection, request.project_id, request.agent_id, human_id)
            self._expire_claims(connection, request.project_id, now_text)
            intent = ""
            if request.claim_id:
                claim = connection.execute(
                    "SELECT agent_id, status, intent FROM claims WHERE id = ? AND project_id = ?",
                    (request.claim_id, request.project_id),
                ).fetchone()
                if claim is None:
                    raise NotFoundError(f"claim {request.claim_id!r} does not exist in this project")
                if claim["agent_id"] != request.agent_id:
                    raise ForbiddenError("a contract can only reference the caller's own claim")
                if claim["status"] != "active":
                    raise ConflictError("a contract must reference an active claim")
                intent = claim["intent"]

            impact_files: list[dict[str, Any]] = []
            changed_paths: list[str] = []
            analysis_run = connection.execute(
                """SELECT graph_json FROM analysis_runs
                   WHERE project_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1""",
                (request.project_id,),
            ).fetchone()
            if analysis_run is not None:
                graph = json.loads(analysis_run["graph_json"])
                for node in graph["nodes"]:
                    if node["kind"] == "file" and (
                        node["path"] == request.target or node["module"] == request.target
                    ):
                        changed_paths.append(node["path"])
                    elif node["kind"] == "endpoint" and request.target in {
                        node.get("endpoint_id"),
                        node.get("id"),
                        node.get("path"),
                    }:
                        changed_paths.append(node["id"])
                    elif node.get("name") in {request.target, request.target.rsplit(".", 1)[-1]}:
                        changed_paths.append(node["path"])
                changed_paths = sorted(set(changed_paths))
                if changed_paths:
                    impact_files = blast_radius(graph, changed_paths)["affected_files"]

            if changed_paths:
                relevant_paths = changed_paths + [item["path"] for item in impact_files]
                claim_rows = connection.execute(
                    """SELECT DISTINCT a.id AS agent_id, cp.path AS claim_path
                       FROM claims c
                       JOIN agents a ON a.id = c.agent_id
                       JOIN claim_paths cp ON cp.claim_id = c.id
                       WHERE c.project_id = ? AND c.status = 'active' AND a.id != ?""",
                    (request.project_id, request.agent_id),
                ).fetchall()
                affected_agents = sorted(
                    {
                        row["agent_id"]
                        for row in claim_rows
                        if any(paths_overlap(path, row["claim_path"]) for path in relevant_paths)
                    }
                )
                analysis_complete = True
                impact_description = "Potential affected files were resolved from the latest static dependency graph."
                affected_files = [item["path"] for item in impact_files]
            else:
                affected = connection.execute(
                    """SELECT DISTINCT a.id FROM agents a
                       JOIN claims c ON c.agent_id = a.id AND c.status = 'active'
                       WHERE a.project_id = ? AND a.id != ?
                       ORDER BY a.id""",
                    (request.project_id, request.agent_id),
                ).fetchall()
                affected_agents = [row["id"] for row in affected]
                analysis_complete = False
                impact_description = "Potential impact is unverified; no matching analyzed target is available."
                affected_files = []
            likely_impact: dict[str, Any] = {
                "analysis_complete": analysis_complete,
                "description": impact_description,
                "affected_agents": affected_agents,
                "affected_files": affected_files,
            }
            connection.execute(
                """INSERT INTO contracts (
                       id, project_id, claim_id, agent_id, target, kind, before_text, after_text,
                       expected_impact, status, blast_json, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'proposed', ?, ?)""",
                (
                    contract_id,
                    request.project_id,
                    request.claim_id,
                    request.agent_id,
                    request.target,
                    request.kind.value,
                    request.before,
                    request.after,
                    request.expected_impact,
                    json.dumps(likely_impact, sort_keys=True),
                    now_text,
                ),
            )
            self._append_event(
                connection,
                request.project_id,
                "contract.declared",
                request.agent_id,
                request.claim_id,
                {
                    "contract_id": contract_id,
                    "target": request.target,
                    "kind": request.kind.value,
                    "before": request.before,
                    "after": request.after,
                    "expected_impact": request.expected_impact,
                    "author_intent": intent,
                    "likely_impact": likely_impact,
                },
                now_text,
            )
            for target_agent in affected_agents:
                self._create_notice(
                    connection,
                    request.project_id,
                    target_agent,
                    "contract_change",
                    {
                        "contract_id": contract_id,
                        "target": request.target,
                        "kind": request.kind.value,
                        "before": request.before,
                        "after": request.after,
                        "expected_impact": request.expected_impact,
                        "author_intent": intent,
                        "analysis_complete": analysis_complete,
                        "changed_files": changed_paths,
                        "affected_files": affected_files,
                        "reason": impact_description,
                        "severity": "medium",
                    },
                    now_text,
                )
            row = connection.execute(
                "SELECT * FROM contracts WHERE id = ?",
                (contract_id,),
            ).fetchone()
        return ContractRead(**self._contract_record(row))

    def list_inbox(
        self,
        project_id: str,
        agent_id: str,
        human_id: str,
        *,
        unread_only: bool = True,
        mark_read: bool = True,
        limit: int = 100,
    ) -> list[NoticeRead]:
        if not 1 <= limit <= 500:
            raise ValueError("inbox limit must be between 1 and 500")
        now_text = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as connection:
            self._require_agent(connection, project_id, agent_id, human_id)
            query = """SELECT * FROM notices WHERE project_id = ? AND to_agent = ?"""
            parameters: list[Any] = [project_id, agent_id]
            if unread_only:
                query += " AND read_at IS NULL"
            query += " ORDER BY created_at, id LIMIT ?"
            parameters.append(limit)
            rows = connection.execute(query, tuple(parameters)).fetchall()
            if mark_read:
                for row in rows:
                    if row["read_at"] is not None:
                        continue
                    connection.execute(
                        "UPDATE notices SET read_at = ? WHERE id = ? AND read_at IS NULL",
                        (now_text, row["id"]),
                    )
                    self._append_event(
                        connection,
                        project_id,
                        "notice.read",
                        agent_id,
                        None,
                        {"notice_id": row["id"]},
                        now_text,
                    )
            return [
                NoticeRead(
                    id=row["id"],
                    project_id=row["project_id"],
                    to_agent=row["to_agent"],
                    kind=row["kind"],
                    payload=json.loads(row["payload_json"]),
                    created_at=row["created_at"],
                    read_at=now_text if mark_read and row["read_at"] is None else row["read_at"],
                )
                for row in rows
            ]

    def log_decision(self, request: DecisionCreate, human_id: str) -> DecisionRead:
        decision_id = new_id("d")
        now_text = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as connection:
            self._require_agent(connection, request.project_id, request.agent_id, human_id)
            connection.execute(
                """INSERT INTO decisions (
                       id, project_id, agent_id, title, description, reasoning, related_files_json, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    decision_id,
                    request.project_id,
                    request.agent_id,
                    request.title,
                    request.description,
                    request.reasoning,
                    json.dumps(request.related_files),
                    now_text,
                ),
            )
            self._append_event(
                connection,
                request.project_id,
                "decision.logged",
                request.agent_id,
                None,
                {
                    "decision_id": decision_id,
                    "title": request.title,
                    "description": request.description,
                    "reasoning": request.reasoning,
                    "related_files": request.related_files,
                },
                now_text,
            )
            row = connection.execute(
                "SELECT * FROM decisions WHERE id = ?",
                (decision_id,),
            ).fetchone()
        return DecisionRead(**self._decision_record(row))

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
                    paths=request.paths,
                    conflicts=conflicts,
                    warnings=warnings,
                    suggestion="Choose non-overlapping paths or ask the claim owner before editing.",
                )

            # A request needing approval must never suspend an existing lease.
            # Reuse only an identical pending request or explicitly approved scope.
            protected_match = None
            if pending_paths:
                candidates = connection.execute(
                    """SELECT c.id, c.status, c.intent, c.task, c.branch, c.base_sha
                       FROM claims c WHERE c.project_id = ? AND c.agent_id = ?
                       AND (c.status = 'pending_approval' OR (c.status = 'active' AND EXISTS (
                           SELECT 1 FROM events e WHERE e.project_id = c.project_id
                           AND e.claim_id = c.id AND e.type = 'claim.approved'
                       ))) ORDER BY c.status, c.created_at""",
                    (request.project_id, request.agent_id),
                ).fetchall()
                for candidate in candidates:
                    if any(candidate[key] != getattr(request, key)
                           for key in ("intent", "task", "branch", "base_sha")):
                        continue
                    held_paths = connection.execute(
                        "SELECT path, mode FROM claim_paths WHERE claim_id = ?", (candidate["id"],)
                    ).fetchall()
                    if {(p["path"], p["mode"]) for p in held_paths} == {
                        (path, request.mode.value) for path in request.paths
                    }:
                        protected_match = candidate["id"]
                        if candidate["status"] == "active":
                            pending_paths = []
                        break

            active_agent_claims = connection.execute(
                """SELECT c.id, c.lease_expires_at
                   FROM claims c WHERE c.project_id = ? AND c.agent_id = ? AND c.status = 'active'
                   ORDER BY c.created_at""",
                (request.project_id, request.agent_id),
            ).fetchall()
            matching_claim_ids: list[str] = [protected_match] if protected_match else []
            for claim_row in active_agent_claims:
                if pending_paths or protected_match:
                    break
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
                    {
                        "protected_paths": pending_paths,
                        "paths": request.paths,
                        "mode": request.mode.value,
                        "intent": request.intent,
                        "task": request.task,
                        "branch": request.branch,
                        "base_sha": request.base_sha,
                        "lease_expires_at": expires_at,
                    },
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
                    paths=request.paths,
                    lease_expires_at=expires_at,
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
                    "branch": request.branch,
                    "base_sha": request.base_sha,
                    "task": request.task,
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
                paths=request.paths,
                lease_expires_at=expires_at,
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
            if human_id is None:
                raise ForbiddenError("human identity is required when checking project availability")
            self._require_project_member(connection, project_id, human_id)
            if agent_id is not None:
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

    def list_claims(
        self,
        project_id: str,
        statuses: list[str] | None = None,
        *,
        human_id: str,
    ) -> ClaimList:
        now_text = timestamp(self.clock())
        with self.repository.transaction(immediate=True) as connection:
            self._require_project_member(connection, project_id, human_id)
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

    def list_events(
        self,
        project_id: str,
        since: int = 0,
        limit: int = 500,
        *,
        human_id: str,
    ) -> list[EventRead]:
        if since < 0 or limit < 1:
            raise ValueError("event cursor must be non-negative and limit must be positive")
        with self.repository.read() as connection:
            self._require_project_member(connection, project_id, human_id)
            rows = connection.execute(
                """SELECT seq, project_id, type, agent_id, claim_id, payload_json, ts,
                          event_version
                   FROM events WHERE project_id = ? AND seq > ? ORDER BY seq LIMIT ?""",
                (project_id, since, limit),
            ).fetchall()
        return [
            EventRead(
                seq=row["seq"],
                project_id=row["project_id"],
                event_version=row["event_version"],
                type=row["type"],
                agent_id=row["agent_id"],
                claim_id=row["claim_id"],
                payload=json.loads(row["payload_json"]),
                ts=row["ts"],
            )
            for row in rows
        ]

    def process_github_delivery(
        self,
        *,
        delivery_id: str,
        event_type: str,
        repository: str,
        payload_sha256: str,
        branch: str | None,
        action: str | None = None,
        merged: bool = False,
        pull_request_number: int | None = None,
    ) -> dict[str, Any]:
        now_text = timestamp(self.clock())
        repository_slug = self._repository_slug(repository)
        if repository_slug is None:
            raise ValueError("webhook repository must identify an owner and repository")
        with self.repository.transaction(immediate=True) as connection:
            projects = connection.execute(
                "SELECT id, repo_url FROM projects WHERE repo_url IS NOT NULL ORDER BY id"
            ).fetchall()
            matching_projects = [
                row
                for row in projects
                if self._repository_slug(row["repo_url"]) == repository_slug
            ]
            if not matching_projects:
                raise NotFoundError(
                    f"GitHub repository {repository!r} is not registered to an AgentVCS project"
                )
            if len(matching_projects) != 1:
                raise ConflictError(
                    f"GitHub repository {repository!r} is associated with multiple projects"
                )
            project_id = matching_projects[0]["id"]

            existing = connection.execute(
                "SELECT payload_sha256 FROM webhook_deliveries WHERE delivery_id = ?",
                (delivery_id,),
            ).fetchone()
            if existing is not None:
                if existing["payload_sha256"] != payload_sha256:
                    raise ConflictError("GitHub delivery ID was already used with a different payload")
                return {
                    "delivery_id": delivery_id,
                    "project_id": project_id,
                    "event_type": event_type,
                    "duplicate": True,
                    "affected_claims": [],
                }

            repeated_payload = connection.execute(
                """SELECT delivery_id FROM webhook_deliveries
                   WHERE project_id = ? AND payload_sha256 = ? LIMIT 1""",
                (project_id, payload_sha256),
            ).fetchone()
            duplicate_payload = repeated_payload is not None
            connection.execute(
                """INSERT INTO webhook_deliveries
                   (delivery_id, project_id, event_type, payload_sha256, received_at, processed)
                   VALUES (?, ?, ?, ?, ?, 0)""",
                (delivery_id, project_id, event_type, payload_sha256, now_text),
            )
            if duplicate_payload:
                return {
                    "delivery_id": delivery_id,
                    "project_id": project_id,
                    "event_type": event_type,
                    "duplicate": True,
                    "affected_claims": [],
                }

            affected_claims: list[str] = []
            if event_type == "push" and branch is not None:
                committed_contracts = connection.execute(
                    """SELECT ct.id, ct.agent_id, ct.claim_id
                       FROM contracts ct JOIN claims c ON c.id = ct.claim_id
                       WHERE ct.project_id = ? AND ct.status = 'proposed'
                         AND c.project_id = ? AND c.branch = ? AND c.status = 'active'""",
                    (project_id, project_id, branch),
                ).fetchall()
                connection.execute(
                    """UPDATE contracts SET status = 'committed'
                       WHERE project_id = ? AND status = 'proposed'
                         AND claim_id IN (
                             SELECT id FROM claims
                             WHERE project_id = ? AND branch = ? AND status = 'active'
                         )""",
                    (project_id, project_id, branch),
                )
                for contract in committed_contracts:
                    self._append_event(
                        connection,
                        project_id,
                        "contract.committed",
                        contract["agent_id"],
                        contract["claim_id"],
                        {"contract_id": contract["id"], "branch": branch},
                        now_text,
                    )
                self._append_event(
                    connection,
                    project_id,
                    "webhook.push",
                    None,
                    None,
                    {"repository": repository_slug, "branch": branch},
                    now_text,
                )
            elif event_type == "pull_request" and action == "closed" and merged and branch is not None:
                rows = connection.execute(
                    """SELECT id, agent_id FROM claims
                       WHERE project_id = ? AND branch = ?
                         AND status IN ('active', 'pending_approval')
                       ORDER BY id""",
                    (project_id, branch),
                ).fetchall()
                affected_claims = [row["id"] for row in rows]
                summary = f"merged by GitHub pull request #{pull_request_number}"
                for row in rows:
                    connection.execute(
                        """UPDATE claims SET status = 'done', released_at = ?, summary = ?
                           WHERE id = ?""",
                        (now_text, summary, row["id"]),
                    )
                    self._append_event(
                        connection,
                        project_id,
                        "claim.released",
                        row["agent_id"],
                        row["id"],
                        {"summary": summary, "source": "github_webhook"},
                        now_text,
                    )
                if affected_claims:
                    placeholders = ",".join("?" for _ in affected_claims)
                    merged_contracts = connection.execute(
                        f"""SELECT id, agent_id, claim_id FROM contracts
                            WHERE project_id = ? AND status IN ('proposed', 'committed')
                              AND claim_id IN ({placeholders})""",
                        (project_id, *affected_claims),
                    ).fetchall()
                    connection.execute(
                        f"""UPDATE contracts SET status = 'merged'
                            WHERE project_id = ? AND status IN ('proposed', 'committed')
                              AND claim_id IN ({placeholders})""",
                        (project_id, *affected_claims),
                    )
                    for contract in merged_contracts:
                        self._append_event(
                            connection,
                            project_id,
                            "contract.merged",
                            contract["agent_id"],
                            contract["claim_id"],
                            {"contract_id": contract["id"], "branch": branch},
                            now_text,
                        )
                self._append_event(
                    connection,
                    project_id,
                    "webhook.merge",
                    None,
                    None,
                    {
                        "repository": repository_slug,
                        "branch": branch,
                        "pull_request": pull_request_number,
                        "claims_released": affected_claims,
                    },
                    now_text,
                )
            elif event_type == "delete" and branch is not None:
                rows = connection.execute(
                    """SELECT id, agent_id FROM claims
                       WHERE project_id = ? AND branch = ?
                         AND status IN ('active', 'pending_approval')
                       ORDER BY id""",
                    (project_id, branch),
                ).fetchall()
                affected_claims = [row["id"] for row in rows]
                for row in rows:
                    connection.execute(
                        """UPDATE claims SET status = 'abandoned', released_at = ?,
                                  summary = 'branch deleted by GitHub'
                           WHERE id = ?""",
                        (now_text, row["id"]),
                    )
                    self._append_event(
                        connection,
                        project_id,
                        "claim.abandoned",
                        row["agent_id"],
                        row["id"],
                        {"reason": "GitHub branch deleted", "branch": branch},
                        now_text,
                    )
                self._append_event(
                    connection,
                    project_id,
                    "webhook.delete",
                    None,
                    None,
                    {
                        "repository": repository_slug,
                        "branch": branch,
                        "claims_abandoned": affected_claims,
                    },
                    now_text,
                )
            else:
                self._append_event(
                    connection,
                    project_id,
                    "webhook.ignored",
                    None,
                    None,
                    {
                        "repository": repository_slug,
                        "event_type": event_type,
                        "action": action,
                    },
                    now_text,
                )
            connection.execute(
                "UPDATE webhook_deliveries SET processed = 1 WHERE delivery_id = ?",
                (delivery_id,),
            )
            return {
                "delivery_id": delivery_id,
                "project_id": project_id,
                "event_type": event_type,
                "duplicate": False,
                "branch": branch,
                "affected_claims": affected_claims,
            }

    @staticmethod
    def _repository_slug(value: str) -> str | None:
        value = value.strip()
        if not value:
            return None
        if "://" in value:
            path = urlsplit(value).path
        elif "@" in value.partition(":")[0] and ":" in value:
            path = value.split(":", 1)[1]
        else:
            path = value
        parts = [part for part in path.strip("/").split("/") if part]
        if len(parts) < 2:
            return None
        if len(parts) >= 4 and parts[2] == "tree":
            owner, repository = parts[0], parts[1]
        else:
            owner, repository = parts[-2:]
        if repository.endswith(".git"):
            repository = repository[:-4]
        if not owner or not repository or any(char in owner + repository for char in "?#"):
            return None
        return f"{owner}/{repository}".casefold()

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

    @staticmethod
    def _contract_record(row: Any) -> dict[str, Any]:
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "claim_id": row["claim_id"],
            "agent_id": row["agent_id"],
            "target": row["target"],
            "kind": row["kind"],
            "before": row["before_text"] or "",
            "after": row["after_text"] or "",
            "expected_impact": row["expected_impact"],
            "status": row["status"],
            "likely_impact": json.loads(row["blast_json"] or "{}"),
            "created_at": row["created_at"],
        }

    @staticmethod
    def _decision_record(row: Any) -> dict[str, Any]:
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "agent_id": row["agent_id"],
            "title": row["title"],
            "description": row["description"],
            "reasoning": row["reasoning"],
            "related_files": json.loads(row["related_files_json"]),
            "created_at": row["created_at"],
        }

    def _require_project(self, connection: Transaction, project_id: str) -> None:
        if connection.execute("SELECT 1 FROM projects WHERE id = ?", (project_id,)).fetchone() is None:
            raise NotFoundError(f"project {project_id!r} does not exist")

    def _require_project_member(
        self,
        connection: Transaction,
        project_id: str,
        human_id: str,
    ) -> None:
        self._require_project(connection, project_id)
        if connection.execute(
            "SELECT 1 FROM project_members WHERE project_id = ? AND human_id = ?",
            (project_id, human_id),
        ).fetchone() is None:
            raise ForbiddenError("human is not a member of this project")

    def _require_agent(
        self,
        connection: Transaction,
        project_id: str,
        agent_id: str,
        human_id: str,
    ) -> dict[str, Any]:
        self._require_project_member(connection, project_id, human_id)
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

    def _require_human(self, connection: Transaction, human_id: str) -> None:
        if connection.execute("SELECT 1 FROM humans WHERE id = ?", (human_id,)).fetchone() is None:
            raise NotFoundError(f"human {human_id!r} does not exist")

    @staticmethod
    def _append_auth_audit(
        connection: Transaction,
        event_type: str,
        actor_human_id: str | None,
        target_human_id: str | None,
        token_id: str | None,
        metadata: dict[str, Any],
        event_time: str,
    ) -> int:
        cursor = connection.execute(
            """INSERT INTO auth_audit_events (
                   event_type, actor_human_id, target_human_id, token_id, metadata_json, ts
               ) VALUES (?, ?, ?, ?, ?, ?)""",
            (
                event_type,
                actor_human_id,
                target_human_id,
                token_id,
                json.dumps(metadata, sort_keys=True),
                event_time,
            ),
        )
        return int(cursor.lastrowid)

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
            """INSERT INTO events (
                   project_id, type, agent_id, claim_id, payload_json, ts, event_version
               ) VALUES (?, ?, ?, ?, ?, ?, 2)""",
            (project_id, event_type, agent_id, claim_id, json.dumps(payload, sort_keys=True), event_time),
        )
        return int(cursor.lastrowid)

    @staticmethod
    def _create_notice(
        connection: Transaction,
        project_id: str,
        target_agent: str,
        kind: str,
        payload: dict[str, Any],
        event_time: str,
    ) -> None:
        notice_id = new_id("n")
        connection.execute(
            """INSERT INTO notices (id, project_id, to_agent, kind, payload_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (notice_id, project_id, target_agent, kind, json.dumps(payload, sort_keys=True), event_time),
        )
        CoreService._append_event(
            connection,
            project_id,
            "notice.created",
            target_agent,
            None,
            {"notice_id": notice_id, "kind": kind, **payload},
            event_time,
        )
