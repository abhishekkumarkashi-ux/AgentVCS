# Dashboard Intelligence Visualization

The web dashboard (`web/templates/dashboard.html` and `web/static/dashboard.js`) renders cross-language dependency intelligence, API consumer mappings, contract compatibility impact, and explainable coordination risks while preserving strict `'self'` Content Security Policy headers.

## Added Controls & Views

1. **Cross-Language Dependency Graph Filters**:
   - **Language Filter** (`#graph-language-filter`): filter nodes by `python`, `javascript`, `jsx`, `typescript`, `tsx`, or `openapi`.
   - **Edge Type Filter** (`#graph-dependency-filter`): filter dependency edges (`import`, `from_import`, `type_import`, `re_export`, `component_usage`, `consumes_endpoint`, `implements_endpoint`, `uses_schema`).
   - **Summary Banner** (`#graph-summary`): displays node counts by language, edge count, and explicit unresolved reference count.
   - Graph SVG renders both file nodes (`[py]`, `[js]`, `[ts]`, `[tsx]`) and OpenAPI endpoint contract nodes (`[API] GET /api/tasks`).

2. **API Endpoint Consumers Panel (`#api-consumers`)**:
   - Populated from `GET /analysis/api-consumers`.
   - Shows each mapped endpoint, backend provider files, cross-language frontend consumers (language + confidence score), affected test count, and active claim holders.

3. **Contract Compatibility & Affected Claims (`#contract-compatibility`)**:
   - Populated from `GET /analysis/contract-compatibility`.
   - Separates breaking vs additive changes, highlights affected frontend consumers/tests, and surfaces active claim holders needing notification.

4. **Coordination Risk Filters (`#risk-agent-filter`, `#risk-severity-filter`)**:
   - Filters `GET /intelligence/coordination-risks` by agent and severity (`critical`, `high`, `medium`, `low`).
   - Labels each card with its `risk_breakdown` category (`hard conflict`, `contract`, or `advisory`) plus explicit reason (`Why: ...`) and recommended mitigation.

## Validation

- JavaScript syntax verified via `node --check web/static/dashboard.js`.
- Verified end-to-end via `tests/test_api.py::test_dashboard_serves_phase10_cross_language_controls_with_csp`.
