# Phase 4: Contract analysis, dependencies, and dashboard

Phase 4 extends the existing SQLite ledger and FastAPI service. It does not create a
second claim, event, or inbox system, and it does not store repository source text.

## Checkout setup and startup

The server operator configures a trusted checkout root. Each project checkout must
be a direct child named for its AgentVCS project ID:

```text
C:\agentvcs\repositories\
  p_0123456789abcdef\
    .git\
    src\
```

Set the root before starting the API:

```powershell
$env:AGENTVCS_REPOSITORIES_ROOT = "C:\agentvcs\repositories"
$env:AGENTVCS_DATABASE_URL = "sqlite:///C:/agentvcs/data/agentvcs.db"
python -m uvicorn server.main:app --host 127.0.0.1 --port 8000
```

The operator, not an API caller, maps each project ID to a checkout. The analysis
request contains no filesystem path. The server rejects a symlink at the project
checkout itself, skips nested symlinks, and scans only within the configured root.
Project membership is checked before source files are read. Checkouts must be
provisioned and updated out of band; GitHub webhooks do not clone or fetch them.

Open `http://127.0.0.1:8000/dashboard`, enter the project ID and a bearer token. The
dashboard sends credentials in authenticated API headers and keeps the token only
in page memory. The static dashboard page itself contains no project data.

## AST analysis

`server/analysis/python_ast.py` uses only `ast`, `tokenize`, and filesystem reads. It
never imports or executes the analyzed project. It extracts:

- Python module and file names.
- Public and private classes, functions, methods, module variables, and imported
  module symbols.
- Function parameters, positional/keyword kinds, required status, annotations,
  return annotations, decorators, and class bases.
- `import` and `from ... import ...` references, source lines, and statically
  identifiable function calls.
- Syntax and source-read errors as per-file analysis records.

Syntax errors do not abort analysis of other files. The analyzer skips common
generated, cache, VCS, virtual-environment, and build directories. Callers may add
repository-relative exclusion patterns; absolute paths and `..` segments are
rejected. Syntax/read errors are returned as run warnings and do not erase the last
known contract for a file. Files explicitly excluded in a run are omitted from its
graph without being treated as deleted contracts.

Per-run limits are 5,000 Python files, 1 MB per file, and 50 MB of source text. A
file exceeding the individual limit is reported without being parsed; exceeding
the total file-count limit fails the run. Only SHA-256 hashes and extracted analysis
metadata are persisted, not source text.

## Dependency graph and incremental analysis

The graph has file and symbol nodes and typed edges for definitions, imports,
imported symbols, calls, and statically identifiable inheritance. Each import edge
includes a line number, a `resolved`, `partially_resolved`, or `unresolved` status,
and confidence. An import absent from the analyzed tree may be an installed or
standard-library dependency; the analyzer cannot distinguish those from a missing
package. Static edges are possible dependencies, not proof of runtime execution.
Graph responses are capped at 20,000 nodes and 50,000 edges and include a `truncated`
flag when either cap is reached.

The server hashes files before parsing. Unchanged files reuse cached AST metadata;
the graph is rebuilt from the current set of cached and changed file analyses.
Removed files are deleted from the current cache. Database snapshots retain the
latest 50 project runs and their contract summaries for comparison/history.

## Contract snapshots and notices

Only public symbols are compared with the previous snapshot. Analysis detects
added/removed or renamed public symbols, required/optional parameter changes,
parameter annotations, return annotations, variable type annotations, and class
inheritance changes. Body-only edits do not count as interface changes. A first
analysis establishes a baseline and does not report every existing symbol as new.
Rename detection is a static signature match and is necessarily heuristic.

Breaking changes are marked with high severity; additive changes are informational.
For each change, the dependency graph supplies possible direct/transitive dependent
files and active claim owners. Notices are written to the existing notices table and
event log, and can be retrieved through the existing authenticated `/inbox` endpoint
and MCP `inbox` tool. A per-snapshot/agent key prevents duplicate analysis notices.
Impact is advisory; it does not block commits or edit another agent's files.

The existing `/contracts` declaration route also consults the latest graph when its
target matches an analyzed file, module, or symbol. If no target can be resolved, it
retains the earlier advisory notification behavior rather than asserting an empty
blast radius.

## API

All analysis and dashboard data routes require `Authorization: Bearer <token>` and
project membership. Project IDs, repository paths, request sizes, traversal depth,
and relative file paths are validated.

| Method | Route | Purpose |
|---|---|---|
| `POST` | `/analysis` | Analyze the configured checkout; optional `exclusions` list |
| `GET` | `/analysis/graph?project_id=...` | Latest file/symbol nodes and dependency edges |
| `GET` | `/analysis/dependencies?project_id=...&path=...` | Direct imports and files importing the requested path |
| `GET` | `/analysis/contracts?project_id=...` | Latest changes and up to 20 snapshot summaries |
| `GET` | `/analysis/contracts/inspect?project_id=...&target=...` | Current public contract symbols matching a file or symbol |
| `POST` | `/analysis/blast-radius` | Changed paths plus optional depth (1–20); returns direct/indirect files and claims |
| `GET` | `/dashboard/overview?project_id=...` | Project, agents, claims, notices, recent events, analysis status |
| `GET` | `/dashboard/activity?project_id=...&limit=...` | Ordered recent project events |
| `GET` | `/stream?project_id=...` | Authenticated event-log SSE stream |

Analysis runs in a worker thread, not on FastAPI's event loop. GET endpoints use
stored snapshots and do not rescan the checkout. The dashboard renders the graph
with local SVG and has no JavaScript build step or external graph service.

## SSE and replay

`/stream` polls the existing project event log with a bounded page size. It does not
keep per-client in-memory queues or create a separate source of truth. Event IDs are
the durable event sequence numbers; clients reconnect with `Last-Event-ID` and
receive newer events in order. The endpoint periodically checks disconnection and
revalidates project membership while streaming. The dashboard uses `fetch` with the
bearer header (rather than placing a token in the URL) and reconnects with its last
seen event ID. Normal REST refresh remains available if the stream is unavailable.

## MCP

The existing identity-bound MCP process adds:

- `analyze_repository(exclusions?)`
- `get_dependencies(path)`
- `get_blast_radius(changed_paths, depth?)`
- `get_contract_changes()`

The tools delegate to the same REST service; none accepts a project or agent ID.
`get_brief` retains its existing string response and appends the latest analyzed
contract and dependency-impact summary when paths are supplied.

## Limitations

- Python only. Other languages are not parsed.
- Static imports, calls, and inheritance cannot represent dynamic imports,
  monkey-patching, runtime-generated code, dependency injection, or all dispatch
  paths.
- An unresolved edge may be third-party, standard library, absent from the checkout,
  or dynamically provided.
- A graph edge or affected file is not proof that code executes or will break.
- Analysis snapshots reflect the operator-managed checkout at the time of the
  request; there is no remote Git mirror or automatic checkout freshness guarantee.
- SQLite is the only implemented storage backend. Snapshot history is intentionally
  bounded to 50 runs per project.
- The dashboard is a read/analysis surface; it does not create claims or modify
  source code. Dashboard repository URLs are reduced to scheme/host/path, with
  credentials, query strings, and fragments removed; event/notice payload fields
  named as credentials are redacted.
