# Getting Started with AgentVCS

This quickstart takes you from a fresh checkout to a running AgentVCS server, verified health checks, and your first claimed file.

## Option A: Local Python (Windows PowerShell or Linux)

1. **Create a Python 3.12 virtual environment and install AgentVCS:**
   ```powershell
   # Windows PowerShell
   py -3.12 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -e ".[dev]"
   avcs --version
   ```
   ```bash
   # Linux / macOS
   python3.12 -m venv .venv
   source .venv/bin/activate
   python -m pip install -e ".[dev]"
   avcs --version
   ```

2. **Initialize the SQLite database (prints the administrator token once):**
   ```powershell
   avcs init --project-name quickstart --human-name Administrator
   ```
   Save the printed `Project ID` and `Administrator token`.

3. **Start the API server:**
   ```powershell
   python -m uvicorn server.main:app --host 127.0.0.1 --port 8000
   ```

4. **Verify health and authentication in a second terminal:**
   ```powershell
   $env:AGENTVCS_SERVER_URL = "http://127.0.0.1:8000"
   $env:AGENTVCS_TOKEN = "<administrator token>"
   avcs login
   Invoke-RestMethod http://127.0.0.1:8000/healthz
   Invoke-RestMethod http://127.0.0.1:8000/readyz
   ```
   *(On Linux, use `export AGENTVCS_SERVER_URL=http://127.0.0.1:8000`, `export AGENTVCS_TOKEN="<token>"`, and `curl -fsS http://127.0.0.1:8000/readyz`.)*

5. **Register an agent, claim a file, and release it:**
   ```powershell
   avcs agent register --project-id <project-id> --tool codex --label dev-1
   avcs claim README.md --project-id <project-id> --agent-id <agent-id> --intent "Quickstart test"
   avcs status --project-id <project-id>
   avcs release <claim-id> --agent-id <agent-id> --summary "Quickstart complete"
   ```

## Option B: Docker Compose

See [installation.md](installation.md) and [DEPLOYMENT.md](../DEPLOYMENT.md) for the hardened non-root container setup.

## Next Steps

- Configure AI clients in [MCP_SETUP.md](../MCP_SETUP.md).
- Run the multi-agent demonstration in [multi-agent-demo.md](multi-agent-demo.md).
- Inspect database and MCP diagnostics with `avcs db info` and `avcs mcp doctor`.
