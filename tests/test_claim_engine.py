from datetime import timedelta
from pathlib import Path
import sqlite3

import pytest
from pydantic import ValidationError

from server.models.schemas import (
    AgentCreate,
    ClaimCreate,
    ClaimResultStatus,
    ProtectedPathCreate,
    ProjectCreate,
)
from server.services.core import (
    ClaimUnavailableError,
    CoreService,
    DuplicateError,
    ForbiddenError,
    NotFoundError,
)
from server.services.paths import (
    is_directory_path,
    normalize_directory_path,
    normalize_path,
    paths_overlap,
)
from server.storage.sqlite_repo import SQLiteRepository


def claim_request(ledger, agent, *, paths, mode="exclusive", lease_seconds=1800, intent="implement feature"):
    return ClaimCreate(
        project_id=ledger["project"].id,
        agent_id=agent.id,
        paths=paths,
        mode=mode,
        intent=intent,
        lease_seconds=lease_seconds,
    )


def test_project_and_agent_registration(ledger):
    assert ledger["project"].name == "sample"
    assert ledger["agent_one"].project_id == ledger["project"].id
    refreshed = ledger["service"].register_agent(
        AgentCreate(project_id=ledger["project"].id, tool="codex", label="agent-one"),
        ledger["human_one"]["id"],
    )
    assert refreshed.id == ledger["agent_one"].id


def test_sqlite_wal_and_foreign_keys_are_enabled(ledger):
    with ledger["repo"].read() as connection:
        journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
        foreign_keys = connection.execute("PRAGMA foreign_keys").fetchone()[0]
        versions = connection.execute("SELECT version FROM schema_migrations").fetchall()
    assert journal_mode.lower() == "wal"
    assert foreign_keys == 1
    assert [row["version"] for row in versions] == [
        "001_initial",
        "002_phase2_coordination",
        "003_project_members",
        "004_phase3_webhooks",
        "005_phase4_analysis",
        "006_phase5_intelligence",
        "007_phase7_tokens_and_audit",
        "008_phase11_orchestration",
    ]


def test_project_member_migration_preserves_existing_agents_and_admin_access(tmp_path):
    database = tmp_path / "existing.db"
    migration_directory = Path(__file__).resolve().parents[1] / "server" / "storage" / "migrations"
    connection = sqlite3.connect(database)
    connection.executescript((migration_directory / "001_initial.sql").read_text(encoding="utf-8"))
    connection.executescript(
        (migration_directory / "002_phase2_coordination.sql").read_text(encoding="utf-8")
    )
    connection.executemany(
        """INSERT INTO humans (id, name, token_hash, is_admin, created_at)
           VALUES (?, ?, ?, ?, ?)""",
        [
            ("h_admin", "Admin", "admin-hash", 1, "2026-12-09T00:00:00Z"),
            ("h_member", "Member", "member-hash", 0, "2026-12-09T00:00:00Z"),
        ],
    )
    connection.execute(
        """INSERT INTO projects (id, name, default_branch, created_at)
           VALUES ('p_existing', 'Existing', 'main', '2026-12-09T00:00:00Z')"""
    )
    connection.execute(
        """INSERT INTO agents (id, project_id, human_id, tool, label, last_seen)
           VALUES ('a_existing', 'p_existing', 'h_member', 'codex', 'existing', NULL)"""
    )
    connection.commit()
    connection.close()

    repository = SQLiteRepository(database)
    with repository.read() as connection:
        members = {
            row["human_id"]
            for row in connection.execute(
                "SELECT human_id FROM project_members WHERE project_id = 'p_existing'"
            )
        }
        versions = {
            row["version"]
            for row in connection.execute("SELECT version FROM schema_migrations")
        }
    assert members == {"h_admin", "h_member"}
    assert "003_project_members" in versions


def test_initialize_grants_the_bootstrap_administrator_project_membership(tmp_path):
    repository = SQLiteRepository(tmp_path / "initialized.db")
    service = CoreService(repository)
    human, _token, project = service.initialize("initial-project", "Administrator")

    members = service.list_project_members(project.id, human["id"])
    assert [member.human_id for member in members] == [human["id"]]


def test_claim_creation_and_identical_reclaim_are_idempotent(ledger):
    request = claim_request(ledger, ledger["agent_one"], paths=["src/auth.py"])
    first = ledger["service"].claim(request, ledger["human_one"]["id"])
    second = ledger["service"].claim(request, ledger["human_one"]["id"])
    assert first.status == ClaimResultStatus.GRANTED
    assert second.claim_id == first.claim_id
    assert second.reused
    assert len(
        ledger["service"].list_claims(
            ledger["project"].id,
            human_id=ledger["admin"]["id"],
        ).claims
    ) == 1


def test_reclaim_merges_multiple_overlapping_claims(ledger):
    first = ledger["service"].claim(
        claim_request(ledger, ledger["agent_one"], paths=["src/a.py"]),
        ledger["human_one"]["id"],
    )
    second = ledger["service"].claim(
        claim_request(ledger, ledger["agent_one"], paths=["src/b.py"]),
        ledger["human_one"]["id"],
    )
    merged = ledger["service"].claim(
        claim_request(ledger, ledger["agent_one"], paths=["src/a.py", "src/b.py"]),
        ledger["human_one"]["id"],
    )
    active = ledger["service"].list_claims(
        ledger["project"].id,
        human_id=ledger["admin"]["id"],
    ).claims
    assert first.claim_id != second.claim_id
    assert merged.claim_id == first.claim_id
    assert len(active) == 1
    assert {path.path for path in active[0].paths} == {"src/a.py", "src/b.py"}


@pytest.mark.parametrize(
    ("held_mode", "requested_mode", "expected"),
    [
        ("exclusive", "exclusive", ClaimResultStatus.CONTESTED),
        ("exclusive", "shared", ClaimResultStatus.GRANTED_WITH_WARNINGS),
        ("shared", "exclusive", ClaimResultStatus.GRANTED_WITH_WARNINGS),
        ("shared", "shared", ClaimResultStatus.GRANTED),
    ],
)
def test_claim_mode_overlap_rules(ledger, held_mode, requested_mode, expected):
    first = ledger["service"].claim(
        claim_request(ledger, ledger["agent_one"], paths=["src/auth.py"], mode=held_mode),
        ledger["human_one"]["id"],
    )
    second = ledger["service"].claim(
        claim_request(ledger, ledger["agent_two"], paths=["src/auth.py"], mode=requested_mode),
        ledger["human_two"]["id"],
    )
    assert first.status == ClaimResultStatus.GRANTED
    assert second.status == expected


def test_exclusive_claim_notifies_existing_shared_dependent(ledger):
    ledger["service"].claim(
        claim_request(ledger, ledger["agent_one"], paths=["src/auth.py"], mode="shared"),
        ledger["human_one"]["id"],
    )
    result = ledger["service"].claim(
        claim_request(ledger, ledger["agent_two"], paths=["src/auth.py"], mode="exclusive"),
        ledger["human_two"]["id"],
    )
    assert result.status == ClaimResultStatus.GRANTED_WITH_WARNINGS
    with ledger["repo"].read() as connection:
        notice = connection.execute(
            "SELECT to_agent, kind FROM notices ORDER BY created_at LIMIT 1"
        ).fetchone()
    assert notice["to_agent"] == ledger["agent_one"].id
    assert notice["kind"] == "claim_overlap"


@pytest.mark.parametrize(
    ("held_path", "requested_path"),
    [
        ("src/auth.py", "src/auth.py"),
        ("src/", "src/auth.py"),
        ("src/auth.py", "src/"),
    ],
)
def test_file_and_directory_prefix_overlap(ledger, held_path, requested_path):
    ledger["service"].claim(
        claim_request(ledger, ledger["agent_one"], paths=[held_path]),
        ledger["human_one"]["id"],
    )
    result = ledger["service"].claim(
        claim_request(ledger, ledger["agent_two"], paths=[requested_path]),
        ledger["human_two"]["id"],
    )
    assert result.status == ClaimResultStatus.CONTESTED
    assert result.conflicts[0].held_by.agent == ledger["agent_one"].id


@pytest.mark.parametrize("path", ["/etc/passwd", "C:\\Windows\\system.ini", "../secret", "a/../../secret"])
def test_invalid_paths_are_rejected(path):
    with pytest.raises(ValueError):
        normalize_path(path)


@pytest.mark.parametrize("pattern", ["/root", "C:\\Windows", "../outside", "./"])
def test_invalid_protected_paths_are_rejected(pattern):
    with pytest.raises(ValidationError):
        ProtectedPathCreate(pattern=pattern)


def test_path_normalization_and_non_prefix_siblings():
    assert normalize_path("./src\\auth.py") == "src/auth.py"
    assert normalize_path("src/auth/") == "src/auth/"
    assert normalize_path("backend\\.") == "backend/"
    assert normalize_directory_path("backend") == "backend/"
    assert normalize_directory_path(".\\backend\\sub") == "backend/sub/"
    assert paths_overlap("src/", "src/auth.py")
    assert paths_overlap("backend", "backend/routes.py")
    assert paths_overlap("backend/routes.py", "backend")
    assert not paths_overlap("src/auth.py", "src/authentication.py")
    assert not paths_overlap("backend", "backend_v2/routes.py")
    assert not paths_overlap("backend/routes.py", "backend/routes.py.bak")


@pytest.mark.parametrize(
    ("held_path", "requested_path"),
    [
        ("backend/routes.py", "backend"),
        ("backend", "backend/routes.py"),
        ("backend/api/routes.py", "backend"),
        ("backend", "backend/api/routes.py"),
        ("backend\\", "backend/routes.py"),
        ("backend\\routes.py", "backend"),
        (".\\backend\\routes.py", "./backend/routes.py"),
        ("backend\\.", "backend/sub/handler.py"),
        ("backend", "backend/"),
    ],
)
def test_directory_and_cross_platform_path_overlap_regression(ledger, held_path, requested_path):
    first = ledger["service"].claim(
        claim_request(ledger, ledger["agent_one"], paths=[held_path]),
        ledger["human_one"]["id"],
    )
    second = ledger["service"].claim(
        claim_request(ledger, ledger["agent_two"], paths=[requested_path]),
        ledger["human_two"]["id"],
    )
    assert first.status == ClaimResultStatus.GRANTED
    assert second.status == ClaimResultStatus.CONTESTED
    assert second.conflicts[0].held_by.agent == ledger["agent_one"].id


def test_normalize_path_distinguishes_files_and_directories(tmp_path: Path):
    (tmp_path / "backend").mkdir()
    (tmp_path / "Makefile").write_text("all:\n", encoding="utf-8")
    assert normalize_path("backend", root=tmp_path) == "backend/"
    assert normalize_path("Makefile", root=tmp_path) == "Makefile"
    assert is_directory_path("backend", root=tmp_path) is True
    assert is_directory_path("Makefile", root=tmp_path) is False
    with pytest.raises(ValidationError):
        ClaimCreate(
            project_id="p_1",
            agent_id="a_1",
            paths=["backend", "backend/"],
            intent="duplicate normalized base path",
        )


def test_expired_claim_becomes_stale_and_is_taken_over(ledger):
    old_claim = ledger["service"].claim(
        claim_request(ledger, ledger["agent_one"], paths=["src/auth.py"], lease_seconds=10),
        ledger["human_one"]["id"],
    )
    ledger["clock"][0] += timedelta(seconds=11)
    new_claim = ledger["service"].claim(
        claim_request(ledger, ledger["agent_two"], paths=["src/auth.py"]),
        ledger["human_two"]["id"],
    )
    claims = ledger["service"].list_claims(
        ledger["project"].id,
        statuses=["active", "stale", "abandoned"],
        human_id=ledger["admin"]["id"],
    ).claims
    statuses = {claim.id: claim.status.value for claim in claims}
    assert new_claim.status == ClaimResultStatus.GRANTED
    assert statuses[old_claim.claim_id] == "abandoned"
    assert statuses[new_claim.claim_id] == "active"
    with ledger["repo"].read() as connection:
        notice = connection.execute(
            "SELECT to_agent, kind FROM notices WHERE kind = 'claim_taken_over'"
        ).fetchone()
    assert notice["to_agent"] == ledger["agent_one"].id


def test_heartbeat_renews_only_active_owned_claim(ledger):
    claim = ledger["service"].claim(
        claim_request(ledger, ledger["agent_one"], paths=["src/auth.py"], lease_seconds=20),
        ledger["human_one"]["id"],
    )
    renewed = ledger["service"].heartbeat(
        claim.claim_id,
        ledger["agent_one"].id,
        ledger["human_one"]["id"],
        60,
    )
    before = ledger["clock"][0]
    assert renewed.lease_expires_at == before + timedelta(seconds=60)


def test_heartbeat_rejects_expired_claim(ledger):
    claim = ledger["service"].claim(
        claim_request(ledger, ledger["agent_one"], paths=["src/auth.py"], lease_seconds=1),
        ledger["human_one"]["id"],
    )
    ledger["clock"][0] += timedelta(seconds=2)
    with pytest.raises(ClaimUnavailableError):
        ledger["service"].heartbeat(
            claim.claim_id,
            ledger["agent_one"].id,
            ledger["human_one"]["id"],
            60,
        )


def test_release_is_owned_and_idempotent(ledger):
    claim = ledger["service"].claim(
        claim_request(ledger, ledger["agent_one"], paths=["src/auth.py"]),
        ledger["human_one"]["id"],
    )
    with pytest.raises(ForbiddenError):
        ledger["service"].release(
            claim.claim_id,
            ledger["agent_two"].id,
            ledger["human_two"]["id"],
            "wrong owner",
        )
    released = ledger["service"].release(
        claim.claim_id,
        ledger["agent_one"].id,
        ledger["human_one"]["id"],
        "Finished auth work",
    )
    again = ledger["service"].release(
        claim.claim_id,
        ledger["agent_one"].id,
        ledger["human_one"]["id"],
        "retry",
    )
    assert released.status == "done"
    assert again.already_released
    assert ledger["service"].list_claims(
        ledger["project"].id,
        human_id=ledger["admin"]["id"],
    ).claims == []


def test_protected_path_requires_admin_approval(ledger):
    ledger["service"].add_protected_path(ledger["project"].id, "db/")
    result = ledger["service"].claim(
        claim_request(ledger, ledger["agent_one"], paths=["db/schema.sql"]),
        ledger["human_one"]["id"],
    )
    assert result.status == ClaimResultStatus.NEEDS_APPROVAL
    assert ledger["service"].check(
        ledger["project"].id,
        ["db/schema.sql"],
        "exclusive",
        human_id=ledger["human_one"]["id"],
    ).needs_approval
    approved = ledger["service"].approve_claim(result.claim_id, ledger["admin"]["id"])
    assert approved.status == "active"
    with pytest.raises(ForbiddenError):
        ledger["service"].approve_claim(result.claim_id, ledger["human_one"]["id"])


def test_protected_glob_also_protects_claimed_parent_directory(ledger):
    ledger["service"].add_protected_path(ledger["project"].id, "src/private/*.py")
    result = ledger["service"].claim(
        claim_request(ledger, ledger["agent_one"], paths=["src/"]),
        ledger["human_one"]["id"],
    )
    assert result.status == ClaimResultStatus.NEEDS_APPROVAL


def test_events_are_sequenced_and_replayable(ledger):
    ledger["service"].claim(
        claim_request(ledger, ledger["agent_one"], paths=["src/auth.py"]),
        ledger["human_one"]["id"],
    )
    events = ledger["service"].list_events(
        ledger["project"].id,
        human_id=ledger["admin"]["id"],
    )
    assert [event.seq for event in events] == sorted(event.seq for event in events)
    assert any(event.type == "claim.created" for event in events)
    assert ledger["service"].list_events(
        ledger["project"].id,
        since=events[-1].seq,
        human_id=ledger["admin"]["id"],
    ) == []


def test_unknown_agent_and_project_are_rejected(ledger):
    bad_request = ClaimCreate(
        project_id="missing-project",
        agent_id="missing-agent",
        paths=["src/a.py"],
        intent="test",
    )
    with pytest.raises(NotFoundError):
        ledger["service"].claim(bad_request, ledger["human_one"]["id"])
    with pytest.raises(ValidationError):
        ClaimCreate(project_id="p", agent_id="a", paths=["../escape"], intent="test")


def test_duplicate_project_rejected(ledger):
    with pytest.raises(DuplicateError):
        ledger["service"].create_project(
            ProjectCreate(name="sample", repo_url="https://example.test/sample.git"),
            ledger["admin"]["id"],
        )
    ledger["service"].create_project(
        ProjectCreate(name="local-only"),
        ledger["admin"]["id"],
    )
    with pytest.raises(DuplicateError):
        ledger["service"].create_project(
            ProjectCreate(name="local-only"),
            ledger["admin"]["id"],
        )


def test_protected_extension_and_retry_keep_active_lease(ledger):
    service = ledger["service"]
    project_id = ledger["project"].id
    human = ledger["human_one"]["id"]
    service.add_protected_path(project_id, "db/")
    initial = service.claim(claim_request(ledger, ledger["agent_one"], paths=["app.py"]), human)
    request = claim_request(ledger, ledger["agent_one"], paths=["app.py", "db/schema.sql"])
    pending = service.claim(request, human)
    retry = service.claim(request, human)
    assert pending.status == retry.status == ClaimResultStatus.NEEDS_APPROVAL
    assert retry.reused and retry.claim_id == pending.claim_id != initial.claim_id
    assert [c.id for c in service.list_claims(project_id, human_id=human).claims] == [initial.claim_id]
    attempt = service.claim(
        claim_request(ledger, ledger["agent_two"], paths=["app.py"]), ledger["human_two"]["id"]
    )
    assert attempt.status == ClaimResultStatus.CONTESTED
    service.approve_claim(pending.claim_id, ledger["admin"]["id"])
    renewed = service.claim(request, human)
    assert renewed.claim_id == pending.claim_id
    assert renewed.status == ClaimResultStatus.GRANTED
