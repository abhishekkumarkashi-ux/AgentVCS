# AgentVCS External Beta — Getting Started Guide

This guide walks an independent developer (with no prior checkout or development environment) through installing AgentVCS `v0.1.0`, starting the server, registering two independent agents, connecting them over MCP, and inspecting the live dashboard.

> **Important:** Use a dedicated disposable directory and database (for example `%TEMP%\agentvcs-beta` on Windows or `/tmp/agentvcs-beta` on Linux/macOS) so beta testing never touches existing repositories or databases. Never paste real tokens or credentials into issues or test reports.

---

## 1. Prerequisites

- **Python `3.12`** (`>=3.12,<3.13` — verified on `3.12.10`; Python `3.11` and `3.13+` are rejected by package metadata)
- **Git `2.38+`** (required for repository hooks, `avcs verify`, and `git merge-tree` forecasting)
- **At least one MCP-compatible AI coding client** for interactive testing (optional for automated script verification):
  - OpenAI Codex CLI (`codex-cli`)
  - Claude Code (`claude`)
  - VS Code with GitHub Copilot MCP support
- **Docker Desktop / Engine** *(optional; only needed if testing containerized deployment)*

---

## 2. Clean Installation From Published Release `v0.1.0`

At `v0.1.0`, `agentvcs` is **not published on PyPI** and the GitHub Release page does **not** attach prebuilt `.whl`/`.tar.gz` binaries yet. Install directly from the published `v0.1.0` Git tag inside a fresh virtual environment outside any repository checkout:

### Windows PowerShell

```powershell
mkdir "$env:TEMP\agentvcs-beta\workspace" -Force | Out-Null
cd "$env:TEMP\agentvcs-beta"

py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install "git+https://github.com/abhishekkumarkashi-ux/AgentVCS.git@v0.1.0"

avcs --version
avcs-mcp --version
```

### Linux / macOS (`bash`)

```bash
mkdir -p /tmp/agentvcs-beta/workspace
cd /tmp/agentvcs-beta

python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install "git+https://github.com/abhishekkumarkashi-ux/AgentVCS.git@v0.1.0"

avcs --version
avcs-mcp --version
```

Expected output:

```text
avcs 0.1.0
avcs-mcp 0.1.0
```

> **Alternative (source clone of `v0.1.0`):** If you want local copies of `compose.yaml`, `templates/mcp/`, or `demo/`, clone the release tag separately:
> `git clone --branch v0.1.0 --depth 1 https://github.com/abhishekkumarkashi-ux/AgentVCS.git`
> and run `python -m pip install .` inside the venv.

---

## 3. Initialize Database & Start the Server (Terminal 1)

Always set `AGENTVCS_DATABASE_PATH` explicitly so every terminal points to the same SQLite file instead of silently creating `./agentvcs.db` per working directory.

### Windows PowerShell

```powershell
$base = "$env:TEMP\agentvcs-beta"
$env:AGENTVCS_DATABASE_PATH = "$base\beta.db"
$env:AGENTVCS_REPOSITORIES_ROOT = "$base\repos"
New-Item -ItemType Directory -Force -Path $env:AGENTVCS_REPOSITORIES_ROOT | Out-Null

avcs init --project-name beta-sandbox --human-name BetaAdmin
# Copy the printed Project ID and one-time Administrator token into a secure scratch note.

avcs db info
python -m uvicorn server.main:app --host 127.0.0.1 --port 8000
```

### Linux / macOS (`bash`)

```bash
export AGENTVCS_DATABASE_PATH="/tmp/agentvcs-beta/beta.db"
export AGENTVCS_REPOSITORIES_ROOT="/tmp/agentvcs-beta/repos"
mkdir -p "$AGENTVCS_REPOSITORIES_ROOT"

avcs init --project-name beta-sandbox --human-name BetaAdmin
# Copy the printed Project ID and one-time Administrator token into a secure scratch note.

avcs db info
python -m uvicorn server.main:app --host 127.0.0.1 --port 8000
```

*(If you are already running another service on port `8000`, pass `--port 18000` and update `AGENTVCS_SERVER_URL` accordingly.)*

---

## 4. Verify Health & Provision Two Independent Agent Identities (Terminal 2)

Activate the same `.venv` in a second terminal and set the administrator credentials in memory only:

```powershell
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
$env:AGENTVCS_DATABASE_PATH = "$env:TEMP\agentvcs-beta\beta.db"
$env:AGENTVCS_SERVER_URL = "http://127.0.0.1:8000"
$env:AGENTVCS_TOKEN = "<ADMIN_TOKEN_FROM_INIT>"

Invoke-RestMethod http://127.0.0.1:8000/healthz
Invoke-RestMethod http://127.0.0.1:8000/readyz
avcs login
```

```bash
# Linux / macOS
source .venv/bin/activate
export AGENTVCS_DATABASE_PATH="/tmp/agentvcs-beta/beta.db"
export AGENTVCS_SERVER_URL="http://127.0.0.1:8000"
export AGENTVCS_TOKEN="<ADMIN_TOKEN_FROM_INIT>"

curl -fsS http://127.0.0.1:8000/healthz && echo
curl -fsS http://127.0.0.1:8000/readyz && echo
avcs login
```

Create two **separate** human accounts (never share one token across agents) and grant both access to `<PROJECT_ID>`:

```powershell
avcs human create --name "Beta Agent A"
# Save Human ID (<HUMAN_A_ID>) and Bearer token (<TOKEN_A>)

avcs human create --name "Beta Agent B"
# Save Human ID (<HUMAN_B_ID>) and Bearer token (<TOKEN_B>)

avcs project add-member --project-id <PROJECT_ID> --human-id <HUMAN_A_ID>
avcs project add-member --project-id <PROJECT_ID> --human-id <HUMAN_B_ID>
avcs project members --project-id <PROJECT_ID>
```

Initialize a disposable Git repository directly under `<AGENTVCS_REPOSITORIES_ROOT>\<PROJECT_ID>` so static analysis and Git verification work:

```powershell
$repo = "$env:TEMP\agentvcs-beta\repos\<PROJECT_ID>"
mkdir "$repo\backend" -Force | Out-Null
cd $repo
"export const API_URL = '/api/items';" | Set-Content frontend_ui.js
"def get_items():`n    return []`n" | Set-Content backend\api.py
"# Shared Beta Notes`n" | Set-Content shared_notes.md
git init -b main
git config user.name "Beta Tester"
git config user.email "beta@example.invalid"
git add .
git commit -m "Baseline beta repo"
```

---

## 5. Connect Two Agents Through MCP

Because `pip install git+...@v0.1.0` does not ship `templates/mcp/` files into `site-packages`, configure each client directly using environment-variable forwarding (never hardcode tokens in config files).

Validate each agent's MCP configuration **before** launching the AI client:

```powershell
# Agent A shell:
$env:AGENTVCS_SERVER_URL = "http://127.0.0.1:8000"
$env:AGENTVCS_PROJECT_ID = "<PROJECT_ID>"
$env:AGENTVCS_TOKEN = "<TOKEN_A>"
$env:AGENTVCS_TOOL = "codex"          # or claude_code / copilot / custom
$env:AGENTVCS_AGENT_LABEL = "agent-a"
avcs mcp doctor
avcs doctor --strict
```

Repeat in a separate shell for Agent B with `<TOKEN_B>` and `AGENTVCS_AGENT_LABEL = "agent-b"`.

### Option A: OpenAI Codex CLI (`~/.codex/config.toml` or `.codex/config.toml`)

Use separate `CODEX_HOME` directories for Agent A and Agent B (or launch from separate shells with distinct `AGENTVCS_TOKEN` / `AGENTVCS_AGENT_LABEL`):

```toml
approval_policy = "never"

[mcp_servers.agentvcs]
command = "C:\\Users\\<you>\\AppData\\Local\\Temp\\agentvcs-beta\\.venv\\Scripts\\python.exe"
args = ["-m", "agentvcs_mcp.server"]
env_vars = [
  "AGENTVCS_TOKEN",
  "AGENTVCS_SERVER_URL",
  "AGENTVCS_PROJECT_ID",
  "AGENTVCS_TOOL",
  "AGENTVCS_AGENT_LABEL",
]
default_tools_approval_mode = "approve"
```

*(On Linux/macOS, set `command = "/tmp/agentvcs-beta/.venv/bin/python"`. On Windows, if `codex.exe` is installed inside VS Code's OpenAI ChatGPT extension rather than global `PATH`, invoke it by full path or install standalone `@openai/codex`.)*

### Option B: Claude Code (`.mcp.json`)

```json
{
  "mcpServers": {
    "agentvcs": {
      "type": "stdio",
      "command": "${AGENTVCS_PYTHON}",
      "args": ["-m", "agentvcs_mcp.server"],
      "env": {
        "AGENTVCS_TOKEN": "${AGENTVCS_TOKEN}",
        "AGENTVCS_SERVER_URL": "${AGENTVCS_SERVER_URL}",
        "AGENTVCS_PROJECT_ID": "${AGENTVCS_PROJECT_ID}",
        "AGENTVCS_TOOL": "${AGENTVCS_TOOL}",
        "AGENTVCS_AGENT_LABEL": "${AGENTVCS_AGENT_LABEL}"
      }
    }
  }
}
```

Or register via CLI:

```powershell
claude mcp add --transport stdio --scope project agentvcs -- "$env:TEMP\agentvcs-beta\.venv\Scripts\python.exe" -m agentvcs_mcp.server
claude mcp list
```

### Option C: VS Code / GitHub Copilot (`.vscode/mcp.json`)

```json
{
  "inputs": [
    {
      "id": "agentvcs-token",
      "type": "promptString",
      "description": "AgentVCS human bearer token",
      "password": true
    }
  ],
  "servers": {
    "agentvcs": {
      "type": "stdio",
      "command": "${workspaceFolder}/.venv/Scripts/python.exe",
      "args": ["-m", "agentvcs_mcp.server"],
      "env": {
        "AGENTVCS_SERVER_URL": "http://127.0.0.1:8000",
        "AGENTVCS_PROJECT_ID": "<PROJECT_ID>",
        "AGENTVCS_TOOL": "copilot",
        "AGENTVCS_AGENT_LABEL": "agent-a",
        "AGENTVCS_TOKEN": "${input:agentvcs-token}"
      }
    }
  }
}
```

*(Change `command` to `${workspaceFolder}/.venv/bin/python` on Linux/macOS.)*

> **Agent Coordination Contract Reminder:**
> - `declare_interface_change` delivers `inbox` notices only to other agents **currently holding active claims**. Agents without active claims (or joining afterward) should call `get_ledger()` (`contracts`) or `get_brief()`.
> - When picking orchestration tasks, call `get_ready_tasks()` or select tasks with `status == "ready"` (do not assume list position alone when running tagged `@v0.1.0`).

---

## 6. Open the Live Dashboard

1. Open `http://127.0.0.1:8000/dashboard` in your browser.
2. Enter `<PROJECT_ID>` and `<ADMIN_TOKEN_FROM_INIT>` (kept in browser memory only; never written to `localStorage`).
3. Confirm the connection banner displays `Connected`, then click **Analyze repository** (or use the Orchestration Center to submit/approve goals).

---

## 7. Next Steps

- Execute the test cases in [BETA_TEST_PLAN.md](BETA_TEST_PLAN.md).
- Run the automated reproducible check (`demo/beta_scenario.py`).
- Record results using [TEST_RESULTS_TEMPLATE.md](TEST_RESULTS_TEMPLATE.md) and review [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md).
