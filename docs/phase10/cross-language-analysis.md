# Cross-Language Dependency Analysis

AgentVCS maps dependencies across Python, JavaScript, JSX, TypeScript, TSX, and OpenAPI specifications within one unified project graph.

## Supported Languages & Extensions

| Language | Extensions | Parser |
|---|---|---|
| Python | `.py` | Built-in `ast` (`server/analysis/python_ast.py`) |
| JavaScript | `.js`, `.mjs`, `.cjs` | `tree-sitter-javascript` (`server/analysis/js_ts_ast.py`) |
| JSX | `.jsx` | `tree-sitter-javascript` |
| TypeScript | `.ts` | `tree-sitter-typescript` (`language_typescript`) |
| TSX | `.tsx` | `tree-sitter-typescript` (`language_tsx`) |
| OpenAPI | `openapi.json`, `openapi.yaml`, `openapi.yml`, `*openapi*.json/yaml/yml` | Safe `json.loads` / `yaml.safe_load` (`server/analysis/openapi.py`) |

## Graph Model

### Nodes

- `file:<repo-relative-path>` (`kind: "file"`): includes `language`, `is_test`, `module`, and extracted symbol counts.
- `endpoint:<METHOD> <PATH>` (`kind: "endpoint"`): normalized backend HTTP route contract (`method`, `path`, `consumers`, etc.).
- `symbol:<path>::<qualified_name>` (`kind: "symbol"`): Python public functions, classes, and methods.
- `module:<name>` (`kind: "external"`): third-party or standard-library external module references.

### Edges

Each edge carries `source`, `target`, `type`, `resolution` (`resolved`, `unresolved`, `external`), `confidence`, and `analysis_source`:

- `import` / `from_import` — Python module imports and JS/TS default/named/namespace imports.
- `type_import` — TypeScript `import type ...` relationships.
- `re_export` — ES `export { ... } from '...'` and `export * from '...'` re-exports.
- `require` — CommonJS `require('...')` calls.
- `component_usage` — JSX/TSX `<Component />` usages mapped to imported components.
- `consumes_endpoint` — Frontend `fetch`, `request`, or `axios` calls targeting normalized API endpoints.
- `implements_endpoint` — Endpoint contract to Python FastAPI route handler file / OpenAPI spec source.
- `uses_schema` — Endpoint contract to Pydantic schema file.

## Explicit Unresolved Tracking

Constructs that cannot be statically resolved without execution are emitted into `graph.unresolved` instead of guessed:

- Dynamic `import(variable)` calls.
- Dynamic `require(variable)` calls.
- Relative JS/TS module paths whose target file does not exist in the repository snapshot.
- Dynamic HTTP URLs (such as `fetch(variable)` without a static path prefix).
