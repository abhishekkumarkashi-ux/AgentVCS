# Phase 9 Contract Change & Dependency Analysis Experiment

Executed by `demo/phase9_experiments.py::run_contract_change_experiment()` and covered by `tests/test_phase9_validation.py::test_phase9_contract_change_and_ast_boundaries`.

## Procedure

1. Registered `demo/phase9_task_manager` checkout and executed `AnalysisService.analyze_project(...)`.
2. Evaluated `calculate_blast_radius(["backend/schemas.py"], depth=5)`.
3. Registered Backend, Frontend (holding `frontend/src/api/client.js`, `frontend/src/App.jsx`), and QA (holding `backend/tests/test_task_manager_api.py`).
4. Declared contract change `target="backend/schemas.py"` (`kind="schema"`), then `target="GET /api/tasks"` (`kind="route"`).

## Measured Findings

- **Python files analyzed:** `9`
- **Python blast radius for `backend/schemas.py`:** `backend/app.py`, `backend/auth.py`, `backend/repository.py`, `backend/routes.py`, `backend/tests/test_task_manager_api.py`.
- **Cross-language JavaScript/JSX detection:** `false` (`frontend/src/api/client.js` is excluded because AgentVCS static AST analysis supports Python files only).
- **Targeted notification (`target="backend/schemas.py"`):** Resolved inside Python AST graph (`analysis_complete: true`), notifying the QA agent holding `backend/tests/test_task_manager_api.py` (`1` unread notice) and **not** notifying the JS frontend holder (`0` notices).
- **Route-contract notification (`target="GET /api/tasks"`):** Does not match a single Python symbol/file (`analysis_complete: false`), triggering AgentVCS's conservative project-wide active-claim fallback and delivering a `contract_change` notice to **both** QA and Frontend agents (`1` frontend unread notice received).

## Operational Guidance

For backend-to-frontend REST schema changes, declare the contract change with the API route target (e.g. `GET /api/tasks`) or explicitly include route metadata so non-Python frontend claim holders receive inbox notices.
