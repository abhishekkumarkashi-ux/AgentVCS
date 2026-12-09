"""Trusted inputs used by local Git verification commands."""

from dataclasses import dataclass
import os
from pathlib import Path
from typing import Mapping
from urllib.parse import urlsplit

import yaml


class GitConfigError(ValueError):
    """Raised when target-repository AgentVCS settings are invalid."""


@dataclass(frozen=True)
class GitSettings:
    project_id: str
    server_url: str
    tool: str
    label: str
    require_claim: bool
    base_branch: str


def load_git_settings(
    repository_root: Path,
    config_path: str | Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> GitSettings:
    env = os.environ if environ is None else environ
    path = Path(config_path).expanduser() if config_path else repository_root / ".avcs" / "config.yml"
    if not path.is_absolute():
        path = repository_root / path
    values: object = {}
    if path.exists():
        try:
            values = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as error:
            raise GitConfigError(f"could not read AgentVCS config {path}: {error}") from error
        if values is None:
            values = {}
        if not isinstance(values, dict):
            raise GitConfigError(f"AgentVCS config {path} must contain a YAML mapping")

    project_id = env.get("AGENTVCS_PROJECT_ID") or values.get("project_id") or values.get("project")
    if not isinstance(project_id, str) or not project_id.strip():
        raise GitConfigError(
            f"project_id is required in {path} or AGENTVCS_PROJECT_ID"
        )
    server_url = env.get("AGENTVCS_SERVER_URL") or values.get("server_url") or "http://127.0.0.1:8000"
    if not isinstance(server_url, str):
        raise GitConfigError("server_url must be a URL")
    parsed_url = urlsplit(server_url)
    if (
        parsed_url.scheme not in {"http", "https"}
        or not parsed_url.netloc
        or parsed_url.username is not None
        or parsed_url.password is not None
    ):
        raise GitConfigError("server_url must be an HTTP(S) URL without embedded credentials")

    tool = env.get("AGENTVCS_TOOL") or values.get("tool") or "custom"
    label = env.get("AGENTVCS_AGENT_LABEL") or values.get("label") or "default"
    if not isinstance(tool, str) or not tool.strip():
        raise GitConfigError("tool must be a non-empty string")
    if not isinstance(label, str) or not label.strip():
        raise GitConfigError("label must be a non-empty string")

    require_claim = values.get("require_claim", False)
    if not isinstance(require_claim, bool):
        raise GitConfigError("require_claim must be a YAML boolean")
    if "AGENTVCS_REQUIRE_CLAIM" in env:
        env_value = env["AGENTVCS_REQUIRE_CLAIM"].strip().lower()
        if env_value not in {"true", "false", "1", "0", "yes", "no"}:
            raise GitConfigError("AGENTVCS_REQUIRE_CLAIM must be true or false")
        require_claim = env_value in {"true", "1", "yes"}

    base_branch = env.get("AGENTVCS_BASE_BRANCH") or values.get("base_branch") or "main"
    if not isinstance(base_branch, str) or not base_branch.strip():
        raise GitConfigError("base_branch must be a non-empty string")
    return GitSettings(
        project_id=project_id.strip(),
        server_url=server_url.rstrip("/"),
        tool=tool.strip(),
        label=label.strip(),
        require_claim=require_claim,
        base_branch=base_branch.strip(),
    )
