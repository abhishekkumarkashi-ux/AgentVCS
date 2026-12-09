import pytest

from agentvcs_mcp.config import MCPConfigError, load_config


def test_loads_project_context_from_yaml_and_secret_from_environment(tmp_path):
    config = tmp_path / "config.yml"
    config.write_text(
        """server_url: https://ledger.example.test
project_id: p_demo
tool: codex
label: workstation-agent
lease_seconds: 900
""",
        encoding="utf-8",
    )
    settings = load_config(
        environ={
            "AGENTVCS_CONFIG": str(config),
            "AGENTVCS_TOKEN": "private-token",
        }
    )
    assert settings.server_url == "https://ledger.example.test"
    assert settings.project_id == "p_demo"
    assert settings.tool == "codex"
    assert settings.label == "workstation-agent"
    assert settings.lease_seconds == 900
    assert "token" not in settings.model_dump()


def test_environment_overrides_yaml_context(tmp_path):
    config = tmp_path / "config.yml"
    config.write_text("project_id: p_yaml\ntool: custom\n", encoding="utf-8")
    settings = load_config(
        environ={
            "AGENTVCS_CONFIG": str(config),
            "AGENTVCS_TOKEN": "private-token",
            "AGENTVCS_PROJECT_ID": "p_environment",
            "AGENTVCS_TOOL": "claude_code",
            "AGENTVCS_LEASE_SECONDS": "120",
        }
    )
    assert settings.project_id == "p_environment"
    assert settings.tool == "claude_code"
    assert settings.lease_seconds == 120


def test_missing_token_or_project_context_is_rejected_without_disclosing_token(tmp_path):
    with pytest.raises(MCPConfigError, match="AGENTVCS_TOKEN"):
        load_config(environ={}, working_directory=tmp_path)

    with pytest.raises(MCPConfigError, match="project_id"):
        load_config(environ={"AGENTVCS_TOKEN": "private-token"}, working_directory=tmp_path)


def test_invalid_config_and_server_url_are_rejected(tmp_path):
    config = tmp_path / "config.yml"
    config.write_text("project_id: p_demo\nserver_url: ftp://invalid\n", encoding="utf-8")
    with pytest.raises(MCPConfigError, match="server_url"):
        load_config(
            environ={
                "AGENTVCS_CONFIG": str(config),
                "AGENTVCS_TOKEN": "private-token",
            }
        )
