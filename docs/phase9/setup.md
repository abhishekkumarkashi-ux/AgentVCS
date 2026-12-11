# Phase 9 Test Project Setup

The Phase 9 validation project (`demo/phase9_task_manager/`) is a self-contained Team Task Management application designed strictly as an AgentVCS coordination target. It leaves `demo/sample_project/` unchanged.

## Components

- **Backend (`demo/phase9_task_manager/backend/`):**
  - `config.py`: `TASK_MANAGER_DB_PATH` configuration (defaults to local SQLite file).
  - `database.py`: SQLite schema (`users`, `sessions`, `tasks`) with foreign keys and `busy_timeout`.
  - `auth.py`: PBKDF2-HMAC-SHA256 password hashing and SHA-256 hashed bearer session tokens.
  - `schemas.py`: Pydantic request/response models (`UserRegister`, `UserLogin`, `TaskCreate`, `TaskUpdate`, `TaskResponse`, `TaskListResponse`).
  - `repository.py`: SQLite user and task CRUD operations.
  - `routes.py`: REST endpoints under `/api/health`, `/api/auth/*`, and `/api/tasks*`.
  - `app.py`: FastAPI `create_app()` factory with CORS configured for Vite (`127.0.0.1:5173`, `localhost:5173`).
  - `tests/test_task_manager_api.py`: Automated API and SQLite persistence tests.

- **Frontend (`demo/phase9_task_manager/frontend/`):**
  - React 18 + Vite 5 SPA (`src/App.jsx`, `src/api/client.js`, `src/components/AuthForm.jsx`, `TaskForm.jsx`, `TaskList.jsx`).
  - `tests/client.test.mjs`: Automated client contract tests using `node --test`.

## Verification Commands

### Backend (Windows & Linux Python 3.12)

```powershell
.\.venv312\Scripts\python.exe -m pytest demo/phase9_task_manager/backend/tests -q
```

### Frontend (`node` v24+ and `npm`)

```powershell
cd demo\phase9_task_manager\frontend
npm install
npm test
npm run build
```

### Integrated Live End-to-End Check

```powershell
.\.venv312\Scripts\python.exe -m demo.phase9_experiments
```

All validation runs create temporary SQLite databases under system temp directories and never write to the root `agentvcs.db` or Docker volumes.
