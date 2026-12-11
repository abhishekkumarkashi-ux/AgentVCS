# Smart Coordination & Conflict Prediction

Phase 10 separates **hard ownership blocks** from **advisory dependency & contract risks** so agents receive actionable context without false rejections on non-overlapping files.

## Pre-Claim Context (`POST /intelligence/pre-claim-context` & MCP `get_pre_claim_context`)

Before calling `claim`, an agent or developer can inspect read-only risk context for a target set of paths:

- `safe_to_claim` (`bool`): `false` only when hard active exclusive/directory ownership conflicts exist on the requested paths.
- `existing_owners`: currently active claim holders overlapping the requested paths.
- `related_files`: static upstream/downstream dependencies (both same-language and cross-language).
- `related_api_contracts`: OpenAPI/FastAPI endpoints implemented by or consumed by the requested files.
- `active_dependent_claims`: claims currently held by agents on upstream/downstream related files (cross-language aware).
- `recent_contract_changes`: recent declared contracts touching the requested or related paths.
- `hard_conflicts`, `advisory_dependency_risks`, `contract_compatibility_risks`: partitioned lists with severity and explanations.
- `recommendations`: explainable next steps.

## Coordination Risk Report (`GET /intelligence/coordination-risks`)

`IntelligenceService.coordination_risks` combines Phase 1–9 risks (`overlapping_claims`, `coupled_files`, `interface_change`, `claim_expiring_during_dependent_work`) with Phase 10 cross-language signals:

- `shared_api_contract_conflict` (`high`): different agents hold concurrent claims on backend endpoint providers/schemas and frontend endpoint consumers.
- `high_impact_shared_module` (`medium`): active claim covers a high fan-out module (`>= 4` impacted files or cross-language dependents).
- `affected_test_not_updated` (`low`): active claim impacts tests that are currently unclaimed.
- `unreleased_interface_change` (`medium`): proposed contract declaration affects other claimed files or downstream work.
- `risk_breakdown`: structured dictionary separating `hard_ownership_conflicts`, `contract_compatibility_risks`, and `advisory_dependency_risks`.

## Merge Forecasting Improvements

`forecast_merge` enriches `compatibility_warnings` with `cross_language_dependency_overlap` evidence when uncommitted/branch edits overlap downstream cross-language consumers held by other active claims.
