# Phase 11 Cross-Language Integration Coordination

`OrchestrationService.get_orchestration_risks()` combines Phase 10 cross-language static/OpenAPI intelligence with Phase 11 task graphs so multi-agent coordination surfaces integration hazards before merge.

## Signals Correlated

1. **Cross-Language Blast Radius & Contract Compatibility:** Uses `AnalysisService.api_consumers()` and `AnalysisService.contract_compatibility()` to map Python FastAPI schemas and routes across OpenAPI endpoints into JavaScript/TypeScript clients, TSX/JSX UI components, and tests.
2. **Task-Level Interface Risks:** Inspects every active task's `relevant_files` against:
   - Recent contract declarations (`interface_declarations`)
   - Cross-language downstream consumers (`integration_checkpoints`)
   - Hard ownership conflicts, unreleased interface changes, and unaffected/unupdated test files reported by `IntelligenceService.coordination_risk_report()`.
3. **Checkpoint Gatekeeping:** Tasks connected by `dependency_kind="contract"` or `"integration"` remain non-ready until upstream API providers reach `completed` and publish agreed contract shapes.

## Integration Risk Output

`GET /orchestration/risks?project_id=...&plan_id=...` returns:

- `integration_risks`: per-task downstream consumer impact and active contract warnings
- `coordination_risks` & `risk_breakdown`: categorized into `hard_ownership_conflicts`, `contract_compatibility_risks`, and `advisory_dependency_risks`
- `contract_compatibility`: OpenAPI diff summary (breaking/non-breaking counts, affected consumer count)
- `integration_checkpoints`: endpoint-grouped provider, consumer, and test mappings (bounded to 50 checkpoints per response).
