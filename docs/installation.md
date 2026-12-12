# Installation Guide

AgentVCS requires **Python 3.12** (`>=3.12,<3.13`), SQLite (bundled with Python), and **Git 2.38+** (recommended for `git merge-tree --write-tree`).

---

## A. Local Python Installation (From Wheel or Source)

### 1. Create a clean Python 3.12 virtual environment

```powershell
# Windows PowerShell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python --version
```

```bash
# Linux / macOS
python3.12 -m venv .venv
source .venv/bin/activate
python --version
```

### 2. Install AgentVCS

> **Distribution status (`v0.1.0`):** `agentvcs` is **not** published on PyPI, and the `v0.1.0` GitHub Release currently contains automatic source archives only (no attached `.whl` or `.tar.gz` assets yet). External beta testers without a source checkout should install directly from the `v0.1.0` Git tag; see also [External Beta Getting Started](beta-testing/GETTING_STARTED.md).

From the published `v0.1.0` Git tag (no local clone required):

```powershell
python -m pip install --upgrade pip
python -m pip install "git+https://github.com/abhishekkumarkashi-ux/AgentVCS.git@v0.1.0"
```

Or from a cloned `v0.1.0` checkout (recommended if you also want local `templates/mcp/`, `compose.yaml`, `compose.prod.yaml`, and `demo/`):

```powershell
git clone --branch v0.1.0 --depth 1 https://github.com/abhishekkumarkashi-ux/AgentVCS.git
cd AgentVCS
python -m pip install --upgrade pip
python -m pip install .
```

Or after building a wheel locally inside a checkout (`python -m pip install ".[release]"` then `python -m build`):

```powershell
python -m pip install dist\agentvcs-0.1.0-py3-none-any.whl
```

Verify the installed entry points:

```powershell
avcs --version
avcs-mcp --version
```

*(Note: `pip install git+...@v0.1.0` and built wheels install `server`, `cli`, `agentvcs_mcp`, `web`, `action`, `demo`, SQLite/PostgreSQL migrations, and web static assets. Repository-root files such as `templates/mcp/`, `compose.yaml`, `compose.prod.yaml`, and `.env.example` are not copied into Python `site-packages`; use inline MCP snippets from [MCP_SETUP.md](../MCP_SETUP.md) or [GETTING_STARTED.md](beta-testing/GETTING_STARTED.md) unless working from a clone.)*

### 3. Initialize database and administrator token

Always export `AGENTVCS_DATABASE_PATH` identically in every shell running `avcs init` or `uvicorn server.main:app`. Without it, SQLite resolves `./agentvcs.db` relative to each terminal's current directory and silently creates separate databases. Client commands (`avcs login`, `avcs claim`, `avcs-mcp`) talk over HTTP to `AGENTVCS_SERVER_URL`, not SQLite directly.

```powershell
$env:AGENTVCS_DATABASE_PATH = (Join-Path $PWD "agentvcs.db")
avcs init --project-name chapter-project --human-name Administrator
avcs db info
```

```bash
export AGENTVCS_DATABASE_PATH="$PWD/agentvcs.db"
avcs init --project-name chapter-project --human-name Administrator
avcs db info
```

Record the printed `Project ID` and one-time `Administrator token`.

### 4. Start the server and verify health

In the **same terminal** (or after setting the same `AGENTVCS_DATABASE_PATH`):

```powershell
$env:AGENTVCS_TOKEN = "<administrator token>"
$env:AGENTVCS_SERVER_URL = "http://127.0.0.1:8000"
python -m uvicorn server.main:app --host 127.0.0.1 --port 8000
```

In a second terminal (with `AGENTVCS_SERVER_URL` and `AGENTVCS_TOKEN` exported):

```powershell
avcs login
# Windows PowerShell:
Invoke-RestMethod http://127.0.0.1:8000/healthz
Invoke-RestMethod http://127.0.0.1:8000/readyz
# Linux:
# curl -fsS http://127.0.0.1:8000/healthz && curl -fsS http://127.0.0.1:8000/readyz
```

### 5. Register projects, human members, agents, and open the dashboard

Create additional human accounts and grant them project membership directly from CLI (with your admin `AGENTVCS_TOKEN` active), then register dedicated agent sessions under each human's own token:

```powershell
# Administrator commands (Windows PowerShell):
avcs project register --name backend-service
$h = avcs human create --name "Backend Agent Owner"
# Copy printed Human ID and one-time Bearer token securely:
avcs project add-member --project-id <project-id> --human-id <human-id>
avcs project members --project-id <project-id>

# In the Backend developer shell (using Backend Agent Owner's own token):
$env:AGENTVCS_TOKEN = "<backend-human-token>"
avcs agent register --project-id <project-id> --tool codex --label backend
avcs doctor --strict
```

```bash
# Equivalent Linux / macOS commands:
avcs project register --name backend-service
avcs human create --name "Backend Agent Owner"
avcs project add-member --project-id <project-id> --human-id <human-id>
AGENTVCS_TOKEN="<backend-human-token>" avcs agent register --project-id <project-id> --tool codex --label backend
```

Open `http://127.0.0.1:8000/dashboard` in your browser and connect using the `Project ID` and bearer token (held in memory only).

---

## B. Docker Installation

### Prerequisites

- Docker Engine `29+` and Docker Compose v2/v5 (verified locally on Docker `29.10.1`, Compose `v5.8.1`).

### 1. Start the hardened Compose stack

```powershell
docker compose up --build -d
docker compose ps
```

`compose.yaml` binds `127.0.0.1:8000:8080` (host port `8000` to container port `8080`), mounts persistent volume `agentvcs-data` at `/data`, sets `AGENTVCS_DATABASE_PATH=/data/agentvcs.db`, runs as UID/GID `10001`, drops all Linux capabilities, enables `read_only: true` with `/tmp` `tmpfs`, and probes `/readyz` on container port `8080`.

### 2. Initialize the container database

Run `avcs init` inside the container so `/data/agentvcs.db` is initialized on the persistent volume:

```powershell
docker compose exec agentvcs avcs init --project-name prod-project --human-name ProdAdmin
docker compose exec agentvcs avcs db info
```

### 3. Verify health and connect host CLI

```powershell
Invoke-RestMethod http://127.0.0.1:8000/readyz
$env:AGENTVCS_SERVER_URL = "http://127.0.0.1:8000"
$env:AGENTVCS_TOKEN = "<administrator token>"
avcs login
```

### 4. Backup, restore, stop, and restart

```powershell
# Online SQLite backup inside the container volume:
docker compose exec agentvcs avcs db backup

# Safe restart (preserves agentvcs-data volume):
docker compose stop
docker compose start
Invoke-RestMethod http://127.0.0.1:8000/readyz
```

For full restore steps, see [BACKUP_RESTORE.md](../BACKUP_RESTORE.md). Never run `docker compose down -v` on a production database.

---

## C. Development Installation

```powershell
git clone https://github.com/abhishekkumarkashi-ux/AgentVCS.git
cd AgentVCS
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev,release]"
```

Run tests, static checks, and the development server:

```powershell
python -m pip check
python -m compileall -q server cli agentvcs_mcp web action demo tests
node --check web/static/dashboard.js
python -m pytest -v
python -m pytest -v demo/sample_project/tests
python -m uvicorn server.main:app --host 127.0.0.1 --port 8000 --reload
```
