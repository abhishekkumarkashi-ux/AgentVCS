export function setup({ api, setStatus, date, refresh, eventCategory }) {
  let projectId;
  let latestOverview;

  const renderTimeline = () => {
    if (!latestOverview) return;
    const events = document.querySelector("#events");
    const agentFilter = document.querySelector("#timeline-agent-filter").value;
    const categoryFilter = document.querySelector("#timeline-category-filter").value;
    const order = document.querySelector("#timeline-order").value;
    const agentLookup = new Map(latestOverview.agents.map((agent) => [agent.id, `${agent.label} (${agent.tool})`]));

    const scrubber = document.querySelector("#scrubber");
    const selected = document.querySelector("#replay-event-id").value;
    const index = latestOverview.events.findIndex(event => String(event.seq) === selected);
    scrubber.max = Math.max(0, latestOverview.events.length - 1);
    scrubber.disabled = !latestOverview.events.length;
    scrubber.value = index < 0 ? scrubber.max : index;
    const query = document.querySelector("#event-search").value.trim().toLowerCase();
    const filtered = latestOverview.events.filter((event) => {
      if (![event.type, event.seq, agentLookup.get(event.agent_id), JSON.stringify(event.payload)].join(" ").toLowerCase().includes(query)) return false;
      if (agentFilter && event.agent_id !== agentFilter) return false;
      if (categoryFilter && eventCategory(event) !== categoryFilter) return false;
      return true;
    });
    const ordered = [...filtered].sort((a, b) => (order === "desc" ? b.seq - a.seq : a.seq - b.seq));
    const contestedCount = latestOverview.events.filter((event) => eventCategory(event) === "conflicts").length;
    const summaryEl = document.querySelector("#timeline-summary");
    if (summaryEl) {
      summaryEl.textContent = `Showing ${ordered.length} of ${latestOverview.events.length} event(s) · ${contestedCount} contested/failure event(s).`;
    }

    events.replaceChildren();
    ordered.forEach((event) => {
      const row = document.createElement("li");
      const label = document.createElement("strong");
      label.textContent = `#${event.seq} ${event.type}`;
      const actor = event.agent_id ? (agentLookup.get(event.agent_id) || event.agent_id) : "system";
      row.append(label, document.createTextNode(` · ${actor} · ${date(event.ts)} · ${JSON.stringify(event.payload)}`));
      events.append(row);
    });
    if (!ordered.length) {
      const empty = document.createElement("li");
      empty.textContent = "No events match the selected agent/category filter.";
      events.append(empty);
    }
  };
  document.querySelector("#event-search").addEventListener("input", renderTimeline);
  document.querySelector("#scrubber").addEventListener("input", event => {
    document.querySelector("#replay-event-id").value = latestOverview.events[event.target.value].seq;
  });
  document.querySelector("#refresh-button").addEventListener("click", () => {
    refresh().then(() => setStatus("Dashboard refreshed.")).catch((error) => setStatus(error.message));
  });
  ["#timeline-agent-filter", "#timeline-category-filter", "#timeline-order"].forEach((selector) => {
    const el = document.querySelector(selector);
    if (el) el.addEventListener("change", renderTimeline);
  });
  document.querySelector("#reliability-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const agentId = document.querySelector("#reliability-agent").value.trim();
    const period = Number(document.querySelector("#reliability-period").value);
    try {
      const result = await api(
        `/intelligence/agents/${encodeURIComponent(agentId)}/reliability?project_id=${encodeURIComponent(projectId)}&period_days=${period}`,
      );
      const score = result.score === null ? "No scored evidence" : `${result.score}/100`;
      document.querySelector("#reliability-results").textContent = JSON.stringify({
        score,
        confidence: result.confidence,
        observations: result.observations,
        positive_evidence: result.positive_evidence,
        negative_evidence: result.negative_evidence,
        neutral_evidence: result.neutral_evidence,
        formula: result.formula,
        truncated: result.truncated,
      }, null, 2);
    } catch (error) {
      document.querySelector("#reliability-results").textContent = error.message;
    }
  });
  document.querySelector("#replay-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const body = { project_id: projectId, limit: 200 };
    const throughEventId = document.querySelector("#replay-event-id").value;
    if (throughEventId) body.through_event_id = Number(throughEventId);
    try {
      const replay = await api("/intelligence/replay", {
        method: "POST",
        body: JSON.stringify(body),
      });
      document.querySelector("#replay-results").textContent = JSON.stringify({
        through_event_id: replay.state.through_event_id,
        historical: replay.state.historical,
        incomplete: replay.state.incomplete,
        warnings: replay.warnings,
        state: replay.state,
      }, null, 2);
    } catch (error) {
      document.querySelector("#replay-results").textContent = error.message;
    }
  });

  return overview => {
    projectId = overview.project.id;
    latestOverview = overview;
    return renderTimeline();
  };
}
