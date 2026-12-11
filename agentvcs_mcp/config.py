"""MCP settings from .avcs/config.yml and process environment."""

import os
from pathlib import Path
from typing import Mapping
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, Field, ValidationError, field_validator


class MCPConfigError(ValueError):
    """Raised when MCP server configuration is incomplete or invalid."""


class MCPSettings(BaseModel):
    server_url: str = "http://127.0.0.1:8000"
    project_id: str = Field(min_length=1)
    tool: str = Field(default="custom", min_length=1, max_length=80)
    label: str = Field(default="mcp-agent", min_length=1, max_length=200)
    lease_seconds: int = Field(default=1800, ge=1, le=604800)
    token: str = Field(min_length=1, exclude=True)

    @field_validator("server_url")
    @classmethod
    def validate_server_url(cls, value: str) -> str:
        normalized = value.rstrip("/")
        parsed = urlsplit(normalized)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError("server_url must be an HTTP(S) URL without embedded credentials")
        return normalized


def load_config(
    environ: Mapping[str, str] | None = None,
    working_directory: Path | None = None,
) -> MCPSettings:
    env = os.environ if environ is None else environ
    root = working_directory or Path.cwd()
    config_path = Path(env.get("AGENTVCS_CONFIG", str(root / ".avcs" / "config.yml")))
    values: dict[str, object] = {}
    if config_path.exists():
        try:
            content = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as error:
            raise MCPConfigError(f"could not read MCP config {config_path}: {error}") from error
        if content is None:
            content = {}
        if not isinstance(content, dict):
            raise MCPConfigError(f"MCP config {config_path} must contain a YAML mapping")
        values.update(content)

    overrides = {
        "server_url": "AGENTVCS_SERVER_URL",
        "project_id": "AGENTVCS_PROJECT_ID",
        "tool": "AGENTVCS_TOOL",
        "label": "AGENTVCS_AGENT_LABEL",
        "lease_seconds": "AGENTVCS_LEASE_SECONDS",
    }
    for field, variable in overrides.items():
        if env.get(variable):
            values[field] = env[variable]
    token = env.get("AGENTVCS_TOKEN")
    if not token:
        raise MCPConfigError("AGENTVCS_TOKEN must be set in the MCP server process environment")
    values["token"] = token
    try:
        return MCPSettings.model_validate(values)
    except ValidationError as error:
        raise MCPConfigError(f"invalid MCP configuration: {error}") from error
