import json
from pathlib import Path

from typer.testing import CliRunner

from cli.main import app
from server.config import database_diagnostics, database_path
from server.services.core import CoreService
from server.storage.sqlite_repo import SQLiteRepository


def test_database_diagnostics_does_not_create_db_and_flags_conflicts(tmp_path, monkeypatch):
    missing_db = tmp_path / "never-created.db"
    other_db = tmp_path / "other.db"
    monkeypatch.setenv("AGENTVCS_DATABASE_PATH", str(missing_db))
    monkeypatch.setenv("AGENTVCS_DATABASE_URL", f"sqlite:///{other_db.as_posix()}")
    monkeypatch.setenv("AGENTVCS_TOKEN", "secret-token-value-should-not-appear")

    info = database_diagnostics()
    assert info["effective_database_path"] == str(missing_db.resolve())
    assert info["source"] == "AGENTVCS_DATABASE_PATH"
    assert info["configuration_conflict"] is True
    assert info["exists"] is False
    assert not missing_db.exists()
    assert "secret-token-value-should-not-appear" not in json.dumps(info)
    assert database_path() == str(missing_db.resolve())


def test_cli_db_info_reports_initialized_migrations(tmp_path, monkeypatch):
    db_file = tmp_path / "diag.db"
    repo = SQLiteRepository(db_file)
    CoreService(repo).initialize("diag-project", "Admin")

    monkeypatch.delenv("AGENTVCS_DATABASE_PATH", raising=False)
    monkeypatch.setenv("AGENTVCS_DATABASE_URL", f"sqlite:///{db_file.as_posix()}")

    runner = CliRunner()
    result = runner.invoke(app, ["db", "info"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["effective_database_path"] == str(db_file.resolve())
    assert payload["source"] == "AGENTVCS_DATABASE_URL"
    assert payload["configuration_conflict"] is False
    assert payload["exists"] is True
    assert payload["journal_mode"].lower() == "wal"
    assert "007_phase7_tokens_and_audit" in payload["applied_migrations"]
