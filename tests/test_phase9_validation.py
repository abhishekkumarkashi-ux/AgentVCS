"""Automated Phase 9 validation tests covering task manager, experiments,
benchmarks, recovery, security boundaries, and dashboard visibility.
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from demo.phase9_benchmark import run_phase9_benchmark
from demo.phase9_experiments import (
    run_conflict_experiments,
    run_contract_change_experiment,
    run_e2e_app_validation,
    run_recovery_and_security_suite,
)
from server.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_phase9_conflict_prevention_experiments() -> None:
    result = run_conflict_experiments()
    assert result["same_file_conflict_status"] == "contested"
    assert result["child_blocked_by_parent_dir"] == "contested"
    assert result["parent_dir_blocked_by_child_file"] == "contested"
    assert result["bare_dir_blocked_by_child_file"] == "contested"
    assert result["sibling_dir_granted"] == "granted"
    assert result["heartbeat_extended"] is True
    assert result["expired_lease_takeover_status"] == "granted"
    assert result["explicit_release_reclaim_status"] == "granted"
    assert result["concurrent_8_workers_granted"] == 1
    assert result["concurrent_8_workers_contested"] == 7


def test_phase9_contract_change_and_ast_boundaries() -> None:
    result = run_contract_change_experiment()
    assert result["python_files_analyzed"] >= 8
    assert "backend/routes.py" in result["blast_radius_for_backend_schemas"]
    assert result["cross_language_js_detected_by_ast"] is True
    assert result["frontend_notified_when_target_is_python_only"] is True
    assert result["route_target_analysis_complete"] is True
    assert result["frontend_inbox_notices_on_route_change"] >= 1


def test_phase9_task_manager_e2e_validation() -> None:
    result = run_e2e_app_validation()
    assert result["live_js_client_to_fastapi_crud"] is True
    assert result["backend_pytest_passed"] is True
    assert result["frontend_unit_tests_passed"] is True
    assert result["frontend_vite_build_passed"] is True


def test_phase9_failure_recovery_and_security_boundaries() -> None:
    result = run_recovery_and_security_suite()
    assert result["api_restart_claim_preserved"] is True
    assert result["cross_project_blocked_status"] == 403
    assert result["impersonation_blocked_status"] in (403, 404)
    assert result["unauthenticated_blocked_status"] == 401
    assert result["tokens_absent_from_events"] is True
    assert result["backup_integrity"] == "ok"
    assert result["restored_db_claim_verified"] is True


def test_phase9_benchmark_smoke() -> None:
    report = run_phase9_benchmark(worker_counts=(2, 4))
    assert len(report["concurrency_scaling"]) == 2
    for row in report["concurrency_scaling"]:
        assert row["granted"] == 1
        assert row["coordination_failures"] == 0
    assert report["operations"]["claim_acquisition"]["error_rate"] == 0.0
    assert report["operations"]["ledger_retrieval"]["error_rate"] == 0.0


def test_phase9_dashboard_timeline_controls(tmp_path: Path) -> None:
    app = create_app(str(tmp_path / "dash_p9.db"))
    with TestClient(app) as client:
        html_resp = client.get("/dashboard/history")
        assert html_resp.status_code == 200
        assert 'id="timeline-agent-filter"' in html_resp.text
        assert 'id="timeline-category-filter"' in html_resp.text
        assert 'id="timeline-order"' in html_resp.text
        assert 'id="timeline-summary"' in html_resp.text

        js_resp = client.get("/static/history.js")
        assert js_resp.status_code == 200
        assert "renderTimeline" in js_resp.text
