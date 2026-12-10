from fastapi.testclient import TestClient

from server.analysis.graph import blast_radius, build_dependency_graph, compare_contracts
from server.analysis.python_ast import analyze_source, scan_python_sources
from server.analysis.service import AnalysisService
from server.main import create_app
from server.models.schemas import ClaimCreate, ContractCreate, ContractKind, ProjectCreate


def test_ast_extracts_public_symbols_methods_imports_calls_and_annotations():
    result = analyze_source(
        "src/auth.py",
        """from .tokens import validate as check
LIMIT: int = 3

@service
class Auth:
    def verify(self, token: str, *, strict: bool = True) -> bool:
        return check(token)

def authenticate(token: str) -> bool:
    return Auth().verify(token)
""",
    )

    symbols = {symbol["qualified_name"]: symbol for symbol in result["symbols"]}
    assert result["module"] == "src.auth"
    assert symbols["Auth"]["kind"] == "class"
    assert symbols["Auth"]["decorators"] == ["service"]
    assert symbols["Auth.verify"]["kind"] == "method"
    assert symbols["Auth.verify"]["parameters"][1]["required"] is True
    assert symbols["Auth.verify"]["returns"] == "bool"
    assert symbols["LIMIT"]["annotation"] == "int"
    assert symbols["authenticate"]["public"] is True
    assert result["imports"][0]["module"] == "tokens"
    assert result["imports"][0]["level"] == 1
    assert any(call["name"] == "check" for call in result["calls"])


def test_ast_syntax_errors_are_reported_without_execution():
    result = analyze_source("bad.py", "raise RuntimeError('must not run')\ndef broken(:\n")
    assert result["syntax_error"]["line"] == 2
    assert result["symbols"] == []


def test_ast_does_not_execute_source_or_return_string_literals_as_metadata(tmp_path):
    marker = tmp_path / "source-was-executed"
    secret_literal = "private-literal-value"
    result = analyze_source(
        "safe.py",
        f"@route({secret_literal!r})\ndef f(value: {secret_literal!r}):\n"
        f"    open({str(marker)!r}, 'w').write('executed')\n",
    )
    assert not marker.exists()
    assert secret_literal not in str(result)


def test_scan_skips_generated_and_configured_exclusions_and_rejects_traversal(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "generated").mkdir()
    (tmp_path / ".venv").mkdir()
    (tmp_path / "src" / "app.py").write_text("value = 1\n", encoding="utf-8")
    (tmp_path / "generated" / "code.py").write_text("value = 2\n", encoding="utf-8")
    (tmp_path / ".venv" / "site.py").write_text("value = 3\n", encoding="utf-8")

    scanned = scan_python_sources(tmp_path)
    assert set(scanned) == {"src/app.py"}
    assert set(scan_python_sources(tmp_path, ["src/**"])) == set()
    try:
        scan_python_sources(tmp_path, ["../outside/**"])
    except ValueError as error:
        assert "repository-relative" in str(error)
    else:
        raise AssertionError("path traversal exclusion should be rejected")


def test_dependency_resolution_tracks_relative_and_unresolved_imports():
    files = {
        "src/database.py": analyze_source("src/database.py", "def connect():\n    return None\n"),
        "src/auth.py": analyze_source(
            "src/auth.py",
            "from .database import connect\nimport missing_package\n\ndef authenticate():\n    return connect()\n",
        ),
        "src/api.py": analyze_source(
            "src/api.py",
            "from .auth import authenticate\n\ndef route():\n    return authenticate()\n",
        ),
    }

    graph = build_dependency_graph(files)
    auth_imports = [
        edge for edge in graph["edges"]
        if edge["source"] == "file:src/auth.py" and edge["type"] in {"import", "from_import"}
    ]
    assert any(edge["target"] == "file:src/database.py" and edge["resolution"] == "resolved" for edge in auth_imports)
    assert any(edge["target"] is None and edge["resolution"] == "unresolved" for edge in auth_imports)
    impact = blast_radius(graph, ["src/database.py"], depth=5)
    assert [(item["path"], item["distance"]) for item in impact["affected_files"]] == [
        ("src/auth.py", 1),
        ("src/api.py", 2),
    ]


def test_blast_radius_stops_at_depth_and_handles_cycles():
    files = {
        "a.py": analyze_source("a.py", "import b\n"),
        "b.py": analyze_source("b.py", "import a\nimport c\n"),
        "c.py": analyze_source("c.py", "import b\n"),
    }
    graph = build_dependency_graph(files)

    direct = blast_radius(graph, ["a.py"], depth=1)
    assert [item["path"] for item in direct["affected_files"]] == ["b.py"]
    full = blast_radius(graph, ["a.py"], depth=8)
    assert {item["path"] for item in full["affected_files"]} == {"b.py", "c.py"}


def test_contract_comparison_detects_breaking_changes_and_ignores_body_edits():
    before = {
        "api.py": analyze_source(
            "api.py",
            "def fetch(key: str) -> str:\n    return key\n"
            "def old_name(value: int) -> bool: return True\n"
            "class Client:\n    def run(self): pass\n",
        )["symbols"]
    }
    after = {
        "api.py": analyze_source(
            "api.py",
            "def fetch(key: str, required: bool) -> bytes:\n    return b''\n"
            "def new_name(value: int) -> bool: return True\n"
            "class Client:\n    pass\n",
        )["symbols"]
    }

    changes = compare_contracts(before, after, has_previous=True)
    kinds = {change["kind"] for change in changes}
    assert "renamed_symbol" in kinds
    assert "parameter_change" in kinds
    assert "return_annotation_change" in kinds
    assert "removed_public_symbol" in kinds
    assert all(change["breaking"] for change in changes)

    optional_parameter = compare_contracts(
        {"api.py": analyze_source("api.py", "def f(value: int): pass\n")["symbols"]},
        {"api.py": analyze_source("api.py", "def f(value: int, enabled: bool = False): pass\n")["symbols"]},
        has_previous=True,
    )
    assert len(optional_parameter) == 1
    assert optional_parameter[0]["breaking"] is False

    same = {
        "api.py": analyze_source(
            "api.py",
            "def fetch(key: str) -> str:\n    return key.upper()\n"
            "def old_name(value: int) -> bool: return False\n"
            "class Client:\n    def run(self): return None\n",
        )["symbols"]
    }
    assert compare_contracts(before, same, has_previous=True) == []


def test_analysis_persists_incremental_snapshots_and_notifies_only_affected_claims(ledger, tmp_path):
    root = tmp_path / "repository"
    (root / "src").mkdir(parents=True)
    (root / "docs").mkdir()
    (root / "src" / "auth.py").write_text(
        "def authenticate(token: str) -> bool:\n    return bool(token)\n",
        encoding="utf-8",
    )
    (root / "src" / "api.py").write_text(
        "from .auth import authenticate\n\ndef route(token: str):\n    return authenticate(token)\n",
        encoding="utf-8",
    )
    (root / "docs" / "guide.py").write_text("def helper(): pass\n", encoding="utf-8")

    service = AnalysisService(ledger["repo"], clock=lambda: ledger["clock"][0])
    project_id = ledger["project"].id
    first = service.analyze_project(project_id, ledger["admin"]["id"], root)
    assert first["parsed_count"] == 3
    assert first["contract_changes"] == []

    agent_one = ledger["agent_one"]
    agent_two = ledger["agent_two"]
    for agent, human, path in (
        (agent_one, ledger["human_one"], "docs/guide.py"),
        (agent_two, ledger["human_two"], "src/api.py"),
    ):
        ledger["service"].claim(
            ClaimCreate(
                project_id=project_id,
                agent_id=agent.id,
                paths=[path],
                intent="Working on a dependent file",
            ),
            human["id"],
        )

    declared = ledger["service"].declare_interface_change(
        ContractCreate(
            project_id=project_id,
            agent_id=agent_one.id,
            target="src/auth.py",
            kind=ContractKind.SIGNATURE,
            before="authenticate(token)",
            after="authenticate(token, required)",
            expected_impact="May change callers",
        ),
        ledger["human_one"]["id"],
    )
    assert declared.likely_impact["analysis_complete"] is True
    assert declared.likely_impact["affected_agents"] == [agent_two.id]
    assert declared.likely_impact["affected_files"] == ["src/api.py"]

    (root / "src" / "auth.py").write_text(
        "def authenticate(token: str, required: bool) -> bytes:\n    return b''\n",
        encoding="utf-8",
    )
    second = service.analyze_project(project_id, ledger["admin"]["id"], root)
    assert second["parsed_count"] == 1
    assert second["reused_count"] == 2
    assert any(change["breaking"] for change in second["contract_changes"])
    assert any(item["path"] == "src/api.py" for item in second["contract_changes"][0]["affected_files"])

    notices_one = ledger["service"].list_inbox(
        project_id, agent_one.id, ledger["human_one"]["id"], unread_only=False, mark_read=False
    )
    notices_two = ledger["service"].list_inbox(
        project_id, agent_two.id, ledger["human_two"]["id"], unread_only=False, mark_read=False
    )
    assert not any(notice.kind == "interface_change_detected" for notice in notices_one)
    detected_notice = next(
        notice for notice in notices_two if notice.kind == "interface_change_detected"
    )
    assert detected_notice.payload["severity"] == "high"
    assert detected_notice.payload["changed_files"] == ["src/auth.py"]
    assert detected_notice.payload["affected_files"] == ["src/api.py"]
    assert detected_notice.payload["reason"]
    assert any(notice.kind == "interface_change_detected" for notice in notices_two)

    repeated = service.analyze_project(project_id, ledger["admin"]["id"], root)
    assert repeated["parsed_count"] == 0
    assert repeated["reused_count"] == 3
    assert repeated["contract_changes"] == []
    notices_after_repeat = ledger["service"].list_inbox(
        project_id, agent_two.id, ledger["human_two"]["id"], unread_only=False, mark_read=False
    )
    assert sum(
        notice.kind == "interface_change_detected" for notice in notices_after_repeat
    ) == 1

    excluded = service.analyze_project(
        project_id,
        ledger["admin"]["id"],
        root,
        exclusions=["src/auth.py"],
    )
    assert "src/auth.py" not in excluded["deleted_files"]
    assert excluded["contract_changes"] == []

    (root / "src" / "auth.py").write_text("def authenticate(:\n", encoding="utf-8")
    syntax_error_run = service.analyze_project(project_id, ledger["admin"]["id"], root)
    assert syntax_error_run["warnings"][0]["kind"] == "syntax_error"
    assert syntax_error_run["contract_changes"] == []


def test_analysis_api_authorizes_project_and_serves_dashboard_and_replay(tmp_path, monkeypatch):
    repository_root = tmp_path / "repositories"
    monkeypatch.setenv("AGENTVCS_REPOSITORIES_ROOT", str(repository_root))
    app = create_app(str(tmp_path / "analysis-api.db"))
    service = app.state.service
    admin, token = service.create_human("Project Admin", is_admin=True)
    project = service.create_project(
        ProjectCreate(
            name="dashboard",
            repo_url="https://user:password@github.com/org/repo.git?token=private",
        ),
        admin["id"],
    )
    repository_root.mkdir()
    project_checkout = repository_root / project.id
    project_checkout.mkdir()
    (project_checkout / "one.py").write_text("def one(): pass\n", encoding="utf-8")
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {token}"}
    _guest, guest_token = service.create_human("Not a project member")
    guest_headers = {"Authorization": f"Bearer {guest_token}"}

    assert client.get("/dashboard").status_code == 200
    assert client.get("/static/dashboard.js").status_code == 200
    assert client.get("/dashboard/overview", params={"project_id": project.id}).status_code == 401
    assert client.get(
        "/dashboard/overview",
        headers=guest_headers,
        params={"project_id": project.id},
    ).status_code == 403
    analyzed = client.post("/analysis", headers=headers, json={"project_id": project.id})
    assert analyzed.status_code == 200, analyzed.text
    assert analyzed.json()["file_count"] == 1
    graph = client.get(
        "/analysis/graph",
        headers=headers,
        params={"project_id": project.id},
    )
    assert graph.status_code == 200
    assert graph.json()["nodes"][0]["kind"] == "file"
    inspected = client.get(
        "/analysis/contracts/inspect",
        headers=headers,
        params={"project_id": project.id, "target": "one.py"},
    )
    assert inspected.status_code == 200
    assert inspected.json()["contracts"][0]["symbol"]["qualified_name"] == "one"
    overview = client.get(
        "/dashboard/overview",
        headers=headers,
        params={"project_id": project.id},
    )
    assert overview.status_code == 200
    assert overview.json()["project"]["name"] == "dashboard"
    assert overview.json()["project"]["repo_url"] == "https://github.com/org/repo.git"
    assert "password" not in overview.text and "private" not in overview.text
    assert overview.json()["analysis"]["file_count"] == 1
    assert client.post(
        "/analysis",
        headers=headers,
        json={"project_id": project.id, "exclusions": ["../outside"]},
    ).status_code == 422

    with client.stream(
        "GET",
        "/stream",
        headers={**headers, "Last-Event-ID": "0"},
        params={"project_id": project.id},
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        lines = iter(response.iter_lines())
        first_event = next(line for line in lines if line.startswith("id: "))
        first_id = int(first_event.split(":", 1)[1])
        assert first_id > 0
        event_data = next(line for line in lines if line.startswith("data: "))
        assert "password" not in event_data and "private" not in event_data
    with client.stream(
        "GET",
        "/stream",
        headers={**headers, "Last-Event-ID": str(first_id)},
        params={"project_id": project.id},
    ) as response:
        assert response.status_code == 200
        replayed_event = next(line for line in response.iter_lines() if line.startswith("id: "))
        assert int(replayed_event.split(":", 1)[1]) > first_id
