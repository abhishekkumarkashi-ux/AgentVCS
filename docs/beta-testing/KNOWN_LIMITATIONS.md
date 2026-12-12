# AgentVCS External Beta — Known Limitations

This document lists verified constraints, distribution gaps, client coverage boundaries, and behavioral nuances observed on AgentVCS `v0.1.0` (`219968f`) and the current `main` branch (`3018c58`).

---

## 1. Distribution & Installation Limitations

1. **No PyPI Package or Uploaded GitHub Release Binaries Yet (`v0.1.0`):**
   - `agentvcs` is not published on PyPI (`https://pypi.org/pypi/agentvcs/json` returns HTTP `404`).
   - GitHub Release `v0.1.0` currently contains automatic source archives only and has **zero attached `.whl` or `.tar.gz` assets**.
   - **Impact:** Installation instructions referencing `pip install dist\agentvcs-0.1.0-py3-none-any.whl` only work after cloning the source and running `python -m build`. Moreover, `demo/beta_scenario.py`, `docs/beta-testing/`, and deterministic task-ordering fixes live on `main` (`3018c58`) rather than tagged `@v0.1.0`; external beta testers without a local checkout should install via `pip install "git+https://github.com/abhishekkumarkashi-ux/AgentVCS.git@main"` until a new release tag is published.
2. **Templates, Compose Files, and Task Manager Frontend Are Not Packaged in the Wheel:**
   - `pyproject.toml` packages `server*`, `cli*`, `agentvcs_mcp*`, `web*`, `action*`, and `demo*`, plus SQL/HTML/CSS/JS assets under `server/storage/` and `web/`.
   - `templates/mcp/`, `templates/config.yml.tmpl`, `.env.example`, `compose.yaml`, `compose.prod.yaml`, and `demo/phase9_task_manager/frontend/` are not shipped inside the wheel. Users installing solely via `pip install git+...` should use inline MCP configs from [GETTING_STARTED.md](GETTING_STARTED.md) or clone the `v0.1.0` tag for Docker Compose / templates.
3. **Strict Python `3.12` Version Pin:**
   - `pyproject.toml` specifies `requires-python = ">=3.12,<3.13"`. Installation fails on Python `3.11` or `3.13+`.

---

## 2. Client Verification Status & MCP Quirks

| Client | Status at Beta Start | Known Limitations |
|---|---|---|
| **OpenAI Codex CLI (`codex-cli 0.177.1`)** | **Verified** (two-session and three-session stdio MCP runs) | VS Code extension-bundled `codex.exe` is not on `PATH` by default; non-interactive `codex exec` requires `default_tools_approval_mode = "approve"` under `[mcp_servers.agentvcs]`. |
| **Claude Code CLI** | **UNVERIFIED (Live LLM)** | `.mcp.json` / `claude mcp add` templates match documented CLI syntax, but live authenticated Claude LLM tool sessions have not been run in this environment. |
| **VS Code / GitHub Copilot** | **UNVERIFIED (Interactive GUI)** | Workspace `.vscode/mcp.json` and Copilot `.mcp.json` JSON syntax is validated, but interactive VS Code Copilot GUI chat tool execution requires manual desktop testing. |
| **Official Python MCP SDK (`stdio_client`)** | **Verified** | Scripted deterministic SDK client across all 38 MCP tools; does not test autonomous LLM prompt reasoning. |

---

## 3. CLI & UX Friction Points

1. **No `avcs` CLI Subcommands for Phase 11 Orchestration:**
   - `cli/main.py` provides full CLI commands for initialization, auth/tokens, projects/memberships, agents, claims, Git verification/hooks, SQLite backup/restore, and diagnostics (`avcs doctor`), **but no CLI commands for plans, tasks, approvals, capability profiles, or recovery execution**.
   - Terminal-based administrators must submit/activate plans, approve reviews, or execute bound task recovery via `/dashboard` (Orchestration Center), REST (`POST /orchestration/...`), or an admin-authenticated MCP session.
2. **No `avcs serve` Command:**
   - Starting the API requires invoking `python -m uvicorn server.main:app --host 127.0.0.1 --port 8000` directly.
3. **Silent Per-Directory SQLite Database Split:**
   - Without `AGENTVCS_DATABASE_PATH` or `AGENTVCS_DATABASE_URL`, SQLite defaults to `./agentvcs.db` in each terminal's current working directory. Running `avcs init` in one folder and `uvicorn` in another creates two separate empty/mismatched databases unless checked with `avcs db info`.

---

## 4. API & Coordination Behavior Nuances

1. **`POST /claims` HTTP `409` on Contested Claims (REST vs MCP):**
   - When an exclusive claim overlaps an active exclusive claim, the REST API returns HTTP `409 Conflict` with JSON body `{"status": "contested", "conflicts": [...]}`. Direct `curl`/`httpx`/`Invoke-RestMethod` callers must inspect `409` response bodies rather than treating all `4xx` responses as transport failures. The `avcs` CLI and `agentvcs_mcp` adapter explicitly unwrap this `409` into a structured `contested` result.
2. **`declare_interface_change` Inbox Targeting:**
   - `contract_change` inbox notices are delivered at declaration time to other agents **currently holding active claims** (narrowed by static dependency graph when an analysis snapshot exists). Agents that join later or hold no active claims yet see an empty `inbox` and should inspect `get_ledger` (`contracts`) or `get_brief`.
3. **Orchestration Plan Task Ordering & Governance Approvals (`v0.1.0` vs `main`):**
   - **On tagged `@v0.1.0`:** Equal-priority tasks in `plan["tasks"]` fall back to random UUID order (`id ASC`), so a dependent `proposed` task can appear at `plan["tasks"][0]`, and draft `key` strings are not serialized. Always call `get_ready_tasks` or filter `status == "ready"` when targeting `@v0.1.0`.
   - **On current `main` (post-`v0.1.0` beta fix):** Tasks sort deterministically by readiness/wave/priority/creation order (`ready` Wave 0 tasks first) and expose `task_key`, `wave_index`, `assignable`, and `ready_task_ids`, while `assign_task` explicitly names incomplete upstream dependencies.
   - `approve_execution_plan` in MCP activates a plan only with an already-approved bound `approval_id`; deciding pending governance approvals (`POST /orchestration/approvals/{id}/decide`) and executing recovery (`POST /orchestration/tasks/{id}/recover`) are restricted to human/admin REST or Dashboard calls.

---

## 5. Security, Storage & Scale Boundaries

1. **Advisory File Enforcement Outside MCP / Git:**
   - MCP claims and `avcs` Git hooks stop cooperating agents and Git commits/pushes (`avcs verify`), **not** uncooperative host processes writing directly to files outside Git/MCP.
2. **Storage Concurrency Model:**
   - Default SQLite WAL supports single-node local storage only (never place SQLite on multi-writer NFS/SMB network shares). Multi-process deployments should use PostgreSQL (`agentvcs[postgres]`), where write transactions still serialize through a PostgreSQL advisory lock (`_ADVISORY_WRITE_LOCK_KEY`) to preserve atomic path-overlap checks.
3. **External Production Controls:**
   - AgentVCS has no built-in TLS termination (terminate TLS with Caddy/Nginx or Tailscale; see `compose.prod.yaml`).
   - Built-in rate limiting defaults to `0` (disabled) in `development` profile and `600` req/min in `production` (`AGENTVCS_ENV=production`).
   - Real external GitHub.com webhook delivery and formal third-party penetration testing have not been performed.
