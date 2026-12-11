# Phase 10 Security & Reliability Review

Internal code review and security regression verification for cross-language static analysis, PostgreSQL storage, and new Phase 10 API/MCP surfaces. *(Note: This is an internal engineering review and automated regression suite, not an external penetration test.)*

## Trust Boundaries & Controls Verified

1. **Non-Executing Static Analysis**:
   - Neither `server/analysis/js_ts_ast.py` (Tree-sitter), `server/analysis/python_ast.py` (`ast.parse`), nor `server/analysis/openapi.py` (`json.loads` / `yaml.safe_load`) executes inspected project files or spawns Node/Python subprocesses on repository source.
   - Tested explicitly in `tests/test_phase10_intelligence.py::test_js_ts_parser_extracts_imports_reexports_jsx_and_unresolved_without_execution`.

2. **Bounded Input & Graph Resource Limits**:
   - Scanner enforces `followlinks=False`, rejects symlinks resolving outside root, skips large vendor directories (`node_modules`, `.venv`, `dist`, `build`), and enforces per-file (`1 MiB`), total-run (`50 MiB`), and file-count (`5000`) bounds (`server/analysis/scanner.py`).
   - Malformed TS/JS or OpenAPI files record `syntax_error` warnings without crashing analysis (`test_malformed_js_ts_and_openapi_and_oversized_scanner_fail_safely`).
   - REST `GET /analysis/graph` bounds `limit` (`<= 2000`) and supports `summary_only=true`; MCP `get_analysis_graph` clamps `limit` (`1..500`); `GET /analysis/api-consumers` and `GET /analysis/contract-compatibility` cap lists at 200 entries.

3. **Authentication, Agent Identity & Project Isolation**:
   - All new Phase 10 REST endpoints (`/analysis/api-consumers`, `/analysis/contract-compatibility`, `/intelligence/pre-claim-context`) enforce Bearer authentication and `_require_project_member`. Cross-project access returns `403 Forbidden` (`tests/test_api.py`).
   - MCP tool `get_pre_claim_context` binds `project_id` and `agent_id` strictly from server configuration and verified `/agents/session` state; `project_id` and `agent_id` are absent from the tool's JSON input schema (`tests/test_mcp_stdio.py`).
   - Multi-worker concurrent isolation checks across 32 alternating cross-project requests observed `0` isolation breaches (`demo/phase10_benchmark.py`).

4. **Secret & Connection-String Redaction**:
   - PostgreSQL DSN credentials are stripped by `server/config.py::sanitize_url` in `database_diagnostics()` (`avcs db info`) and `avcs init` / `avcs admin recover-token` output (`tests/test_database_scalability.py`).
   - `python_ast.py` retains `<string>` redaction on decorators/annotations (`tests/test_analysis.py`).
   - Dashboard retains strict `Content-Security-Policy: default-src 'self'; script-src 'self'; ...` and uses DOM `textContent` construction rather than unsafe HTML injection.

## Residual Limitations

- Tree-sitter static analysis does not resolve custom bundler path aliases (`tsconfig.json` `paths`), dynamic `import(var)`, or computed base URLs without static string prefixes.
- PostgreSQL `immediate=True` write serialization relies on a single advisory lock (`pg_advisory_xact_lock`), trading per-project parallel write throughput for strict global path-overlap atomicity.
