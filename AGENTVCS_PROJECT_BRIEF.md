# AgentVCS: Project Brief and Architecture

> Read this entire document before writing any code. It is the source of truth for scope, architecture, data model, APIs, build order and acceptance criteria. Where it states a default, use the default instead of asking. Where it says "open decision", pick the stated default and note it in `docs/decisions.md`.

---

## 0. How you (the coding agent) should work

1. **Build in the phase order in section 14.** Do not start a later phase until the earlier phase's acceptance criteria pass.
2. **Test the claim engine first and hardest.** It is the part that must be correct. Write tests before or alongside the code.
3. **Respect the non-goals (section 2).** Do not add features that are not listed, even if they seem useful.
4. **Keep three seams clean** so the project can grow past the hackathon: the storage layer (repository interfaces), the analyzers (pluggable classes), and the agent-facing protocol (REST/MCP/CLI all call the same service layer).
5. **Prefer boring, reliable solutions.** This is demoed live. A feature that works every time beats a clever one that works most of the time.
6. **Small commits, descriptive messages, one concern per commit.** Run the test suite before every commit.
7. **Do not invent facts about external tools.** For MCP client configuration of Claude Code, Codex, OpenCode and Antigravity, check each tool's current documentation before writing config templates, and record what you verified in `docs/tool_integration.md`. Only claim support for tools that have been tested end to end.
8. If something in this brief is ambiguous or contradictory, choose the simplest interpretation, record it in `docs/decisions.md`, and continue.

---

## 1. Project overview

**Name:** AgentVCS
**Tagline:** Air-traffic control for AI coding agents.

### 1.1 Problem

Our college technical chapter builds projects where several people work on the same repository, each using AI coding agents (Claude Code, Codex, OpenCode, Antigravity). The agents are independent and unaware of one another. This causes:

- Two agents editing the same files or modules at the same time.
- One agent changing a function signature, API route or schema that another agent's code depends on.
- Agents building on outdated assumptions about code that has since changed.
- Painful, late integration: conflicts are discovered at merge time, after hours of wasted work.
- No shared visibility into what each agent is doing or intends to do.

Git detects textual conflicts at merge time. It does not know agent intent, it does not warn early, and it cannot see semantic breakage (a renamed function with an unchanged caller merges cleanly and breaks the build).

### 1.2 Solution

AgentVCS is a **shared claims ledger plus enforcement and analysis layer that sits on top of Git**.

- Before editing, an agent **claims** the files it will touch, stating its intent. The server arbitrates claims atomically, so everyone knows what to touch and what not to touch.
- Agents declare **interface contracts** when they change something others may call. The server computes the blast radius and notifies affected agents.
- **Enforcement** happens at three layers: instructions (soft), MCP/CLI (cooperative), and Git hooks/CI (hard), so the system stays trustworthy even when an agent ignores its instructions.
- **Analysis** features add visible intelligence: a live merge-conflict forecast between active branches, a claim-honesty score per agent, and a replayable event timeline.
- A **live dashboard** shows the whole picture.

**Core principle:** the ledger holds *intent*, Git holds *code*. The server never stores source code, only claims, contracts and events about it.

### 1.3 Context

- Internal tool for the chapter first, hackathon proof of concept second, possible full-scale project afterwards.
- Because it is internal, we can **mandate cooperation** (rules files, MCP, hooks). We do not need to support fully hostile or unaware agents, but hard enforcement exists as a backstop.
- Team members work on separate machines against a **shared GitHub repository** with branches and pull requests.

### 1.4 Hackathon constraints

- Roughly 72 hours, small team.
- Must produce a reliable live demo with real agents from at least two different tools.
- A scripted-agent fallback and a recorded backup demo are required (real LLM agents are unpredictable on stage).

---

## 2. Scope

### 2.1 Core (must ship)

1. Ledger server: atomic claims, leases, overlap rules, protected paths, event log.
2. CLI (`avcs`) and MCP server exposing the ledger to agents.
3. Rules-file generator that installs the agent protocol into a target repo.
4. Enforcement: local Git hooks and a GitHub Action running `avcs verify`; GitHub webhook sync.
5. Interface contracts with notices (inbox) to affected agents.
6. Live dashboard.

### 2.2 Wow layer (build in this priority order, stop when time runs out)

1. **Merge forecast matrix:** live N-by-N conflict prediction across active branches using `git merge-tree`.
2. **Blast-radius graph:** when a contract is declared, show affected files and agents.
3. **Claim-honesty score:** compare claimed paths with files actually changed.
4. **Time-travel replay:** scrub through the event log on the dashboard.
5. **Situational briefs:** an MCP prompt/resource summarizing relevant state for an agent at task start (rule-based first).

### 2.3 Non-goals (do NOT build)

- Replacement or wrapper for Git; storing source code on the server.
- Symbol-level or function-level claims (path-level only; this is roadmap).
- Languages other than Python for blast-radius analysis (use grep fallback for others).
- Autonomous conflict resolution or any automatic merging into the main branch.
- Multi-tenancy, orgs, billing, SSO, per-project RBAC beyond a simple admin flag.
- Microservices, message queues, Kubernetes. One FastAPI process plus a background worker thread.
- LLM-dependent core logic. Core decisions are deterministic. LLMs may only add optional explanations.

---

## 3. Principles

1. **Server is the single authority for claims.** Check-and-claim is one atomic transaction.
2. **Leases, not locks.** Every claim expires unless renewed. Abandoned work never blocks anyone.
3. **Advisory by default, strict where configured.** Overlap gives a warning and the owner's identity. Protected paths and exclusive-exclusive overlaps are stricter (see 6).
4. **Pull-based notification.** Agents query the ledger at task start and before edits. Nothing is pushed into running agents.
5. **Three enforcement layers:** rules file (soft), MCP/CLI (cooperative), hooks + CI (hard).
6. **Fail soft locally, fail hard in CI.** If the server is unreachable, local hooks warn and continue; the CI check blocks.
7. **Event-sourced history.** Every state change writes a sequenced event. The dashboard, replay and reconnecting clients all use it.
8. **Deterministic first.** File and path rules are deterministic. LLM output is optional decoration.
9. **Framework-agnostic core.** Nothing in `server/` may reference a specific agent tool. Tool-specific material lives only in `templates/` and `docs/tool_integration.md`.
10. **Human oversight.** Merges to the main branch are always approved by a human.

---

## 4. System architecture

```
 Antigravity | OpenCode | Claude Code | Codex      (on each developer's machine)
        \          |           |          /
   rules file (AGENTS.md, CLAUDE.md, ...) tells the agent the protocol
        \          |           |          /
            avcs-mcp (stdio shim)  /  avcs CLI
                          |   HTTPS + bearer token
                +---------v-----------+
                |    Ledger Server    |   FastAPI, single process
                |  claim engine       |   SQLite (WAL), repository layer
                |  lease manager      |   background worker thread
                |  contracts/notices  |   SSE event stream
                |  event log (seq)    |
                +----+-----------+----+
                     |           |
          +----------v--+     +--v-----------------+
          |  Analysis   |     |  Enforcement       |
          |  - forecast |     |  - git hooks       |
          |  - blast    |     |  - GitHub Action   |
          |  - honesty  |     |  - webhook sync    |
          +------+------+     +--------------------+
                 |
          Dashboard (claims board, heatmap, forecast matrix,
                     blast graph, agent cards, replay)
```

### 4.1 Components

| Component | Responsibility |
|---|---|
| **Ledger server** (`server/`) | REST API, atomic claims, overlap rules, leases, notices, contracts, event log, SSE stream, webhook receiver |
| **Service layer** (`server/services/`) | All business logic. REST, MCP and CLI are thin wrappers over it. No logic in route handlers |
| **Storage layer** (`server/storage/`) | Repository interfaces plus a SQLite implementation. Written so a Postgres implementation can replace it later |
| **Analysis worker** (`server/analysis/`) | Merge forecast, blast radius, honesty score. Runs in a background thread off the event stream. A failure here must never affect claims |
| **Repo mirror** (`server/gitmirror.py`) | Maintains a bare mirror of the project repo (fetched on webhook push or on a timer) used for forecasts and contract analysis. Read-only; never executes repo code |
| **avcs CLI** (`cli/`) | Universal fallback: every agent can run shell commands. Also hosts `verify` and hook installation |
| **avcs-mcp** (`mcp/`) | MCP server (stdio) exposing ledger tools. Thin shim that calls the REST API |
| **Rules generator** (`cli/init.py`, `templates/`) | `avcs init` writes the protocol into rules files and installs hooks |
| **GitHub Action** (`action/`) | Runs `avcs verify` on pull requests |
| **Dashboard** (`web/`) | Live UI served by the same FastAPI app |

### 4.2 Data flow (typical session)

1. Agent starts a task, calls `get_ledger` (or receives a situational brief).
2. Agent calls `claim(paths, intent, task)`. Server runs the claim engine transactionally and returns `granted`, `granted_with_warnings`, `contested`, or `needs_approval`.
3. If granted, the agent edits. Any ledger call by the agent renews its lease (heartbeat). The agent pushes its branch regularly so analysis can see it.
4. If the agent changes a public interface, it calls `declare_interface_change`. The server computes the blast radius and creates notices for affected agents.
5. Affected agents see notices via `inbox()` and adapt.
6. On commit/push, the hook runs `avcs verify` locally. On PR, the GitHub Action runs it again.
7. On merge, the webhook marks the claim `done` and releases it.

---

## 5. Technology stack

| Concern | Choice |
|---|---|
| Language | Python 3.12 |
| API | FastAPI, Pydantic v2 |
| Storage | SQLite in WAL mode, accessed through repository interfaces |
| MCP | Official MCP Python SDK (stdio transport) |
| CLI | Typer |
| Path matching | `pathspec` (gitignore-style globs, used only to expand globs into concrete paths on the client side) |
| Git operations | `subprocess` calls to `git` (require a Git version that supports `git merge-tree --write-tree`; document the minimum version found) |
| Code analysis | Python `ast` for Python callers; `git grep -w` fallback for anything else |
| Real-time | Server-Sent Events from the event log (`/stream`) |
| Dashboard | Jinja2 templates + htmx + Alpine.js; graph via Cytoscape.js or D3 (CDN). Do not introduce a JS build step unless unavoidable |
| Tests | pytest, plus a concurrency test for the claim engine |
| Packaging | Single Docker image; `docker-compose.yml` with one service and a volume for the SQLite file and repo mirror |
| Deployment | One lab machine or cheap VPS; access over Tailscale or the college network |

---

## 6. Claim semantics (the heart of the system)

### 6.1 Concepts

- **Claim:** an agent's declaration "I am working on these paths for this intent, on this branch."
- **Path:** a repo-relative POSIX path. Either a **file** (`src/auth.py`) or a **directory prefix** ending in `/` (`src/auth/`).
- **Mode:**
  - `exclusive`: I am editing this.
  - `shared`: I depend on this. Notify me if it changes.
- **Status:** `active`, `stale`, `done`, `abandoned`.
- **Lease:** claims expire after `lease_seconds` (default 1800) unless renewed by a heartbeat.

### 6.2 Path normalization (client and server both enforce)

- Convert to POSIX separators, strip leading `./`, reject absolute paths and any `..` segment.
- The **CLI/MCP shim expands globs** against the working tree into concrete files or directory prefixes before sending. The server only ever compares exact files and directory prefixes. It never reasons about glob-versus-glob overlap.

### 6.3 Overlap definition

Path `a` overlaps path `b` if `a == b`, or `a` is a directory prefix of `b`, or `b` is a directory prefix of `a`.

### 6.4 Claim algorithm

Executed inside one `BEGIN IMMEDIATE` transaction:

```
claim(agent, project, paths[], mode, intent, task, branch, base_sha, lease_seconds?):
    normalize and validate paths
    expire sweep: mark claims past lease as `stale`
    for each requested path p:
        policy = path_policies match for p
        for each other agent's claim c with status in (active) overlapping p:
            held_mode = c's mode for the overlapping path
            if requested == exclusive and held == exclusive: conflict(p, c)      -> contested
            if requested == exclusive and held == shared:    warning + notice to c's agent
            if requested == shared    and held == exclusive: warning (granted)
            if requested == shared    and held == shared:    ok
        for each overlapping claim with status == stale:
            ok to take; mark that claim `abandoned`; notice to its owner
        if policy == protected and no approval flag: needs_approval
    if any conflict:              result = contested (no claim row written)
    elif needs_approval:          result = needs_approval (claim row written as pending, see below)
    else:                         write claim + claim_paths; result = granted or granted_with_warnings
    write events (claim.created / claim.contested / notice.created ...)
    commit
```

Rules:

- **Idempotent for the same agent:** re-claiming paths the agent already holds extends or merges its claim instead of conflicting with itself.
- **Contested means stop.** The agent must pick other work or ask its human. A human may `force` a claim from the dashboard, except on protected paths. Forced claims are logged and highlighted.
- **Protected paths** (from `.avcs/config.yml`, e.g. lockfiles, DB schema, CI config) require explicit human approval via the dashboard before a claim on them becomes active. Until approved the result is `needs_approval`.
- **Stale claims** remain visible but do not block. A new overlapping claim takes over and marks the old one `abandoned`, notifying its owner.
- **Release:** `release(claim_id, summary)` sets status `done`, stores the summary (the handoff note), and emits `claim.released`.
- **Heartbeat:** any authenticated agent call renews the lease on that agent's active claims. A dedicated `POST /claims/{id}/heartbeat` also exists.

### 6.5 Claim result shape

```json
{
  "status": "granted | granted_with_warnings | contested | needs_approval",
  "claim_id": "c_123 or null if contested",
  "conflicts": [
    {"path": "src/auth.py", "held_by": {"agent": "a_7", "human": "asha", "tool": "codex"},
     "intent": "Implement JWT auth", "lease_expires_at": "..."}
  ],
  "warnings": [ {"kind": "shared_dependents", "path": "src/user.py", "agents": ["a_9"]} ],
  "suggestion": "Work on a non-overlapping task or ask asha before editing."
}
```

---

## 7. Interface contracts and blast radius

### 7.1 Declaring a contract

`declare_interface_change(symbol_or_path, kind, before, after, claim_id)`

- `kind`: `signature`, `route`, `schema`, `config`, `other`.
- `before` and `after` are short human/agent-written descriptions (for example `get_current_user(token) -> User` becomes `get_current_user(request) -> User | None`).
- Contract status: `proposed` (declared), `committed` (branch pushed containing it), `merged` (webhook saw merge).

### 7.2 Blast-radius computation (analysis worker)

1. Locate the symbol name (last segment of a dotted symbol, or the declared path).
2. Find referencing files in the repo mirror at the contract's branch head (fall back to the default branch if the branch is not pushed yet):
   - Python: parse with `ast`; collect files that import or call the name.
   - Anything else: `git grep -w <name>`.
3. Map referencing files to **active claims** (any mode) to find affected agents. Files with no claim are listed as "affected, unclaimed".
4. Create a `contract.affected` event and a **notice** for each affected agent (`kind=contract_change`, payload includes before/after, referencing files, the author's intent).
5. Store the result on the contract row so the dashboard can draw the graph: contract node, file nodes, agent nodes.

Accuracy note: this is a heuristic (name matching). Present it as "likely impact", never as a guarantee.

---

## 8. Enforcement layers

### 8.1 Soft: rules files

`avcs init` writes the following protocol (keep it short; agents follow short rules better) into `AGENTS.md` and `CLAUDE.md`, and into whichever rules file Antigravity and OpenCode read (verify per tool and record in `docs/tool_integration.md`):

```
## AgentVCS protocol (mandatory)
1. At the start of every task, call `get_ledger` (or run `avcs status`).
2. Before editing any file, `claim` it with your intent. If the result is `contested`,
   do NOT edit those paths. Work on something else or ask your human.
3. If you change a function signature, API route or schema that others may use,
   call `declare_interface_change` BEFORE you commit it.
4. Call `inbox` every few steps and after pulling. Act on any notices.
5. Push your branch regularly. When finished, `release` with a short summary of what changed.
```

### 8.2 Cooperative: MCP and CLI

Both expose the same operations (section 9). MCP is the primary path; the CLI is the fallback for any agent that can run shell commands.

### 8.3 Hard: Git hooks and CI

`avcs verify --base <sha> --head <sha>`:

```
changed = git diff --name-only base..head
identify claimant: by current branch (hook) or PR head branch (CI), matched to claims by `branch`
for each changed file f:
    if f is covered by the claimant's own active claim:            OK
    elif f is covered by another agent's active exclusive claim:   VIOLATION (names the holder)
    elif f is unclaimed:                                           WARNING "undeclared edit"
                                                                   (VIOLATION if config require_claim: true)
    protected path without approval:                               VIOLATION
exit code 0 if no violations, 1 otherwise
```

- **Local hook** (pre-push, optionally pre-commit): if the server is unreachable, print a warning and exit 0.
- **GitHub Action:** same command; if the server is unreachable, **fail** (a hard gate).
- `avcs hooks install` sets up the hooks. The hook must be fast (under 2 seconds in the normal case).

### 8.4 GitHub webhook sync

`POST /webhooks/github` (verify the HMAC signature):

- `push`: refresh the repo mirror, trigger honesty scoring and merge forecast for that branch, update contract status to `committed` if applicable.
- `pull_request` closed + merged: mark matching claims `done`, contracts `merged`, emit events.
- `delete` branch: mark matching active claims `abandoned`.

---

## 9. Agent-facing API

### 9.1 MCP tools (mirror the service layer)

```python
get_ledger(project: str | None) -> {claims, contracts, decisions, recent_events}
claim(paths: list[str], intent: str, task: str = "", mode: str = "exclusive") -> ClaimResult
check(paths: list[str]) -> {allowed: bool, held_by: [...]}          # cheap "may I touch this?"
declare_interface_change(symbol_or_path: str, kind: str, before: str, after: str) -> Contract
inbox(mark_read: bool = True) -> list[Notice]
release(claim_id: str, summary: str) -> {ok: bool}
log_decision(text: str) -> Decision                                 # shared decision log
get_brief(task: str, paths: list[str] = []) -> str                  # situational brief (wow #5)
```

The MCP shim reads `.avcs/config.yml` and the user's token to know the server URL, project and identity. Where possible, auto-fill `branch` and `base_sha` from the working tree.

### 9.2 REST endpoints

| Method | Path | Purpose |
|---|---|---|
| POST | `/agents/session` | Register/refresh an agent session (human from token; body: tool, label). Returns `agent_id` |
| GET | `/ledger` | Active claims, contracts, decisions, recent events (query: project) |
| POST | `/claims` | Create a claim (service `claim`) |
| POST | `/claims/check` | Check paths without claiming |
| POST | `/claims/{id}/heartbeat` | Renew lease |
| POST | `/claims/{id}/release` | Release with summary |
| POST | `/claims/{id}/force` | Human force override (admin) |
| POST | `/claims/{id}/approve` | Human approval for protected paths (admin) |
| POST | `/contracts` | Declare an interface change |
| GET | `/contracts/{id}` | Contract with blast-radius graph |
| GET | `/inbox` | Notices for the calling agent |
| POST | `/decisions` | Log a decision |
| GET | `/forecast` | Latest merge-forecast matrix |
| GET | `/agents` | Agents with honesty score, last seen |
| GET | `/events?since=<seq>` | Event replay by sequence cursor |
| GET | `/stream` | SSE stream of new events (supports `Last-Event-ID`) |
| POST | `/verify` | Server-side verify (used by CLI/Action): body has branch, changed files |
| POST | `/webhooks/github` | GitHub webhook receiver |
| GET | `/healthz` | Liveness |

All endpoints except `/healthz` and `/webhooks/github` require `Authorization: Bearer <token>`. Document everything with OpenAPI.

---

## 10. Data model

SQLite schema, written to be portable to Postgres (no SQLite-only features in the repository interface).

```sql
CREATE TABLE humans (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
  is_admin INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
);

CREATE TABLE projects (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, repo_url TEXT, default_branch TEXT DEFAULT 'main',
  config_json TEXT, created_at TEXT NOT NULL
);

CREATE TABLE agents (
  id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
  human_id TEXT NOT NULL REFERENCES humans(id),
  tool TEXT NOT NULL,             -- claude_code | codex | opencode | antigravity | custom
  label TEXT, last_seen TEXT,
  UNIQUE (project_id, human_id, tool, label)
);

CREATE TABLE claims (
  id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
  agent_id TEXT NOT NULL REFERENCES agents(id),
  branch TEXT, base_sha TEXT, task TEXT, intent TEXT NOT NULL,
  status TEXT NOT NULL,           -- active | stale | done | abandoned | pending_approval
  lease_expires_at TEXT NOT NULL, created_at TEXT NOT NULL,
  released_at TEXT, summary TEXT, forced_by TEXT
);
CREATE INDEX idx_claims_project_status ON claims(project_id, status);

CREATE TABLE claim_paths (
  claim_id TEXT NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
  path TEXT NOT NULL, mode TEXT NOT NULL,   -- exclusive | shared
  PRIMARY KEY (claim_id, path)
);

CREATE TABLE contracts (
  id TEXT PRIMARY KEY, project_id TEXT NOT NULL, claim_id TEXT REFERENCES claims(id),
  agent_id TEXT NOT NULL, target TEXT NOT NULL, kind TEXT NOT NULL,
  before_text TEXT, after_text TEXT, status TEXT NOT NULL,   -- proposed | committed | merged
  blast_json TEXT, created_at TEXT NOT NULL
);

CREATE TABLE notices (
  id TEXT PRIMARY KEY, project_id TEXT NOT NULL, to_agent TEXT NOT NULL REFERENCES agents(id),
  kind TEXT NOT NULL,             -- contract_change | claim_overlap | claim_taken_over | approval | info
  payload_json TEXT NOT NULL, created_at TEXT NOT NULL, read_at TEXT
);
CREATE INDEX idx_notices_to_unread ON notices(to_agent, read_at);

CREATE TABLE decisions (
  id TEXT PRIMARY KEY, project_id TEXT NOT NULL, agent_id TEXT, human_id TEXT,
  text TEXT NOT NULL, created_at TEXT NOT NULL
);

CREATE TABLE path_policies (
  project_id TEXT NOT NULL, pattern TEXT NOT NULL, policy TEXT NOT NULL,  -- protected
  PRIMARY KEY (project_id, pattern)
);

CREATE TABLE honesty (
  claim_id TEXT PRIMARY KEY REFERENCES claims(id), agent_id TEXT NOT NULL,
  claimed_json TEXT, touched_json TEXT, undeclared_json TEXT,
  precision REAL, computed_at TEXT NOT NULL
);

CREATE TABLE forecasts (
  project_id TEXT NOT NULL, branch_a TEXT NOT NULL, branch_b TEXT NOT NULL,
  result TEXT NOT NULL,           -- clean | same_file_clean | conflict | unknown
  files_json TEXT, computed_at TEXT NOT NULL,
  PRIMARY KEY (project_id, branch_a, branch_b)
);

CREATE TABLE events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL,
  type TEXT NOT NULL, agent_id TEXT, claim_id TEXT,
  payload_json TEXT NOT NULL, ts TEXT NOT NULL
);
CREATE INDEX idx_events_project_seq ON events(project_id, seq);
```

### 10.1 Event types

`agent.session`, `claim.created`, `claim.contested`, `claim.renewed`, `claim.stale`, `claim.released`, `claim.abandoned`, `claim.forced`, `claim.approval_requested`, `claim.approved`, `contract.declared`, `contract.affected`, `contract.committed`, `contract.merged`, `notice.created`, `notice.read`, `verify.passed`, `verify.failed`, `drift.detected`, `forecast.updated`, `decision.logged`, `webhook.push`, `webhook.merge`.

Each event: `seq`, `project_id`, `type`, `agent_id` (nullable), `claim_id` (nullable), `payload` (Pydantic-validated per type), `ts`.

---

## 11. Analysis features

### 11.1 Merge forecast matrix (wow #1)

- Inputs: the set of branches with active claims that have been pushed.
- For each unordered pair `(A, B)`, in the repo mirror run `git merge-tree --write-tree --name-only A B`:
  - exit 0 with no conflicts: `clean`
  - exit 1: `conflict`, store the conflicted file list from the output
  - if both branches changed the same file but the merge is clean: `same_file_clean` (compute via `git diff --name-only base..A` intersect `base..B`)
  - on any error (branch missing, git too old): `unknown`
- Recompute only pairs involving a branch that just received a push; throttle to at most once per few seconds per pair.
- Output: a matrix for the dashboard, colored green / yellow / red / grey.
- Limitation to state in the UI: only pushed branches are forecast.

### 11.2 Claim-honesty score (wow #3)

- On push (and when a claim is released), compute the files changed on the branch relative to `base_sha`.
- `claimed` = expanded claim paths; `touched` = changed files; `undeclared` = touched files not covered by the claim.
- `precision = |touched covered by claim| / |touched|` (1.0 when `touched` is empty).
- Agent score = mean precision over its recent claims. Emit `drift.detected` when `undeclared` is non-empty.
- Display as a percentage and a list of undeclared edits. Never present it as a verdict on the agent, only as ledger accuracy.

### 11.3 Replay (wow #4)

The dashboard replays `/events?since=0` and re-renders state at the scrubbed position using the same reducer as the live view. Build the reducer once and share it between live and replay modes.

### 11.4 Situational brief (wow #5)

`get_brief(task, paths)` returns a rule-based text: active claims that overlap or neighbor the given paths, recent contracts and notices relevant to them, and the latest decisions. An optional LLM summarization step may be added behind a config flag; it must never be required.

---

## 12. Dashboard

Served by FastAPI; live updates through SSE.

| View | Content |
|---|---|
| **Repo heatmap** | File tree colored by owning agent; collisions pulse; protected paths marked |
| **Claim board** | Active claims with owner, tool, intent, lease countdown, mode |
| **Conflict feed** | Contested attempts, forced claims, verify failures, drift detections |
| **Forecast matrix** | Branch-pair conflict prediction grid |
| **Blast-radius graph** | Contract node linked to affected files and agents (appears when a contract is declared) |
| **Agent cards** | Tool, human, honesty score, last heartbeat, active claim count |
| **Decision log and inbox view** | Shared decisions; notices per agent |
| **Replay bar** | Scrub through event history |
| **Admin actions** | Release a stale claim, force a claim, approve a protected-path claim |

Design for projection on a stage: large type, high contrast, a clear "what just happened" ticker.

---

## 13. Repository layout

```
agentvcs/
  README.md
  docker-compose.yml
  .env.example
  pyproject.toml
  docs/
    architecture.md          # derived from this brief
    decisions.md             # every default or interpretation you chose
    tool_integration.md      # verified MCP/rules config per agent tool
    demo_runbook.md
  server/
    main.py
    config.py
    api/                     # thin route modules: claims, contracts, inbox, events, webhooks, admin
    services/                # claim_service, lease_service, contract_service, notice_service,
                             # event_service, verify_service
    storage/                 # interfaces.py, sqlite_repo.py, migrations/
    analysis/                # forecast.py, blast_radius.py, honesty.py, worker.py
    gitmirror.py
    sse.py
    models/                  # Pydantic schemas (requests, responses, event payloads)
  cli/
    main.py                  # Typer app: init, login, status, claim, check, release, inbox, verify, hooks
    client.py                # REST client shared with the MCP shim
    init.py
  mcp/
    avcs_mcp.py
  action/
    action.yml               # GitHub Action wrapper around `avcs verify`
  templates/
    AGENTS.md.tmpl  CLAUDE.md.tmpl  config.yml.tmpl  hooks/
  web/
    templates/  static/
  demo/
    sample_app/              # small Python FastAPI app with tests, used as the shared project
    scripted_agents.py       # deterministic agents for the fallback demo
    scenario.md
  bench/
    run_benchmark.py         # runs the scenario with and without AgentVCS, writes results
    results/
  tests/
    test_claim_engine.py     # unit + property-style tests
    test_claim_concurrency.py
    test_verify.py
    test_forecast.py
    test_blast_radius.py
    test_api.py
    fixtures/                # helpers that build throwaway git repos
```

### 13.1 Target-repo configuration (`.avcs/config.yml`, written by `avcs init`)

```yaml
server_url: https://avcs.example.internal
project: chapter-project
lease_seconds: 1800
require_claim: false          # true makes unclaimed edits a verify violation
protected:
  - package-lock.json
  - poetry.lock
  - db/schema.sql
  - .github/workflows/
```

---

## 14. Build order with acceptance criteria

### Phase 1: Claim engine, CLI, event log (hours 0 to 14)

Build: schema and storage layer, claim/lease/release services, events with sequence numbers, REST for claims, CLI (`init`, `login`, `claim`, `check`, `release`, `status`).
**Acceptance:**
- All overlap rules in section 6 are covered by passing unit tests (exclusive vs exclusive, exclusive vs shared, shared vs shared, dir-prefix overlap, idempotent re-claim, stale takeover, protected approval).
- A concurrency test with many parallel claim attempts on the same path results in exactly one `granted`.
- Leases expire and sweeps work. Events replay in order by `seq`.

### Phase 2: MCP and real agents (hours 14 to 28)

Build: MCP shim, rules generator, `avcs init` end to end, session registration.
**Acceptance:**
- Two real agents from **two different tools** complete a claim, an edit and a release through MCP.
- The second agent is correctly told who holds an overlapping path and why.
- `docs/tool_integration.md` records exactly how each tool was configured.

### Phase 3: Enforcement (hours 28 to 40)

Build: `avcs verify`, git hook install, GitHub Action, webhook receiver (signature verified), merge/delete reconciliation.
**Acceptance:**
- A commit touching another agent's exclusively claimed file is blocked locally and in CI with a message naming the holder.
- Merging a PR releases the claim. Deleting a branch abandons it.
- Server-down behavior matches 8.3.

### Phase 4: Contracts, inbox, dashboard core (hours 40 to 54)

Build: contracts, blast-radius analysis, notices/inbox, dashboard (claim board, conflict feed, agent cards, heatmap), SSE.
**Acceptance:**
- Declaring a signature change in the demo app notifies the dependent agent and draws the blast-radius graph.
- Dashboard updates live without manual refresh and survives reconnect using `Last-Event-ID`.

### Phase 5: Wow layer and remaining tools (hours 54 to 64)

Build in priority order: merge forecast matrix, honesty score, then replay, then briefs. Integrate the remaining agent tools.
**Acceptance:** forecast matrix reflects a deliberately created conflict between two pushed branches; honesty score changes when an agent edits an unclaimed file.

### Phase 6: Benchmark, rehearsal, polish (hours 64 to 72)

Build: `bench/run_benchmark.py`, scripted-agent fallback, demo runbook, backup recording checklist.
**Acceptance:** the demo scenario runs end to end three times in a row. Benchmark results are reported exactly as measured, including limits (small sample, tasks chosen by us).

**If time collapses, cut in this order:** briefs, replay, honesty score, forecast matrix, remaining tools. Never cut Phases 1 to 3.

---

## 15. Demo scenario (about 4 minutes)

Shared project: `demo/sample_app` (a small Python task-manager API with `auth.py`, `user.py`, `tasks.py`, `models.py`, `tests/`).

1. **Problem (30s):** pre-recorded clip of an uncoordinated merge failing.
2. **Setup (20s):** agents from different tools connect; dashboard shows them online.
3. **Prevention (45s):** two agents head for the same module. The second is told who holds it and why, and picks other work.
4. **Blast radius (60s):** one agent changes `get_current_user()`'s signature and declares the contract. The graph lights up and the dependent agent's inbox notice arrives; the agent adapts.
5. **Enforcement (30s):** a third agent ignores the rules and is blocked at commit by `verify`.
6. **Forecast and integration (45s):** the forecast matrix shows green; a human approves the merge; tests pass.
7. **Results (30s):** benchmark numbers, then the roadmap slide.

Requirements: use real agents for the main run; keep `demo/scripted_agents.py` as a fallback that can be switched to live; record a backup video.

### 15.1 Benchmark design

Same tasks and same repo, four agents, run with and without AgentVCS. Record: merge conflicts at integration, files overwritten or lost, time to a green build, collisions prevented, notices delivered. Run several times, report the real numbers, and state limitations. Do not tune the scenario to flatter the tool.

---

## 16. Quality, security and operations

- **Auth:** one token per human issued by an admin; store only hashes; send over HTTPS or Tailscale. Admin flag gates force/approve/release-others.
- **Webhook:** verify GitHub HMAC; reject unsigned requests.
- **Server safety:** the server only runs `git` read operations on the mirror and never executes repository code. Tests of the target project run in CI, not on the server.
- **Input validation:** Pydantic for every request and event payload; reject malformed paths.
- **Idempotency:** claim, release and heartbeat calls must be safe to retry.
- **Observability:** structured logs, `/healthz`, and every action in the event log.
- **Backups:** the SQLite file lives on a volume; document a simple backup command.
- **Time:** store UTC ISO-8601 timestamps. Lease logic uses server time only.

---

## 17. Roadmap (slide material only, do not build now)

Symbol-level claims, more language analyzers (tree-sitter), a GitHub App with PR comments, a local per-developer daemon for live drift detection, Postgres backend, cross-repo projects, agent capability matching and task suggestions, optional LLM-assisted semantic conflict explanations, and audit/governance reports.

---

## 18. Definition of done (hackathon)

- [ ] Atomic claims and leases pass the full test suite, including the concurrency test.
- [ ] Two or more real agent tools claim, edit and release through MCP or CLI.
- [ ] A violation is blocked by the local hook and by the GitHub Action.
- [ ] A declared interface change notifies an affected agent and shows a blast-radius graph.
- [ ] The dashboard updates live and supports reconnect.
- [ ] At least two wow-layer features work (forecast matrix, honesty score preferred).
- [ ] The scenario runs reliably three times in a row; scripted fallback and backup video exist.
- [ ] Benchmark results are recorded honestly.
- [ ] `docs/decisions.md` and `docs/tool_integration.md` are complete.

---

## 19. Open decisions and their defaults

| Decision | Default |
|---|---|
| Dashboard stack | Jinja + htmx + Alpine, Cytoscape.js for graphs |
| Contested behavior | Stop and ask human; human may force except on protected paths |
| Claim granularity | File and directory prefix only |
| Default lease | 30 minutes, renewed by any agent call |
| `require_claim` | `false` (undeclared edits warn); `true` is a config switch |
| Notification model | Pull (inbox/brief), never push |
| Storage | SQLite behind repository interfaces |
| LLM usage | None in core; optional behind a flag |
