export function setup({ api, makeItem, setStatus, date, refresh, eventCategory }) {
  let latestOverview;

  function updateCountdowns() {
    for (const element of document.querySelectorAll("[data-expiry]")) {
      const seconds = Math.ceil((Date.parse(element.dataset.expiry) - Date.now()) / 1000);
      element.textContent = seconds <= 0 ? "Awaiting ledger update" :
        Math.floor(seconds / 60) + "m " + seconds % 60 + "s left";
      element.classList.toggle("warning", seconds < 120);
    }
  }
  setInterval(updateCountdowns, 1000);
  setInterval(() => {
    if (latestOverview && !document.hidden) refresh().catch(error => setStatus(error.message));
  }, 60000);

  function renderBoard(overview) {
    document.querySelector("#pending-count").textContent = overview.pending_claims.length;
    document.querySelector("#agent-count").textContent = overview.active_agents;
    document.querySelector("#claim-count").textContent = overview.claims.length;
    document.querySelector("#coordination-status").textContent = overview.coordination_status.replace(/_/g, " ");
    document.querySelector("#analysis-count").textContent = overview.analysis
      ? `${overview.analysis.file_count} files`
      : "Not analyzed";
    document.querySelector("#analysis-time").textContent = overview.analysis
      ? `Updated ${date(overview.analysis.created_at)} · ${overview.analysis.breaking_change_count} breaking changes`
      : "Static cross-language analysis";
    const agents = document.querySelector("#agents");
    agents.replaceChildren();
    overview.agents.forEach((agent) => agents.append(makeItem(
      `${agent.label} · ${agent.tool}`,
      `${agent.human} · ID ${agent.id} · last heartbeat ${date(agent.last_seen)}`,
      [[agent.activity, agent.activity === "active" ? "" : "warning"]],
    )));
    if (!overview.agents.length) agents.append(makeItem("No registered agents", "Agent activity will appear here."));

    const claims = document.querySelector("#claims");
    claims.replaceChildren();
    const query = document.querySelector("#claim-search").value.trim().toLowerCase();
    const leases = [...overview.pending_claims, ...overview.claims];
    leases.forEach((claim) => {
      const owner = overview.agents.find((agent) => agent.id === claim.agent_id);
      if (![owner?.label, owner?.tool, claim.intent, ...claim.paths.map(p => p.path)].join(" ").toLowerCase().includes(query)) return;
      const item = makeItem(
        claim.paths.map((path) => path.path + " (" + path.mode + ")").join(", "),
        `${owner ? `${owner.label} (${owner.tool})` : claim.agent_id} · ${claim.intent} · lease expires ${date(claim.lease_expires_at)}`,
        [[claim.status, claim.status === "active" ? "" : "warning"]],
      );
      const remaining = document.createElement("span");
      remaining.className = "pill";
      remaining.dataset.expiry = claim.lease_expires_at;
      item.append(remaining);
      if (claim.status === "pending_approval" && overview.can_approve) {
        const approve = document.createElement("button");
        approve.textContent = "Approve claim";
        approve.onclick = async () => {
          if (!confirm("Approve this protected claim for " + (owner?.label || claim.agent_id) + "?")) return;
          approve.disabled = true;
          try {
            await api("/claims/" + encodeURIComponent(claim.id) + "/approve", { method: "POST" });
            await refresh();
            setStatus("Claim approved.");
          } catch (error) {
            setStatus(error.message);
            approve.disabled = false;
          }
        };
        item.append(approve);
      }
      claims.append(item);
    });
    updateCountdowns();
    if (leases.length && !claims.childElementCount) claims.append(makeItem("No matching claims"));
    if (!leases.length) claims.append(makeItem("No active claims", "The project has no current leases."));


    const recent = document.querySelector("#recent-events");
    recent.replaceChildren();
    for (const event of overview.events.slice(-4).reverse()) {
      const actor = overview.agents.find(a => a.id === event.agent_id)?.label || event.agent_id || "System";
      recent.append(makeItem(event.type, actor + " · " + date(event.ts), [["#" + event.seq, eventCategory(event) === "conflicts" ? "danger" : ""]]));
    }
    if (!recent.childElementCount) recent.append(makeItem("No events yet", "Register an agent using MCP & CLI setup to start tracking work."));
  }
  document.querySelector("#claim-search").addEventListener("input", () => renderBoard(latestOverview));

  return overview => {
    latestOverview = overview;
    return renderBoard(overview);
  };
}
