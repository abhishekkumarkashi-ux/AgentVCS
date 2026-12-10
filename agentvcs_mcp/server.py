"""MCP stdio adapter for the authenticated AgentVCS REST API."""

import sys
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP
from pydantic import ValidationError

from agentvcs_mcp.config import MCPSettings, load_config
from cli.client import LedgerClient, LedgerClientError
from server.models.schemas import (
    AgentCreate,
    AnalysisRequest,
    BlastRadiusRequest,
    ClaimCheck,
    ClaimCreate,
    ContractCreate,
    DecisionCreate,
    HeartbeatRequest,
    ReleaseRequest,
)
from server.services.paths import normalize_path, paths_overlap


def create_server(
    settings: MCPSettings,
    client: LedgerClient | None = None,
) -> tuple[FastMCP, LedgerClient, str]:
    api = client or LedgerClient(settings.server_url, settings.token)
    session = api.request(
        "POST",
        "/agents/session",
        json=AgentCreate(
            project_id=settings.project_id,
            tool=settings.tool,
            label=settings.label,
        ).model_dump(mode="json"),
    )
    agent_id = session.get("id")
    if not agent_id or session.get("project_id") != settings.project_id:
        api.close()
        raise LedgerClientError("ledger returned an invalid agent session")

    mcp = FastMCP(
        name="AgentVCS",
        instructions=(
            "You are connected to one authenticated AgentVCS project and agent session. "
            "Claim paths before editing, heed contested results, check the inbox, and "
            "release completed claims. Project and agent identity are bound by server "
            "configuration and cannot be changed through tool arguments."
        ),
    )

    def safe_tool(action):
        try:
            return {"ok": True, "result": action()}
        except (LedgerClientError, ValidationError, ValueError) as error:
            return {"ok": False, "error": str(error)}

    @mcp.tool()
    def get_ledger() -> dict[str, Any]:
        """Read active claims, project agents, contracts, decisions, and recent events."""
        return safe_tool(
            lambda: api.request(
                "GET",
                "/ledger",
                params={"project_id": settings.project_id, "agent_id": agent_id},
            )
        )

    @mcp.tool()
    def claim(
        paths: list[str],
        intent: str,
        task: str = "",
        mode: Literal["exclusive", "shared"] = "exclusive",
        branch: str | None = None,
        base_sha: str | None = None,
        lease_seconds: int | None = None,
    ) -> dict[str, Any]:
        """Atomically claim repository-relative paths before editing them."""
        def request_claim():
            body = ClaimCreate(
                project_id=settings.project_id,
                agent_id=agent_id,
                paths=paths,
                intent=intent,
                task=task,
                mode=mode,
                branch=branch,
                base_sha=base_sha,
                lease_seconds=(
                    settings.lease_seconds if lease_seconds is None else lease_seconds
                ),
            )
            result = api.request("POST", "/claims", json=body.model_dump(mode="json"))
            return {
                **result,
                "paths": result.get("paths", body.paths),
                "lease_expires_at": result.get("lease_expires_at"),
            }

        return safe_tool(request_claim)

    @mcp.tool()
    def check(
        paths: list[str],
        mode: Literal["exclusive", "shared"] = "exclusive",
    ) -> dict[str, Any]:
        """Check path availability without creating a claim."""
        def check_paths():
            body = ClaimCheck(
                project_id=settings.project_id,
                agent_id=agent_id,
                paths=paths,
                mode=mode,
            )
            return api.request("POST", "/claims/check", json=body.model_dump(mode="json"))

        return safe_tool(check_paths)

    @mcp.tool()
    def declare_interface_change(
        target: str,
        kind: Literal["signature", "route", "schema", "config", "other"],
        before: str,
        after: str,
        expected_impact: str,
        claim_id: str | None = None,
    ) -> dict[str, Any]:
        """Declare a proposed interface change and notify agents with active claims."""
        def declare():
            body = ContractCreate(
                project_id=settings.project_id,
                agent_id=agent_id,
                claim_id=claim_id,
                target=target,
                kind=kind,
                before=before,
                after=after,
                expected_impact=expected_impact,
            )
            return api.request("POST", "/contracts", json=body.model_dump(mode="json"))

        return safe_tool(declare)

    @mcp.tool()
    def inbox(
        unread_only: bool = True,
        mark_read: bool = True,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Retrieve this agent's notices and recent addressed coordination events."""
        def read_inbox():
            notices = api.request(
                "GET",
                "/inbox",
                params={
                    "project_id": settings.project_id,
                    "agent_id": agent_id,
                    "unread_only": unread_only,
                    "mark_read": mark_read,
                    "limit": limit,
                },
            )
            ledger = api.request(
                "GET",
                "/ledger",
                params={"project_id": settings.project_id, "agent_id": agent_id},
            )
            events = [
                event
                for event in ledger["recent_events"]
                if event["agent_id"] == agent_id
            ]
            return {"notices": notices, "coordination_events": events}

        return safe_tool(read_inbox)

    @mcp.tool()
    def release(claim_id: str, summary: str = "") -> dict[str, Any]:
        """Release one of this agent's claims with a handoff summary."""
        def release_claim():
            body = ReleaseRequest(agent_id=agent_id, summary=summary)
            return api.request(
                "POST",
                f"/claims/{claim_id}/release",
                json=body.model_dump(mode="json"),
            )

        return safe_tool(release_claim)

    @mcp.tool()
    def log_decision(
        title: str,
        description: str,
        reasoning: str,
        related_files: list[str] | None = None,
    ) -> dict[str, Any]:
        """Record a project decision and its reasoning in the shared event ledger."""
        def record_decision():
            body = DecisionCreate(
                project_id=settings.project_id,
                agent_id=agent_id,
                title=title,
                description=description,
                reasoning=reasoning,
                related_files=related_files or [],
            )
            return api.request("POST", "/decisions", json=body.model_dump(mode="json"))

        return safe_tool(record_decision)

    @mcp.tool()
    def get_brief(task: str, paths: list[str] | None = None) -> dict[str, Any]:
        """Build a concise, rule-based brief from the current project ledger."""
        def build_brief():
            ledger = api.request(
                "GET",
                "/ledger",
                params={"project_id": settings.project_id, "agent_id": agent_id},
            )
            notices = api.request(
                "GET",
                "/inbox",
                params={
                    "project_id": settings.project_id,
                    "agent_id": agent_id,
                    "unread_only": True,
                    "mark_read": False,
                    "limit": 20,
                },
            )
            requested_paths = [normalize_path(path) for path in (paths or [])]
            availability = None
            if requested_paths:
                body = ClaimCheck(
                    project_id=settings.project_id,
                    agent_id=agent_id,
                    paths=requested_paths,
                    mode="exclusive",
                )
                availability = api.request(
                    "POST",
                    "/claims/check",
                    json=body.model_dump(mode="json"),
                )

            active_claims = ledger["claims"]
            relevant_claims = active_claims
            if requested_paths:
                relevant_claims = [
                    held
                    for held in active_claims
                    if any(
                        paths_overlap(requested, claim_path["path"])
                        for requested in requested_paths
                        for claim_path in held["paths"]
                    )
                ]
            lines = [
                f"Task: {task}",
                f"Project: {settings.project_id}",
                f"Your agent session: {agent_id}",
                "Active claims: "
                + (
                    "; ".join(
                        f"{', '.join(path['path'] for path in held['paths'])} "
                        f"({held['agent_id']}: {held['intent']})"
                        for held in relevant_claims[:8]
                    )
                    or "none relevant"
                ),
            ]
            if availability is not None:
                lines.append(
                    "Path check: "
                    + ("available" if availability["allowed"] else "not available")
                    + (f"; conflicts={availability['conflicts']}" if availability["conflicts"] else "")
                )
            other_agents = [
                f"{agent['label']} ({agent['tool']})"
                for agent in ledger["agents"]
                if agent["id"] != agent_id
                and any(claim["agent_id"] == agent["id"] for claim in active_claims)
            ]
            lines.append(
                "Other active agents: "
                + (", ".join(other_agents)[:600] if other_agents else "none")
            )
            lines.append(
                "Recent interface changes: "
                + (
                    "; ".join(
                        f"{contract['target']} ({contract['kind']}): {contract['expected_impact']}"
                        for contract in ledger["contracts"][:5]
                    )
                    or "none"
                )
            )
            lines.append(
                "Unread notices: "
                + (
                    "; ".join(
                        f"{notice['kind']}: {notice['payload']}" for notice in notices[:5]
                    )
                    or "none"
                )
            )
            lines.append(
                "Recent decisions: "
                + (
                    "; ".join(
                        f"{decision['title']}: {decision['description']}"
                        for decision in ledger["decisions"][:5]
                    )
                    or "none"
                )
            )
            lines.append("Impact and claim information is advisory; confirm before editing.")
            analysis_contracts = api.request(
                "GET",
                "/analysis/contracts",
                params={"project_id": settings.project_id},
            )
            latest_changes = analysis_contracts.get("changes", [])
            lines.append(
                "Analyzed contract changes: "
                + (
                    "; ".join(
                        f"{change['path']}::{change['symbol']} ({change['kind']})"
                        for change in latest_changes[:5]
                    )
                    or "none detected in the latest analysis"
                )
            )
            if requested_paths:
                impact = api.request(
                    "POST",
                    "/analysis/blast-radius",
                    json=BlastRadiusRequest(
                        project_id=settings.project_id,
                        changed_paths=requested_paths,
                    ).model_dump(mode="json"),
                )
                lines.append(
                    "Static dependency impact: "
                    + (
                        "; ".join(
                            f"{item['path']} ({item['kind']}, depth {item['distance']})"
                            for item in impact["affected_files"][:8]
                        )
                        or "no analyzed dependents found"
                    )
                    + f"; snapshot={impact['snapshot_id'] or 'not analyzed'}"
                )
            return "\n".join(lines)

        return safe_tool(build_brief)

    @mcp.tool()
    def heartbeat(claim_id: str, lease_seconds: int | None = None) -> dict[str, Any]:
        """Explicitly renew this agent's active claim lease."""
        def renew():
            body = HeartbeatRequest(
                agent_id=agent_id,
                lease_seconds=(
                    settings.lease_seconds if lease_seconds is None else lease_seconds
                ),
            )
            return api.request(
                "POST",
                f"/claims/{claim_id}/heartbeat",
                json=body.model_dump(mode="json"),
            )

        return safe_tool(renew)

    @mcp.tool()
    def analyze_repository(exclusions: list[str] | None = None) -> dict[str, Any]:
        """Analyze the configured project checkout without executing its source files."""
        return safe_tool(
            lambda: api.request(
                "POST",
                "/analysis",
                json=AnalysisRequest(
                    project_id=settings.project_id,
                    exclusions=exclusions or [],
                ).model_dump(mode="json"),
            )
        )

    @mcp.tool()
    def get_dependencies(path: str) -> dict[str, Any]:
        """Read direct module imports and importers from the latest analysis."""
        return safe_tool(
            lambda: api.request(
                "GET",
                "/analysis/dependencies",
                params={"project_id": settings.project_id, "path": normalize_path(path)},
            )
        )

    @mcp.tool()
    def get_blast_radius(changed_paths: list[str], depth: int = 5) -> dict[str, Any]:
        """Calculate direct and transitive possible impact from changed paths."""
        def calculate():
            body = BlastRadiusRequest(
                project_id=settings.project_id,
                changed_paths=changed_paths,
                depth=depth,
            )
            return api.request(
                "POST",
                "/analysis/blast-radius",
                json=body.model_dump(mode="json"),
            )

        return safe_tool(calculate)

    @mcp.tool()
    def get_contract_changes() -> dict[str, Any]:
        """Read the latest static public-interface changes and snapshot history."""
        return safe_tool(
            lambda: api.request(
                "GET",
                "/analysis/contracts",
                params={"project_id": settings.project_id},
            )
        )

    return mcp, api, agent_id


def run() -> None:
    try:
        settings = load_config()
        mcp, api, _agent_id = create_server(settings)
    except (LedgerClientError, ValueError) as error:
        print(f"AgentVCS MCP startup failed: {error}", file=sys.stderr)
        raise SystemExit(2) from error
    try:
        mcp.run(transport="stdio")
    finally:
        api.close()


if __name__ == "__main__":
    run()
