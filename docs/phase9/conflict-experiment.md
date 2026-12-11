# Phase 9 Conflict Prevention Experiment

Executed by `demo/phase9_experiments.py::run_conflict_experiments()` and covered by `tests/test_phase9_validation.py::test_phase9_conflict_prevention_experiments`.

## Tested Scenarios & Verified Outcomes

| Scenario | Setup | Measured Outcome |
|---|---|---|
| Same-file exclusive claim | `exp-backend` holds `backend/routes.py` exclusive; `exp-frontend` requests `backend/routes.py` | `contested` (`409 Conflict`) |
| Child path under claimed directory | `exp-backend` holds `backend/services/`; `exp-frontend` requests `backend/services/auth.py` | `contested` |
| Parent directory covering claimed file | `exp-backend` holds `backend/routes.py`; `exp-frontend` requests `backend/` | `contested` |
| Bare name without trailing slash | `exp-backend` holds `backend/routes.py`; `exp-frontend` requests `backend` | `granted` (documenting trailing-`/` directory convention) |
| Heartbeat lease renewal | `exp-backend` calls `heartbeat` with `lease_seconds=300` | `expires_at` extended; claim remains active |
| Expired lease takeover | Clock advances `400s` past lease expiration (`_MutableClock`); `exp-frontend` claims `backend/routes.py` | `granted`; stale claim recorded and replaced |
| Explicit release and handoff | `exp-frontend` releases `backend/routes.py`; `exp-backend` re-claims | `granted` |
| Concurrent 8-worker HTTP race | 8 threads (`ThreadPoolExecutor(max_workers=8)`) request `backend/app.py` simultaneously | `1` `200 OK` (`granted`), `7` `409 Conflict` (`contested`) |

## Key Rule Observed

`server/services/paths.py::paths_overlap` matches prefix ownership **only when a directory claim ends with a trailing `/`**. Agents claiming a directory scope must claim `"backend/"`, not `"backend"`.
