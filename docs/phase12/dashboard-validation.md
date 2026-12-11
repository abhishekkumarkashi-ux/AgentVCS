# Phase 12 Dashboard UI Validation (Live Headless Chromium CDP)

The AgentVCS Orchestration Dashboard (`web/templates/dashboard.html`, `web/static/dashboard.js`) was tested end-to-end inside a real headless Chromium browser (`chromium-1248/chrome.exe`) controlled over Chrome DevTools Protocol by `demo/phase12_dashboard_check.mjs`.

## Browser Test Matrix & Observed Results

| State / Feature Tested | Action Executed in Chromium | Observed DOM / Console Outcome |
| --- | --- | --- |
| Initial Load & CSP | Navigated to `/dashboard` | Loaded `"AgentVCS dashboard"`, strict `script-src 'self'` CSP, `0` runtime exceptions |
| Error State | Submitted invalid bearer token in `#connect-form` | `#status` rendered `"Invalid bearer token"`; `#workspace` remained `hidden: true` |
| Empty Project State | Signed in to fresh project with zero plans/stalls | `#orchestration-plans` showed `"No execution plans yet"`; `#orchestration-recovery` showed `"No stalled tasks detected"` |
| Goal Submission | Submitted `"Add priority task management with backend API, frontend UI and tests."` in `#orch-plan-form` | Pending plan and approval card rendered with `Approve` button |
| Approval & Activation | Clicked `Approve` button, then `Activate plan` button | Plan transitioned to `active`; `#orchestration-plans` showed `4 tasks · 4 wave(s)`; `#orch-plan-summary` showed `"1 plan(s) · 1 ready, 0 active, 0 completed"` |
| SVG DAG Visualization | Inspected `#orchestration-dag svg` | SVG rendered with `4` circles (`circles: 4`) and `4` dependency lines (`edges: 4`) |
| Capabilities & Recommendations | Inspected `#orchestration-capabilities` and `#orchestration-recommendations` | Rendered `ui-be` capability profile (`matched 2/2`, score `85`, `eligible`) and unmeasured note |
| Task Filters | Selected `status = ready` in `#orch-status-filter` | Summary updated live to `"(showing 1 filtered)"`; restored cleanly on filter reset |
| Large-Data State (50 Tasks) | Created 50-task plan via API and clicked `#refresh-button` | `#orch-plan-summary` showed `"2 plan(s) · ... (showing 54 filtered)"`; bounded DOM rendered `20` task cards (`renderedTasks: 20`) and `24` SVG DAG nodes (`dagCircles: 24`); `#token` remained cleared (`""`); `runtime_exceptions: 0` |
| UI Fixes Applied During Validation | `server/orchestration/service.py`, `web/static/dashboard.js` | Fixed `list_execution_plans()` omitting `"waves"` (`0 wave(s)` -> `4 wave(s)`) and added `Assigned: <label> (<tool>)` visibility on task cards |
