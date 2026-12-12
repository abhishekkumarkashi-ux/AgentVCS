# Phase 13 First-Time User Quick-Start Guide

Verified on clean Python `3.12.10` (Windows PowerShell) and Linux (`python:3.12-slim`) virtual environments with zero pre-existing database.

## 1. Windows PowerShell Quick Start

```powershell
git clone https://github.com/abhishekkumarkashi-ux/AgentVCS.git
cd AgentVCS
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install .

$env:AGENTVCS_DATABASE_PATH = (Join-Path $PWD "agentvcs.db")
avcs init --project-name my-team-project --human-name LeadAdmin
# Store the printed Project ID and one-time Administrator token securely!
$env:AGENTVCS_TOKEN = "<admin-token>"
$env:AGENTVCS_SERVER_URL = "http://127.0.0.1:8000"
python -m uvicorn server.main:app --host 127.0.0.1 --port 8000
```

In a second terminal:
```powershell
.\.venv\Scripts\Activate.ps1
$env:AGENTVCS_SERVER_URL = "http://127.0.0.1:8000"
$env:AGENTVCS_TOKEN = "<admin-token>"
avcs login
Invoke-RestMethod http://127.0.0.1:8000/readyz
```

## 2. Linux / macOS Quick Start

```bash
git clone https://github.com/abhishekkumarkashi-ux/AgentVCS.git
cd AgentVCS
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install .

export AGENTVCS_DATABASE_PATH="$PWD/agentvcs.db"
avcs init --project-name my-team-project --human-name LeadAdmin
export AGENTVCS_TOKEN="<admin-token>"
export AGENTVCS_SERVER_URL="http://127.0.0.1:8000"
python -m uvicorn server.main:app --host 127.0.0.1 --port 8000
```

Verify readiness in another shell:
```bash
curl -fsS http://127.0.0.1:8000/readyz
avcs doctor --strict
```

Open `http://127.0.0.1:8000/dashboard` to view agents, claims, dependency graphs, approvals, and live orchestration waves.
