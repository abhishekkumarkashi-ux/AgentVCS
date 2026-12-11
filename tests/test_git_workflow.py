import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
import yaml


WORKFLOW = Path(__file__).parents[1] / ".github" / "workflows" / "agentvcs-verify.yml"
TESTS_WORKFLOW = Path(__file__).parents[1] / ".github" / "workflows" / "tests.yml"


def _find_bash() -> str | None:
    if sys.platform == "win32":
        git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
        if git_bash.is_file():
            return str(git_bash)
    return shutil.which("bash")


def test_github_actions_workflow_has_pr_and_reusable_enforcement():
    source = WORKFLOW.read_text(encoding="utf-8")
    workflow = yaml.load(source, Loader=yaml.BaseLoader)

    assert "pull_request" in workflow["on"]
    assert workflow["on"]["workflow_call"]["secrets"]["AGENTVCS_TOKEN"]["required"] == "true"
    assert workflow["permissions"]["contents"] == "read"

    steps = workflow["jobs"]["verify"]["steps"]
    config_step = steps[0]
    assert config_step["id"] == "config"
    assert set(config_step["env"].keys()) == {
        "AGENTVCS_SERVER_URL",
        "AGENTVCS_PROJECT_ID",
        "AGENTVCS_TOKEN",
    }
    for dependent_step in steps[1:]:
        assert dependent_step["if"] == "steps.config.outputs.configured == 'true'"

    run_commands = "\n".join(step.get("run", "") for step in steps)
    assert "python -m pip install -e ." in run_commands
    assert "avcs verify --mode all" in run_commands
    assert "AVCS_BASE_SHA" in source and "AVCS_HEAD_SHA" in source
    assert "${{ secrets.AGENTVCS_TOKEN }}" in source
    assert "${{ vars.AGENTVCS_SERVER_URL }}" in source
    assert "${{ vars.AGENTVCS_PROJECT_ID }}" in source
    assert "ghp_" not in source


def test_standard_tests_and_docker_checks_remain_mandatory():
    tests_workflow = yaml.load(TESTS_WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    jobs = tests_workflow["jobs"]
    assert "verify" in jobs and "if" not in jobs["verify"]
    assert "docker" in jobs and "if" not in jobs["docker"]
    for step in jobs["verify"]["steps"] + jobs["docker"]["steps"]:
        assert "steps.config.outputs.configured" not in str(step.get("if", ""))


@pytest.mark.parametrize(
    ("env_overrides", "expected_configured", "expected_missing"),
    [
        ({}, "false", ["AGENTVCS_SERVER_URL", "AGENTVCS_PROJECT_ID", "AGENTVCS_TOKEN"]),
        (
            {
                "AGENTVCS_SERVER_URL": "https://avcs.example.invalid",
                "AGENTVCS_PROJECT_ID": "p_123",
            },
            "false",
            ["AGENTVCS_TOKEN"],
        ),
        (
            {"AGENTVCS_TOKEN": "avcs_secret_test_token_value"},
            "false",
            ["AGENTVCS_SERVER_URL", "AGENTVCS_PROJECT_ID"],
        ),
        (
            {
                "AGENTVCS_SERVER_URL": "https://avcs.example.invalid",
                "AGENTVCS_PROJECT_ID": "p_123",
                "AGENTVCS_TOKEN": "avcs_secret_test_token_value",
            },
            "true",
            [],
        ),
    ],
)
def test_agentvcs_verify_config_step_behavior(tmp_path: Path, env_overrides, expected_configured, expected_missing):
    bash = _find_bash()
    assert bash is not None, "bash must be available to validate workflow config step"

    workflow = yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    config_script = workflow["jobs"]["verify"]["steps"][0]["run"]
    output_file = tmp_path / "github_output.txt"
    summary_file = tmp_path / "github_summary.txt"

    env = {"PATH": os.environ.get("PATH", ""), "GITHUB_OUTPUT": str(output_file), "GITHUB_STEP_SUMMARY": str(summary_file)}
    env.update(env_overrides)

    proc = subprocess.run(
        [bash, "-c", config_script],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert f"configured={expected_configured}" in output_file.read_text(encoding="utf-8")

    combined_output = proc.stdout + proc.stderr + summary_file.read_text(encoding="utf-8") if summary_file.exists() else proc.stdout + proc.stderr
    if expected_configured == "false":
        assert "AgentVCS ownership verification skipped because no hosted AgentVCS server is configured" in proc.stdout
        for name in expected_missing:
            assert name in proc.stdout
    else:
        assert "skipped" not in combined_output

    if "AGENTVCS_TOKEN" in env_overrides:
        secret_value = env_overrides["AGENTVCS_TOKEN"]
        assert secret_value not in proc.stdout
        assert secret_value not in proc.stderr
        assert secret_value not in output_file.read_text(encoding="utf-8")
        if summary_file.exists():
            assert secret_value not in summary_file.read_text(encoding="utf-8")
