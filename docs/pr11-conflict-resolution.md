# PR #11 conflict resolution

Reviewed 2026-12-24. Merge direction is origin/main (55e212f) into fix/production-auth-deployment (8b7584b). Local recovery branch backup/pr11-before-main-20261224-113855 points at the original PR head. The working tree initially contained only an untracked nested test clone and a PowerShell cache. Both remain outside the commit.

## Resolution decisions

The main tree at 55e212f and the earlier feature ancestor ca6201b share Git tree a473ef6f9c5ab379018b1886754f7077fa9a99f8. PR #10 incorporated the earlier work with different ancestry. The common merge base therefore predates content already present in both branches. Comparing the actual trees and each conflicting hunk showed that no unique main-side changes would be lost by retaining the following newer behavior.

| File | Resolution |
| --- | --- |
| README.md | Retained the SQLite checkout fallback, GitHub CLI commands, five pages, browser sessions, API access rules and links. Removed the obsolete claim that project listing is unavailable. |
| docs/production_verification_report.md | Reconciled the add/add conflict with the v3 baseline and subsequent v4 observations. Kept the qualification that earlier deployment results do not establish current availability. |
| fly.toml | Preserved production mode, HTTPS, port 8080, the data volume and readiness probe. Kept AGENTVCS_REPOSITORIES_ROOT under /data/repositories for persistent checkouts. |
| server/api/routes.py | Kept RedirectResponse for the root redirect, JSONResponse and StreamingResponse. HTMLResponse belongs in the separate page router. Preserved bearer authentication, restricted dashboard sessions, membership checks and token revocation. |

Git merged cli/main.py and tests/test_api.py automatically. The resolved index matched the pre-merge feature tree byte for byte before this report was added. Only this report changes relative to the feature parent. The merge records the latest main ancestry. No migration, production deployment, force push or pull request merge was needed.

## Verification

- The main Python suite passed 200 tests in 340.26 seconds. The three PostgreSQL tests skipped in this run passed separately below.
- Live PostgreSQL 16 in an isolated container passed all 15 checks across the scalability and release-hardening suites. This run overlaps the default tests.
- Sample project passed 4 tests and task manager backend passed 2. The benchmark smoke run completed without errors over 20 iterations after 2 warmups.
- All 4 Node tests passed. Vite production build and strict TypeScript 5 checks on both TypeScript sources passed. TypeScript and React types were installed in an isolated copy. No dedicated Python type checker is configured.
- Chromium passed all five pages at mobile and desktop widths, including protected approval, live updates, analysis, forecast, planning, replay, search and sign-out.
- Python compilation, JavaScript syntax checks, scope checks on changed Python and JavaScript, and checks for duplicate method/path pairs across 86 route registrations passed. TOML, workspace JSON and Compose YAML passed duplicate-key checks.
- Both Compose configurations validated. Python wheel and source distribution built and passed Twine checks. A Docker image built from the tracked tree passed an isolated production-mode check. Health, readiness and dashboard pages returned 200, unauthenticated project listing returned 401 and disabled API documentation returned 404. No live Fly.io deployment was attempted.
- No unresolved paths or conflict markers remained. Test tooling emitted deprecation warnings for the Starlette test client and pytest-asyncio fixture configuration.

## All files changed relative to origin/main

The list includes this report. Status A denotes an addition and M denotes a modification.

~~~text
A	.vscode/settings.json
A	.vscode/tasks.json
M	ARCHITECTURE.md
M	README.md
M	SECURITY.md
M	cli/main.py
A	demo/dashboard_smoke.py
M	demo/phase12_dashboard_check.mjs
M	docs/architecture.md
A	docs/dashboard-entry.png
A	docs/dashboard-overview.png
M	docs/decisions.md
M	docs/production_verification_report.md
M	fly.toml
A	run_dev.py
M	server/analysis/service.py
A	server/api/dashboard.py
M	server/api/routes.py
M	server/config.py
A	server/integrations/github_sync.py
M	server/main.py
M	server/models/schemas.py
M	server/services/core.py
M	tests/test_api.py
M	tests/test_claim_engine.py
A	tests/test_dashboard_pages.py
A	tests/test_github_connect.py
M	tests/test_phase9_validation.py
A	web/static/analysis.js
A	web/static/board.js
M	web/static/dashboard.js
A	web/static/forecast.js
A	web/static/history.js
M	web/static/styles.css
A	web/static/tasks.js
A	web/templates/analysis.html
A	web/templates/board.html
A	web/templates/branches.html
M	web/templates/dashboard.html
A	web/templates/forecast.html
A	web/templates/history.html
A	web/templates/tasks.html
A	docs/pr11-conflict-resolution.md
~~~
