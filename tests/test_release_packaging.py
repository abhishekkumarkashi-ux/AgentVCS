from importlib import metadata
from pathlib import Path
import re
import subprocess
import sys

from typer.testing import CliRunner

from cli.main import app
from server.main import create_app
from server.version import __version__

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_version_is_centralized_and_consistent_across_cli_api_and_docs():
    assert re.fullmatch(r"\d+\.\d+\.\d+(?:[a-zA-Z0-9.-]+)?", __version__)
    assert metadata.version("agentvcs") == __version__

    runner = CliRunner()
    cli_version = runner.invoke(app, ["--version"])
    assert cli_version.exit_code == 0, cli_version.output
    assert cli_version.output.strip() == f"avcs {__version__}"

    mcp_version = subprocess.run(
        [sys.executable, "-m", "agentvcs_mcp.server", "--version"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert mcp_version.returncode == 0, mcp_version.stderr
    assert mcp_version.stdout.strip() == f"avcs-mcp {__version__}"

    fastapi_app = create_app(":memory:")
    assert fastapi_app.version == __version__
    assert __version__ in (PROJECT_ROOT / "RELEASE_NOTES.md").read_text(encoding="utf-8")
    assert __version__ in (PROJECT_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")


def test_wheel_package_data_includes_migrations_and_dashboard_assets():
    import yaml

    pyproject = (PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = {attr = "server.version.__version__"}' in pyproject
    assert '"server.storage" = ["migrations/*.sql", "migrations_postgres/*.sql"]' in pyproject
    assert '"web" = ["templates/*.html", "static/*.css", "static/*.js"]' in pyproject
    migrations = sorted((PROJECT_ROOT / "server" / "storage" / "migrations").glob("00[1-8]_*.sql"))
    assert len(migrations) == 8
    pg_migrations = sorted((PROJECT_ROOT / "server" / "storage" / "migrations_postgres").glob("00[1-2]_*.sql"))
    assert len(pg_migrations) == 2
    assert (PROJECT_ROOT / "web" / "templates" / "dashboard.html").is_file()
    assert (PROJECT_ROOT / "web" / "static" / "dashboard.js").is_file()
    assert (PROJECT_ROOT / "web" / "static" / "styles.css").is_file()
    for wf in (PROJECT_ROOT / ".github" / "workflows").glob("*.yml"):
        parsed = yaml.safe_load(wf.read_text(encoding="utf-8"))
        assert isinstance(parsed, dict) and "jobs" in parsed
