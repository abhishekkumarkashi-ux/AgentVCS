# OpenAPI & FastAPI Contract Mapping

`server/analysis/openapi.py` correlates backend API endpoint definitions with frontend HTTP callers so schema changes propagate cleanly across languages.

## Endpoint Extraction

AgentVCS collects endpoints from two complementary static sources:

1. **OpenAPI 3.x Documents** (`openapi.json`, `openapi.yaml`, `openapi.yml`, `*openapi*`):
   - Methods (`GET`, `POST`, `PUT`, `PATCH`, `DELETE`, `OPTIONS`, `HEAD`) and route paths normalized into canonical patterns (`/api/tasks/{task_id}` and `/api/tasks/{param}` -> `/api/tasks/{param}`).
   - JSON/YAML schema `$ref` resolution (`components.schemas`), nested properties, types, required fields, `api_version`, and `security` auth metadata.
2. **Python FastAPI AST Routes** (`server/analysis/python_ast.py`):
   - `@router.<method>` / `@app.<method>` decorators (combining `APIRouter(prefix=...)` when declared in the same module).
   - `response_model=...` and parameter Pydantic `BaseModel` annotations linked directly to backend schema files (`uses_schema`).

## Breaking vs Compatible Change Detection

`compare_endpoint_contracts` compares the previous snapshot's collected endpoints against the current snapshot and classifies:

- `removed_endpoint` (`breaking: true`)
- `method_changed` (`breaking: true`)
- `auth_requirement_added` (`breaking: true`)
- `response_field_removed` (`breaking: true`)
- `response_field_type_changed` (`breaking: true`)
- `request_field_required_added` (`breaking: true`)
- `request_field_type_changed` (`breaking: true`)
- `added_endpoint`, `request_field_removed`, `response_field_added`, `request_field_optional_added` (`breaking: false`)

## REST & MCP Endpoints

- `GET /analysis/api-consumers?project_id=...` (optional filters: `method`, `path`, `language`)
- `GET /analysis/contract-compatibility?project_id=...`
- MCP read-only tools: `get_api_consumers`, `get_contract_compatibility`
