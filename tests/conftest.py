from datetime import datetime, timezone

import pytest

from server.models.schemas import AgentCreate, ProjectCreate
from server.services.core import CoreService
from server.storage.sqlite_repo import SQLiteRepository


@pytest.fixture
def ledger(tmp_path):
    database = tmp_path / "ledger.db"
    repository = SQLiteRepository(database)
    clock_state = [datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)]
    service = CoreService(repository, clock=lambda: clock_state[0])
    admin, admin_token = service.create_human("Admin", is_admin=True)
    human_one, token_one = service.create_human("Asha")
    human_two, token_two = service.create_human("Ravi")
    project = service.create_project(
        ProjectCreate(name="sample", repo_url="https://example.test/sample.git"),
        admin["id"],
    )
    service.add_project_member(project.id, human_one["id"], admin["id"])
    service.add_project_member(project.id, human_two["id"], admin["id"])
    agent_one = service.register_agent(
        AgentCreate(project_id=project.id, tool="codex", label="agent-one"),
        human_one["id"],
    )
    agent_two = service.register_agent(
        AgentCreate(project_id=project.id, tool="claude_code", label="agent-two"),
        human_two["id"],
    )
    return {
        "repo": repository,
        "service": service,
        "clock": clock_state,
        "admin": admin,
        "admin_token": admin_token,
        "human_one": human_one,
        "token_one": token_one,
        "human_two": human_two,
        "token_two": token_two,
        "project": project,
        "agent_one": agent_one,
        "agent_two": agent_two,
    }
