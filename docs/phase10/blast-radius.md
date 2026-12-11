# Cross-Language Blast-Radius Analysis

`blast_radius` (`server/analysis/graph.py`) performs a bounded breadth-first search over the reversed dependency graph (`reverse[target]`), traversing Python, JavaScript, TypeScript, JSX, TSX, and OpenAPI endpoint nodes.

## Example Propagation Path

```text
backend/schemas.py
  <-- (uses_schema) -- endpoint:GET /api/tasks  &  (from_import) backend/routes.py
  <-- (consumes_endpoint) -- frontend/src/api/client.js
  <-- (from_import) -- frontend/src/App.jsx & frontend/src/components/TaskList.jsx
  <-- (from_import) -- frontend/tests/client.test.mjs
```

Note: Intermediate `endpoint:` contract nodes bind backend handlers to frontend callers without consuming extra file-hop `depth` budget, allowing backend-to-frontend impact to remain visible even at conservative traversal depths.

## Reported Fields (`POST /analysis/blast-radius` & `get_blast_radius`)

- `affected_files`: ordered downstream entries with `path`, `language`, `distance`, `kind` (`direct`/`indirect`), `cross_language` (`bool`), `is_test` (`bool`), `impact_score` (`round(confidence / distance, 3)`), `confidence`, `dependency_type`, `via` path chain, and human-readable `reason`.
- `direct_dependencies`: `distance == 1` items.
- `indirect_dependencies`: `distance > 1` items.
- `cross_language_dependencies`: impacted files crossing language boundaries or OpenAPI endpoints.
- `api_consumers`: touched API endpoints and their referencing frontend callers.
- `affected_tests`: downstream test files identified automatically (`tests/`, `*.test.*`, `*.spec.*`, `test_*.py`).
- `affected_agents` & `agent_claims`: active claim holders overlapping the changed or downstream paths.
