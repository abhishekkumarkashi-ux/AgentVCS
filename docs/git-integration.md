# Git Integration

AgentVCS Git integration checks repository changes against the existing project
ledger. It does not modify source files, merge branches, or create claims on behalf
of an agent.

## Requirements and repository configuration

Install AgentVCS in the environment used by the repository's Git hooks. Git 2.38 or
newer is recommended; branch reconciliation uses `git merge-tree --write-tree`,
introduced in Git 2.38. The verifier can inspect a repository other than the
AgentVCS server's own checkout.

Create `.avcs/config.yml` in the target repository:

```yaml
server_url: http://127.0.0.1:8000
project_id: "your-project-id"
tool: codex
label: backend
require_claim: false
base_branch: main
```

Keep credentials out of this file. Set `AGENTVCS_TOKEN` in the invoking process.
The authenticated human must be a member of the configured project. The tool and
label identify that human's agent session; use the same pair that owns the claims
you expect verification to recognize.

Environment values override repository settings:

| Variable | Purpose | Default |
|---|---|---|
| `AGENTVCS_TOKEN` | Human bearer token | Required |
| `AGENTVCS_SERVER_URL` | AgentVCS API URL | `http://127.0.0.1:8000` |
| `AGENTVCS_PROJECT_ID` | Project to verify | Required in config or environment |
| `AGENTVCS_TOOL` | Authenticated agent tool identity | `custom` |
| `AGENTVCS_AGENT_LABEL` | Authenticated agent label | `default` |
| `AGENTVCS_REQUIRE_CLAIM` | Treat unclaimed changes as violations | Config value or `false` |
| `AGENTVCS_BASE_BRANCH` | Default reconciliation base | `main` |

Use the normal AgentVCS login/provisioning process to obtain a token. Do not pass an
agent ID to `avcs verify`: it registers or refreshes the agent session for the
authenticated human using the configured tool and label.

## Verify changes

```powershell
avcs verify
avcs verify --mode staged
avcs verify --mode worktree
avcs verify --mode all
avcs verify --repo C:\work\another-repository --config C:\secure\repo-config.yml
```

The default `all` mode checks both staged and unstaged tracked changes, plus
untracked non-ignored files. `staged` checks the index against `HEAD`; `worktree`
checks unstaged tracked changes and untracked non-ignored files. Rename checks cover
both the old and new paths; copy checks cover the destination. Git paths are parsed
using NUL delimiters and normalized before ledger comparison, including paths with
spaces and non-ASCII characters.

Exit codes are `0` for allowed changes (warnings may still be reported), `1` for
ownership/protection violations, `2` for invalid configuration or Git/API errors,
and `3` when the ledger cannot be reached. Reports are JSON on stdout; diagnostics
are written to stderr. Unclaimed changes warn by default. Set `require_claim: true`
to make an unclaimed edit a violation. An active exclusive claim held by another
agent always blocks an overlapping change. Protected paths require the authenticated
agent's active approved claim.

## Git inspection and reconciliation

```powershell
avcs git status
avcs git diff
avcs git diff --mode staged
avcs git diff --base origin/main --head HEAD
avcs git reconcile --base main
avcs git reconcile --base main --branch feature/auth
```

`avcs git status` reports the repository root, branch, current commit (or `null`
before the first commit), and changed paths. `avcs git diff` reports machine-read
Git status codes and paths. A base/head pair compares those revisions directly.

`avcs git reconcile` compares the checked-out commit with the configured or supplied
base branch, reports the merge base, changed paths, overlapping claims, and
Git-detected merge conflicts. It does not merge or alter the working tree. If Git
does not support `merge-tree --write-tree`, reconciliation reports merge analysis as
unavailable; path/claim verification remains available.

## Pre-commit hook

```powershell
avcs hooks install
avcs hooks install --repo C:\work\another-repository
avcs hooks uninstall
```

Installation is idempotent. If the repository already has a regular `pre-commit`
hook, AgentVCS preserves it as `pre-commit.agentvcs-user` and runs it first. A
nonzero user-hook result stops the commit. Uninstall restores that original hook
only if the AgentVCS-managed hook is unchanged; modified managed hooks are left in
place for manual inspection. Symlinks and `core.hooksPath` locations outside the
repository are refused.

The hook invokes `avcs verify --mode staged`; make sure the CLI is on Git's `PATH`
when committing. A local hook allows the commit only when the ledger is unavailable
(exit code 3), with a visible warning, to avoid making offline local work impossible.
Invalid credentials, configuration errors, violations, and other failures block
the commit. CI remains fail-closed.

The hook reads the same token/configuration environment and `.avcs/config.yml` as
the CLI. Configure the token through a credential manager or process environment,
never in the hook or repository config.

## GitHub Actions

The reusable workflow at
`.github/workflows/agentvcs-verify.yml` runs for pull requests and supports
`workflow_call`. Before checking out full history or installing the CLI, it checks
whether all three settings (`AGENTVCS_SERVER_URL`, `AGENTVCS_PROJECT_ID`, and
`AGENTVCS_TOKEN`) are configured. Configure repository variables:

- `AGENTVCS_SERVER_URL`
- `AGENTVCS_PROJECT_ID`
- Optional `AGENTVCS_TOOL` (defaults to `codex`)
- Optional `AGENTVCS_AGENT_LABEL` (defaults to `default`)
- Optional `AGENTVCS_REQUIRE_CLAIM` (`true` or `false`)

Add `AGENTVCS_TOKEN` as a repository or environment secret. The token must belong
to a human who is a member of the configured project. The configured tool and label
must identify the agent whose claims should count as the verifier's own claims.
The workflow does not accept a caller-supplied agent ID.

When all three settings are present, the workflow executes full PR base-to-head
ownership verification via `avcs verify --mode all`. When any of the three settings
is absent (such as on repositories without a hosted AgentVCS server, or pull requests
from forks where GitHub withholds repository secrets from standard `pull_request`
workflows), it exits `0` and logs a `::notice::` stating that ownership verification
was skipped because no hosted AgentVCS server is configured, without printing any
secret values. Normal test and Docker CI jobs in `.github/workflows/tests.yml` remain
mandatory. Teams enforcing strict merge gating on fork PRs should pair branch
protection with a trusted `workflow_call` flow rather than switching to
`pull_request_target` without a separately reviewed design.

## GitHub webhooks

Configure a GitHub webhook to send JSON `push`, `pull_request`, and `delete` events
to:

```text
POST https://<agentvcs-host>/webhooks/github
```

Set a high-entropy webhook secret in GitHub and configure the same value as
`AGENTVCS_GITHUB_WEBHOOK_SECRET` on the AgentVCS server. GitHub's
`X-Hub-Signature-256` HMAC is checked against the exact raw request body with
constant-time comparison. The handler validates event type, payload shape,
repository/project association, and the UUID delivery ID. Delivery IDs and payload
digests are recorded transactionally to reject duplicates; payloads and secrets are
not stored. Oversized bodies and unsupported media types/events are rejected.

GitHub signs the body but does not provide a signed delivery timestamp. The optional
`X-AgentVCS-Timestamp` header is freshness-checked when present, but is not treated
as authenticated by GitHub's signature and is not required. Replay protection relies
on the durable delivery ID and payload digest registry.

On relevant events, pushes mark matching interface contracts committed, merged PRs
release active claims on the merged branch and mark their contracts merged, and
deleted branches abandon their active branch claims. Each accepted delivery is
recorded as a project event. The webhook route uses the per-project shared secret
instead of bearer-token auth; keep that secret private and rotate it if exposed.

## Troubleshooting

- **Missing project ID:** Add `project_id` to `.avcs/config.yml` or set
  `AGENTVCS_PROJECT_ID`.
- **401/403 from the API:** Check `AGENTVCS_TOKEN` and confirm the token's human is
  a member of the configured project.
- **Your own claim is not recognized:** Match the configured tool and label to the
  agent session that created the claim, and ensure the claim branch matches the
  checked-out/selected branch.
- **Commit blocked by another owner:** Inspect the JSON report and coordinate a
  release or handoff through AgentVCS.
- **Unclaimed file warning:** Claim it before editing, or set `require_claim: true`
  if all changes must be claimed.
- **Hook reports ledger unavailable:** Check server reachability. Local hook mode
  warns and proceeds only for this failure; CI does not.
- **Hook install refuses:** Inspect existing hook/backup files and `core.hooksPath`.
  AgentVCS intentionally does not overwrite external hooks or hooks outside the
  repository.
- **Reconciliation says unavailable:** Upgrade Git to 2.38 or newer for
  `merge-tree --write-tree`.
- **Webhook returns 401/503:** Confirm the configured secret exactly matches GitHub
  and that the server environment variable is present.
