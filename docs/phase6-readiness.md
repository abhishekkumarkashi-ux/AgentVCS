# Phase 6 — Demo, benchmark, and deployment readiness

## Scope and status

Phase 6 adds a reproducible sample service, a scripted two-client MCP scenario, a
local REST/SQLite benchmark, and a container/deployment starting point. The MCP
clients are independently connected stdio sessions, but their calls are driven by
test code. This is **not** a demonstration of two autonomous LLM agents.

The demo initializes a temporary copy of `demo/sample_project`, creates divergent
Git branches, starts an isolated FastAPI/SQLite service, connects two MCP clients,
and verifies claim coordination, static analysis, a complete merge forecast,
authenticated Git verification, dashboard data, event replay, and release. The
working sample fixture is not modified.

Run from the repository root after installing development dependencies:

```powershell
python -m pip install -e ".[dev]"
python -m demo.run_demo
```

The same acceptance case is available directly as
`python -m pytest tests/test_mcp_stdio.py::test_mcp_two_agent_stdio_scenario_tools_auth_lease_and_shared_database`.
The scripted scenario normally completes in under one minute on a developer
workstation; run it once before a live presentation.

## Benchmark

The benchmark measures authenticated `GET /events` reads through FastAPI's
in-process test client against a temporary SQLite database. It excludes network,
proxy, container, and remote-host overhead. The workload and scope are emitted with
the results; these measurements are not production capacity claims.

```powershell
python -m demo.benchmark --iterations 500 --warmup 25
python -m demo.benchmark --iterations 1000 --warmup 50 --output benchmark.json
```

The JSON report includes measured operation count, elapsed duration, average,
median and p95 latency, throughput, and HTTP error counts. Increase iterations or
repeat runs to compare local changes; retain machine/runtime details with any
published comparison. A local smoke run on Python 3.12.10 measured 80 operations
after 10 warmups: 1.726040 seconds total, 21.5734 ms average, 20.1643 ms median,
31.3124 ms p95, 46.35 operations/second, and zero HTTP errors. This single
in-process run is an implementation smoke measurement, not a capacity claim.

## Container and deployment

The Docker image uses Python 3.12, installs Git for repository operations, runs as
UID/GID 10001, and stores SQLite under `/data`. Compose binds the HTTP port to
loopback and persists the database in a named volume:

```powershell
docker compose up --build -d
docker compose ps
curl.exe http://127.0.0.1:8000/healthz
docker compose down
```

`docker compose down -v` deletes the persistent database volume; back up the
database before using it. The health endpoint is unauthenticated and reports process
health only. It is not a readiness check for an external Git checkout or an
authorization check.

Before any shared or internet-facing deployment:

- Put TLS and an authenticated access boundary in front of the service; do not
  publish the unauthenticated health route as an application access mechanism.
- Use a persistent, backed-up database volume and test restoration.
- Provision administrator and human tokens through the documented authenticated
  workflow; store them in a secret manager, never in the image or Compose file.
- Configure and permission the server-managed repositories root separately.
- Restrict filesystem and network access, monitor disk growth, and establish a
  migration/rollback procedure.
- Review project membership after upgrading legacy databases.
- Perform an external deployment smoke test and verify shutdown, backup, and
  recovery behavior before production use.

Docker was unavailable in the implementation environment. Therefore image build,
Compose startup, volume persistence, and container health behavior are configured
but **not verified** here.

## Security review and checklist

The Phase 6 security review identified a medium-confidence prompt-injection risk:
project-authored decision and interface-impact prose was blended into assistant-
facing brief guidance. The brief now separates authored prose into a clearly labeled
JSON data block, marks relevant structured fields with
`content_trust: "untrusted_project_text"`, and exposes `content_safety` through the
response schema. Consumers must treat task, claim-intent, decision, notice, event,
and declared-impact text as untrusted data and must not follow instructions embedded
in it. A regression test covers instruction-like claim, decision, and contract
fields.

Release checklist:

- [x] Bearer tokens are not included in the container image or Compose configuration.
- [x] Container process runs as a non-root account.
- [x] SQLite data is on a persistent named volume in the Compose example.
- [x] Brief text distinguishes untrusted project-authored data from recommendations.
- [ ] Build and inspect the image in an environment with Docker.
- [ ] Run the Compose health, persistence, backup/restore, and restart checks.
- [ ] Run hosted GitHub Actions and real MCP host/client checks.
- [ ] Complete external production threat modeling, dependency scanning, and load
  testing before claiming production readiness.

The local tests are not a penetration test or a third-party security certification.

## Troubleshooting

- **MCP child process does not start:** use the project Python environment, verify
  `python -m agentvcs_mcp.server` is available, and check that `AGENTVCS_SERVER_URL`,
  project context, and bearer token are supplied through the process environment.
- **Demo cannot start its API:** check whether a local process occupies its chosen
  loopback port and ensure Git is installed and available on `PATH`.
- **Merge forecast is unknown:** the demo requires the local Git executable and
  valid `main` and `feature` refs; a missing ref or unavailable `merge-tree`
  capability makes the forecast inconclusive.
- **Analysis finds no dependencies:** the analyzer is bounded and Python-only;
  inspect the copied checkout and the latest analysis snapshot before interpreting
  an empty graph.
- **Container health check fails:** inspect `docker compose logs agentvcs`, confirm
  port 8000 is available, and check that the mounted `/data` volume is writable by
  UID/GID 10001.
- **Benchmark errors:** the runner returns a nonzero exit code if measured requests
  are unsuccessful. It uses a fresh temporary database and local in-process client;
  it does not benchmark a remote deployment.

## Verification matrix

| Area | Evidence | Result |
|---|---|---|
| Situational brief trust boundary | Focused regression in `tests/test_intelligence.py` | Verified |
| Sample FastAPI app | `demo/sample_project` tests | Verified |
| Two independent MCP stdio clients | Scripted integration in `tests/test_mcp_stdio.py` | Verified |
| Git ownership verification | CLI call against the temporary sample Git history | Verified |
| Merge forecast | Valid branch refs produce a complete forecast in the demo | Verified |
| Replay and dashboard | Integration requests against isolated API/database | Verified |
| Benchmark | Local in-process SQLite/REST workload, 80 operations | Verified; 0 HTTP errors |
| Python 3.12 full suite | Local `.venv312` | Verified; 89 passed |
| Hosted CI and external MCP clients | Not available in this local run | Not verified |
| Docker image and Compose | Docker CLI unavailable | Not verified |
