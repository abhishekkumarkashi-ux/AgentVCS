from demo.multi_agent_demo import run_multi_agent_demo


def test_realistic_backend_frontend_multi_agent_demo_succeeds():
    summary = run_multi_agent_demo()
    assert summary["simulation_mode"] == "scripted_mcp_stdio_sessions"
    assert summary["contested_detected"] is True
    assert summary["notice_received_by_frontend"] is True
    assert summary["leases_renewed"] is True
    assert "src/frontend.py" in summary["blast_radius_affected_files"]
    assert summary["merge_forecast_status"] == "complete"
    assert summary["active_claims_after_release"] == 0
    assert summary["recent_event_count_after_release"] > 0
    assert summary["final_project_tests_passed"] is True
