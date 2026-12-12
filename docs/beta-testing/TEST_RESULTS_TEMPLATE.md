# AgentVCS External Beta — Test Results Template

Complete this template after executing [BETA_TEST_PLAN.md](BETA_TEST_PLAN.md).  
**Security reminder:** Never include real bearer tokens, passwords, private repository secrets, or raw `Authorization` headers in this report.

---

## 1. Tester & Environment Information

- **Tester Name / Handle:** `<fill in>`
- **Date (UTC):** `<YYYY-MM-DD>`
- **OS & Architecture:** `<Windows 11 x64 / Ubuntu 24.04 x64 / macOS arm64>`
- **Python Version:** `<python --version>`
- **Git Version:** `<git --version>`
- **Install Method:** `<git+https://...@main | git clone main + pip install . | Docker Compose>`
- **AgentVCS Version Output (`avcs --version`):** `<avcs 0.1.0>`
- **Database Backend:** `<SQLite | PostgreSQL 16>`
- **AI Clients Tested (exact versions):**
  - Client A: `<e.g., codex-cli X.Y.Z / Claude Code X.Y.Z / Scripted MCP SDK>`
  - Client B: `<e.g., codex-cli X.Y.Z / VS Code Copilot X.Y.Z / Scripted MCP SDK>`

---

## 2. Pre-Submission Safety Checklist

- [ ] Tested in an isolated temporary directory and disposable database (no production DB touched).
- [ ] All tokens, passwords, and private local paths redacted from logs and tables below.
- [ ] Each test result clearly distinguishes **Real AI Client Session** vs **Scripted SDK / Acceptance Run** vs **UNVERIFIED**.

---

## 3. Scenario Results

| Test ID | Scenario | Mode (`Real LLM` / `Scripted MCP` / `Manual REST-UI`) | Expected Outcome | Actual Outcome | Status (`PASS` / `FAIL` / `UNVERIFIED` / `BLOCKED`) | Notes (Redacted) |
|---|---|---|---|---|---|---|
| `BT-01` | Clean install, `/healthz`, `/readyz`, 2 distinct human tokens, cross-project `403` | | | | | |
| `BT-02` | Two independent MCP sessions connect & discover tools | | | | | |
| `BT-03` | Shared claims (`mode="shared"`) granted for both agents | | | | | |
| `BT-04` | Exclusive claim conflict (`contested` / `409`) & `avcs verify` blocking | | | | | |
| `BT-05` | Interface change declaration & `inbox` notice delivery | | | | | |
| `BT-06` | Plan creation, approval, activation, dependency gating & `assign_task` | | | | | |
| `BT-07` | Task progress (`started`, duplicate `idempotency_key`, `heartbeat`, spoof check) | | | | | |
| `BT-08` | Stalled task detection, bound `task.recovery` approval, recovery & replay block | | | | | |
| `BT-09` | Claim release (`done`), re-acquisition by Agent B & clean ledger | | | | | |
| `BT-10` | Live Dashboard UI, SSE stream, REST endpoints & server restart persistence | | | | | |
| `AUTO-01` | Reproducible script (`demo/beta_scenario.py`) | Scripted MCP | All assertions pass cleanly | | | |

---

## 4. Failures, Unexpected Behavior & Usability Problems

Record every error message, confusing workflow step, missing CLI command, or documentation mismatch observed during testing.

### Issue 1: `<Short Title>`
- **Severity:** `<Blocker | High | Medium | Low>`
- **Component:** `<Install | CLI | REST API | MCP Server | Orchestration | Dashboard | Docs>`
- **Reproduction Steps:**
  1. `<step 1>`
  2. `<step 2>`
- **Expected Behavior:** `<what should happen>`
- **Actual Behavior:** `<exact error / observation>`
- **Suggested Fix / Workaround:** `<notes>`

*(Copy Issue block for additional findings.)*

---

## 5. Overall Beta Verdict

- **Can a new developer install and run AgentVCS without reading source code?** `<Yes / With workarounds / No>`
- **Would you recommend moving from Beta to wider release?** `<Ready / Needs fixes first>`
- **Top 3 Priorities Before Wider Release:**
  1. `<item 1>`
  2. `<item 2>`
  3. `<item 3>`

---

## 6. How to Submit Beta Feedback

1. Verify no bearer tokens, passwords, or private host paths remain in your copy of this report.
2. Collect redacted environment diagnostics (`avcs db info` and `avcs doctor`).
3. Open an issue at **<https://github.com/abhishekkumarkashi-ux/AgentVCS/issues>** with this completed report and your redacted diagnostics attached.
