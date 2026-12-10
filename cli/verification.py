"""Claim and protected-path verification for target Git repositories."""

from typing import Any

from cli.git_config import GitSettings
from server.integrations.git import ChangedFile, GitRepository
from server.services.paths import normalize_path, paths_overlap, policy_matches


def verify_repository(
    repository: GitRepository,
    settings: GitSettings,
    client: Any,
    *,
    mode: str = "all",
    base: str | None = None,
    head: str | None = None,
    claim_branch: str | None = None,
) -> dict[str, Any]:
    changes = repository.changed_files(mode, base=base, head=head)
    branch = claim_branch or repository.branch
    agent = client.request(
        "POST",
        "/agents/session",
        json={
            "project_id": settings.project_id,
            "tool": settings.tool,
            "label": settings.label,
        },
    )
    ledger = client.request(
        "GET",
        "/ledger",
        params={"project_id": settings.project_id, "agent_id": agent["id"]},
    )
    policies = client.request(
        "GET",
        f"/projects/{settings.project_id}/protected-paths",
    )["protected_paths"]
    agents = {record["id"]: record for record in ledger["agents"]}
    claims = ledger["claims"]

    files: list[dict[str, Any]] = []
    warnings: list[dict[str, str]] = []
    violations: list[dict[str, str]] = []
    for change in changes:
        path_results = [
            _verify_path(
                path,
                branch,
                agent["id"],
                claims,
                agents,
                policies,
                settings.require_claim,
            )
            for path in change.checked_paths
        ]
        files.append(
            {
                "status": change.status,
                "path": change.path,
                "previous_path": change.previous_path,
                "checks": path_results,
            }
        )
        for result in path_results:
            if result["result"] == "warning":
                warnings.append(result)
            elif result["result"] == "violation":
                violations.append(result)

    report = {
        "ok": not violations,
        "repository": str(repository.root),
        "branch": branch,
        "project_id": settings.project_id,
        "agent": {
            "id": agent["id"],
            "tool": agent["tool"],
            "label": agent["label"],
        },
        "mode": "revision-range" if base is not None else mode,
        "base": base,
        "head": head,
        "changed_files": files,
        "warnings": warnings,
        "violations": violations,
    }
    if files:
        client.request(
            "POST",
            "/intelligence/verification",
            json={
                "project_id": settings.project_id,
                "agent_id": agent["id"],
                "passed": report["ok"],
                "branch": branch,
                "mode": report["mode"],
                "changed_file_count": len(files),
                "violation_count": len(violations),
            },
        )
    return report


def _verify_path(
    path: str,
    branch: str | None,
    current_agent_id: str,
    claims: list[dict[str, Any]],
    agents: dict[str, dict[str, Any]],
    policies: list[str],
    require_claim: bool,
) -> dict[str, str]:
    path = normalize_path(path)
    protected = any(policy_matches(pattern, path) for pattern in policies)
    own_claims = [
        claim
        for claim in claims
        if claim["agent_id"] == current_agent_id
        and claim.get("status") == "active"
        and _branch_matches(claim.get("branch"), branch)
        and any(paths_overlap(path, claimed_path["path"]) for claimed_path in claim["paths"])
    ]
    other_exclusive = [
        (claim, claimed_path)
        for claim in claims
        if claim["agent_id"] != current_agent_id
        and claim.get("status") == "active"
        for claimed_path in claim["paths"]
        if claimed_path["mode"] == "exclusive"
        and paths_overlap(path, claimed_path["path"])
    ]
    if other_exclusive:
        claim, _claimed_path = other_exclusive[0]
        owner = agents.get(claim["agent_id"], {})
        return {
            "path": path,
            "result": "violation",
            "reason": (
                f"held by {owner.get('human', claim['agent_id'])} "
                f"({owner.get('tool', 'unknown')}/{owner.get('label', 'unknown')})"
            ),
        }
    if protected and not own_claims:
        return {"path": path, "result": "violation", "reason": "protected path lacks an approved own claim"}
    if own_claims:
        return {"path": path, "result": "allowed", "reason": "covered by the authenticated agent's active claim"}
    if require_claim:
        return {"path": path, "result": "violation", "reason": "no active claim covers this path"}
    return {"path": path, "result": "warning", "reason": "undeclared edit; no active claim covers this path"}


def _branch_matches(claim_branch: str | None, current_branch: str | None) -> bool:
    return claim_branch is None or current_branch is None or claim_branch == current_branch


def change_to_dict(change: ChangedFile) -> dict[str, str | None]:
    return {
        "status": change.status,
        "path": change.path,
        "previous_path": change.previous_path,
    }
