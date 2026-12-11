# Phase 9 Team Task Manager

Dedicated multi-tier validation application for AgentVCS Phase 9:

- **Backend (`backend/`)**: FastAPI + SQLite REST API with registration, PBKDF2-HMAC-SHA256 login, bearer sessions, and task CRUD/status tracking.
- **Frontend (`frontend/`)**: React + Vite SPA interacting with `/api/*` endpoints.

## Running Backend Tests

```powershell
.\.venv312\Scripts\python.exe -m pytest demo/phase9_task_manager/backend/tests -q
```

## Running Frontend Tests and Build

```powershell
cd demo\phase9_task_manager\frontend
npm install
npm test
npm run build
```

## Running Locally

Start the backend:

```powershell
$env:TASK_MANAGER_DB_PATH = "$PWD\demo\phase9_task_manager\task_manager_local.db"
.\.venv312\Scripts\python.exe -m uvicorn backend.app:app --app-dir demo/phase9_task_manager --host 127.0.0.1 --port 8001
```

Start the frontend dev server in another terminal:

```powershell
cd demo\phase9_task_manager\frontend
npm run dev
```
