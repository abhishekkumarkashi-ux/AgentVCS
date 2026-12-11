"""Automated validation tests for Phase 11 end-to-end demo and benchmark suite."""

from __future__ import annotations

import asyncio
from pathlib import Path

from demo.phase11_benchmark import run_benchmark
from demo.phase11_orchestration_demo import run_demo_async


def test_phase11_orchestration_demo_end_to_end(tmp_path: Path) -> None:
    out_file = tmp_path / "demo_summary.json"
    summary = asyncio.run(run_demo_async(out_file))
    assert out_file.exists()
    assert summary["execution_mode"] == "scripted_agents_plus_real_mcp_stdio"
    assert summary["plan_status"] == "completed"
    assert all(status == "completed" for status in summary["task_statuses"].values())
    assert summary["frontend_blocked_while_backend_active"] is True
    assert summary["mcp_sessions"]["agent_a_backend_tools_discovered"] >= 30
    assert summary["mcp_sessions"]["agent_b_frontend_tools_discovered"] >= 30
    assert summary["mcp_sessions"]["agent_a_errors"] == []
    assert summary["mcp_sessions"]["agent_b_errors"] == []
    assert summary["mcp_sessions"]["agent_b_notices_received"] >= 1
    assert summary["qa_validation"]["passed"] is True
    assert summary["stalled_recovery_demo"]["alerts_detected"] == 1
    assert summary["stalled_recovery_demo"]["condition"] == "lease_expired"
    assert summary["stalled_recovery_demo"]["recovered_status"] == "ready"
    assert summary["stalled_recovery_demo"]["preserved_active_claims"] == 1
    assert summary["merge_approval_status"] == "approved"


def test_phase11_benchmark_smoke(tmp_path: Path) -> None:
    out_file = tmp_path / "bench_smoke.json"
    report = run_benchmark((2, 4), out_file)
    assert out_file.exists()
    assert report["peak_memory_kb"] > 0
    assert len(report["tiers"]) == 2
    for tier in report["tiers"]:
        assert tier["concurrent_progress_updates"]["error_rate"] == 0.0
        assert tier["heartbeat_processing"]["error_rate"] == 0.0
        assert tier["multi_agent_task_completion"]["avg_ms"] >= 0.0
        assert tier["phase10_claim_baseline"]["count"] == tier["agents"]
