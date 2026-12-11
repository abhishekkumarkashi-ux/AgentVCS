# Phase 10 Architecture

AgentVCS Phase 10 extends the Phases 1–9 coordination ledger with cross-language dependency intelligence, OpenAPI-linked backend/frontend contract mapping, pre-claim coordination context, dashboard visualization filters, and an optional PostgreSQL repository backend while keeping single-node WAL SQLite as the default.

## Core Design Principles

1. **Additive Evolution**: All Phase 1–9 core ledger tables, CLI workflows, REST routes, and MCP coordination tools remain backward compatible.
2. **Non-Executing Static Intelligence**: Python, JavaScript, TypeScript, JSX, TSX, and OpenAPI analyzers parse source text in read-only, bounded scans without executing repository code.
3. **Explicit Uncertainty**: Dynamic imports (`import(expr)`), dynamic `require(expr)`, unresolved relative specifiers, and dynamic API URLs are recorded in graph `unresolved` lists rather than omitted or guessed.
4. **Directional Dependency Graph Invariant**: Dependency edges point `dependent -> dependency` (`file:App.jsx -> file:client.js -> endpoint:GET /api/tasks -> file:backend/routes.py`) so downstream BFS traversal (`reverse[target]`) propagates impact uniformly across languages.
5. **Advisory vs Hard Conflict Separation**: Hard exclusive path ownership blocks conflicting writes (`409 Conflict` / `contested`), whereas dependency couplings and contract risks remain explainable advisories (`pre_claim_context`, `coordination_risks`, `forecast_merge`).
6. **Repository Abstraction Boundary**: `server/storage/factory.py` selects `SQLiteRepository` (`AGENTVCS_DATABASE_PATH` / `sqlite:///...`) or optional `PostgresRepository` (`AGENTVCS_DATABASE_URL=postgresql://...`).

## Component Layout

- `server/analysis/scanner.py` — Bounded multi-language file discovery (`python`, `javascript`, `jsx`, `typescript`, `tsx`, `openapi`) with symlink traversal guards, file caps (`MAX_FILES = 5000`), per-file caps (`1 MiB`), and run caps (`50 MiB`).
- `server/analysis/js_ts_ast.py` — Tree-sitter parser for `.js`, `.mjs`, `.cjs`, `.jsx`, `.ts`, `.tsx`.
- `server/analysis/python_ast.py` — Python AST analyzer extended with Pydantic model field and FastAPI route decorator extraction while keeping decorator string-literal redaction.
- `server/analysis/openapi.py` — OpenAPI 3.x JSON/YAML parser, FastAPI+OpenAPI endpoint collector, and field-level breaking-change comparator.
- `server/analysis/graph.py` — Unified cross-language graph builder and multi-hop BFS `blast_radius`.
- `server/analysis/service.py` — Snapshot persistence, incremental cache, filtered/paginated `get_graph`, `get_api_consumers`, and `get_contract_compatibility`.
- `server/intelligence/service.py` — `pre_claim_context`, cross-language `coordination_risks`, and cross-language `forecast_merge`.
- `server/storage/postgres_repo.py` — Connection-pooled PostgreSQL backend using `pg_advisory_xact_lock` for serialized multi-process immediate write transactions.
