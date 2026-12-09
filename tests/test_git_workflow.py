from pathlib import Path

import yaml


WORKFLOW = Path(__file__).parents[1] / ".github" / "workflows" / "agentvcs-verify.yml"


def test_github_actions_workflow_has_pr_and_reusable_enforcement():
    source = WORKFLOW.read_text(encoding="utf-8")
    workflow = yaml.load(source, Loader=yaml.BaseLoader)

    assert "pull_request" in workflow["on"]
    assert workflow["on"]["workflow_call"]["secrets"]["AGENTVCS_TOKEN"]["required"] == "true"
    assert workflow["permissions"]["contents"] == "read"

    steps = workflow["jobs"]["verify"]["steps"]
    run_commands = "\n".join(step.get("run", "") for step in steps)
    assert "python -m pip install -e ." in run_commands
    assert "avcs verify --mode all" in run_commands
    assert "AVCS_BASE_SHA" in source and "AVCS_HEAD_SHA" in source
    assert "${{ secrets.AGENTVCS_TOKEN }}" in source
    assert "${{ vars.AGENTVCS_SERVER_URL }}" in source
    assert "ghp_" not in source
