from concurrent.futures import ThreadPoolExecutor

from server.models.schemas import AgentCreate, ClaimCreate, ClaimResultStatus


def test_simultaneous_exclusive_claims_have_exactly_one_winner(ledger):
    agents = [
        (ledger["agent_one"], ledger["human_one"]),
        (ledger["agent_two"], ledger["human_two"]),
    ]
    for index in range(14):
        human, _token = ledger["service"].create_human(f"Worker {index}")
        ledger["service"].add_project_member(
            ledger["project"].id,
            human["id"],
            ledger["admin"]["id"],
        )
        agent = ledger["service"].register_agent(
            AgentCreate(
                project_id=ledger["project"].id,
                tool="custom",
                label=f"worker-{index}",
            ),
            human["id"],
        )
        agents.append((agent, human))

    def attempt(item):
        index, (agent, human) = item
        request = ClaimCreate(
            project_id=ledger["project"].id,
            agent_id=agent.id,
            paths=["src/shared.py"],
            intent=f"worker {index}",
            mode="exclusive",
        )
        return ledger["service"].claim(request, human["id"])

    with ThreadPoolExecutor(max_workers=len(agents)) as executor:
        results = list(executor.map(attempt, enumerate(agents)))

    granted = [result for result in results if result.status == ClaimResultStatus.GRANTED]
    contested = [result for result in results if result.status == ClaimResultStatus.CONTESTED]
    active_claims = ledger["service"].list_claims(
        ledger["project"].id,
        human_id=ledger["admin"]["id"],
    ).claims
    assert len(granted) == 1
    assert len(contested) == len(agents) - 1
    assert len(active_claims) == 1
