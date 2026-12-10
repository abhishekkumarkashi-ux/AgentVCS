"""Run the scripted two-client MCP end-to-end demonstration."""

from pathlib import Path
import subprocess
import sys


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEMO_TEST = (
    "tests/test_mcp_stdio.py::"
    "test_mcp_two_agent_stdio_scenario_tools_auth_lease_and_shared_database"
)


def main() -> int:
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", DEMO_TEST],
        cwd=PROJECT_ROOT,
        check=False,
    )
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
