(() => {
  const form = document.querySelector("#connect-form");
  const status = document.querySelector("#status");
  const workspace = document.querySelector("#workspace");
  const connection = document.querySelector("#connection");
  let token = "";
  let projectId = "";
  let streamController = null;
  let lastEventId = 0;
  let latestOverview = null;

  const eventCategory = (event) => {
    const type = String(event.type || "");
    if (type.includes("contested") || type.includes("stale") || type.includes("fail")) return "conflicts";
    if (type.includes("verification") && event.payload && event.payload.outcome && event.payload.outcome !== "passed") return "conflicts";
    if (type.startsWith("claim.")) return "claims";
    if (type.startsWith("contract.") || type.startsWith("notice.")) return "contracts";
    if (type.startsWith("decision.") || type.startsWith("verification.")) return "decisions";
    return "other";
  };

  const renderTimeline = () => {
    if (!latestOverview) return;
    const events = document.querySelector("#events");
    const agentFilter = document.querySelector("#timeline-agent-filter").value;
    const categoryFilter = document.querySelector("#timeline-category-filter").value;
    const order = document.querySelector("#timeline-order").value;
    const agentLookup = new Map(latestOverview.agents.map((agent) => [agent.id, `${agent.label} (${agent.tool})`]));

    const filtered = latestOverview.events.filter((event) => {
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

  const setStatus = (message) => { status.textContent = message; };
  const makeItem = (title, detail, tags = []) => {
    const item = document.createElement("article");
    item.className = "item";
    const heading = document.createElement("strong");
    heading.textContent = title;
    item.append(heading);
    if (detail) {
      const description = document.createElement("small");
      description.textContent = detail;
      item.append(description);
    }
    for (const [label, kind] of tags) {
      const tag = document.createElement("span");
      tag.className = `pill ${kind || ""}`;
      tag.textContent = label;
      item.append(tag);
    }
    return item;
  };
  const date = (value) => value ? new Date(value).toLocaleString() : "not recorded";

  async function api(path, options = {}) {
    const response = await fetch(path, {
      ...options,
      headers: {
        Authorization: `Bearer ${token}`,
        ...(options.body ? { "Content-Type": "application/json" } : {}),
        ...(options.headers || {}),
      },
    });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.detail || `Request failed (${response.status})`);
    }
    return response.json();
  }

  async function refresh() {
    const overview = await api(`/dashboard/overview?project_id=${encodeURIComponent(projectId)}`);
    document.querySelector("#project-name").textContent = overview.project.name;
    document.querySelector("#repo-name").textContent = overview.project.repo_url || projectId;
    document.querySelector("#agent-count").textContent = overview.active_agents;
    document.querySelector("#claim-count").textContent = overview.claims.length;
    document.querySelector("#coordination-status").textContent = overview.coordination_status.replace(/_/g, " ");
    document.querySelector("#analysis-count").textContent = overview.analysis
      ? `${overview.analysis.file_count} files`
      : "Not analyzed";
    document.querySelector("#analysis-time").textContent = overview.analysis
      ? `Updated ${date(overview.analysis.created_at)} · ${overview.analysis.breaking_change_count} breaking changes`
      : "Static Python analysis";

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
    overview.claims.forEach((claim) => {
      const owner = overview.agents.find((agent) => agent.id === claim.agent_id);
      claims.append(makeItem(
        claim.paths.map((path) => path.path).join(", "),
        `${owner ? `${owner.label} (${owner.tool})` : claim.agent_id} · ${claim.intent} · lease expires ${date(claim.lease_expires_at)}`,
        [[claim.status, claim.status === "active" ? "" : "warning"]],
      ));
    });
    if (!overview.claims.length) claims.append(makeItem("No active claims", "The project has no current leases."));

    const inbox = document.querySelector("#inbox");
    inbox.replaceChildren();
    overview.inbox.forEach((notice) => inbox.append(makeItem(
      notice.kind,
      `${date(notice.created_at)} · ${JSON.stringify(notice.payload)}`,
      [[notice.read_at ? "read" : "unread", notice.read_at ? "" : "warning"]],
    )));
    if (!overview.inbox.length) inbox.append(makeItem("Inbox clear", "No notices are addressed to you."));

    latestOverview = overview;
    const agentSelect = document.querySelector("#timeline-agent-filter");
    const prevAgent = agentSelect.value;
    agentSelect.replaceChildren();
    const allOpt = document.createElement("option");
    allOpt.value = "";
    allOpt.textContent = "All agents";
    agentSelect.append(allOpt);
    overview.agents.forEach((agent) => {
      const opt = document.createElement("option");
      opt.value = agent.id;
      opt.textContent = `${agent.label} (${agent.tool})`;
      agentSelect.append(opt);
    });
    agentSelect.value = overview.agents.some((a) => a.id === prevAgent) ? prevAgent : "";

    overview.events.forEach((event) => {
      lastEventId = Math.max(lastEventId, event.seq);
    });
    renderTimeline();

    const contracts = await api(`/analysis/contracts?project_id=${encodeURIComponent(projectId)}`);
    const contractList = document.querySelector("#contracts");
    contractList.replaceChildren();
    contracts.changes.forEach((change) => contractList.append(makeItem(
      `${change.kind}: ${change.symbol}`,
      `${change.path} · ${change.before && change.after ? `${JSON.stringify(change.before)} → ${JSON.stringify(change.after)}` : "public interface changed"}`,
      [[change.breaking ? "potentially breaking" : "additive", change.breaking ? "danger" : ""]],
    )));
    if (!contracts.changes.length) contractList.append(makeItem("No detected changes", "Analyze the repository to compare against the previous snapshot."));

    await renderGraph();
    await renderIntelligence();
  }

  async function renderIntelligence() {
    const projectQuery = `project_id=${encodeURIComponent(projectId)}`;
    const [forecasts, coordination] = await Promise.all([
      api(`/intelligence/merge-forecasts?${projectQuery}&limit=10`),
      api(`/intelligence/coordination-risks?${projectQuery}`),
    ]);

    const forecastList = document.querySelector("#forecasts");
    forecastList.replaceChildren();
    forecasts.forEach((forecast) => forecastList.append(makeItem(
      `${forecast.source_branch} → ${forecast.target_branch}`,
      `${forecast.status} · ${forecast.confidence} confidence · ${forecast.conflicting_files.length} Git conflict(s) · ${date(forecast.created_at)}`,
      [[forecast.risk_level, forecast.risk_level === "high" || forecast.risk_level === "critical" ? "danger" : ""]],
    )));
    if (!forecasts.length) {
      forecastList.append(makeItem("No merge forecasts", "Forecast a branch pair to record its current evidence."));
    }

    const riskList = document.querySelector("#coordination-risks");
    riskList.replaceChildren();
    coordination.risks.forEach((risk) => riskList.append(makeItem(
      risk.risk_type.replace(/_/g, " "),
      `${risk.affected_resources.join(", ")} · ${risk.recommended_mitigation}`,
      [[risk.severity, risk.severity === "high" || risk.severity === "critical" ? "danger" : "warning"]],
    )));
    if (!coordination.risks.length) {
      riskList.append(makeItem("No active coordination risks", "No current claim or dependency risks were identified."));
    }
  }

  async function renderGraph() {
    const result = await api(`/analysis/graph?project_id=${encodeURIComponent(projectId)}`);
    const host = document.querySelector("#graph");
    const graphWarning = document.querySelector("#graph-warning");
    graphWarning.hidden = !result.truncated;
    graphWarning.textContent = result.truncated
      ? "Graph size limit reached; some nodes or edges are omitted. Consult the API's truncated flag."
      : "";
    host.replaceChildren();
    const files = result.nodes.filter((node) => node.kind === "file").slice(0, 60);
    if (!files.length) {
      host.append(makeItem("No dependency graph yet", "Run repository analysis to populate it."));
      return;
    }
    const width = Math.max(650, files.length * 115);
    const height = 220;
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.setAttribute("width", width);
    svg.setAttribute("height", height);
    const positions = new Map(files.map((file, index) => [
      file.id,
      { x: 45 + index * 105, y: index % 2 ? 145 : 65, label: file.path },
    ]));
    result.edges
      .filter((edge) => edge.type === "import" || edge.type === "from_import")
      .forEach((edge) => {
        const source = positions.get(edge.source);
        const target = positions.get(edge.target);
        if (!source || !target) return;
        const line = document.createElementNS(svg.namespaceURI, "line");
        line.setAttribute("x1", source.x);
        line.setAttribute("y1", source.y);
        line.setAttribute("x2", target.x);
        line.setAttribute("y2", target.y);
        svg.append(line);
      });
    positions.forEach((position) => {
      const circle = document.createElementNS(svg.namespaceURI, "circle");
      circle.setAttribute("cx", position.x);
      circle.setAttribute("cy", position.y);
      circle.setAttribute("r", "7");
      svg.append(circle);
      const label = document.createElementNS(svg.namespaceURI, "text");
      label.setAttribute("x", position.x + 10);
      label.setAttribute("y", position.y + 4);
      label.textContent = position.label;
      svg.append(label);
    });
    host.append(svg);
  }

  async function connectStream() {
    if (streamController) streamController.abort();
    streamController = new AbortController();
    const signal = streamController.signal;
    while (!signal.aborted) {
      try {
        const response = await fetch(`/stream?project_id=${encodeURIComponent(projectId)}`, {
          headers: { Authorization: `Bearer ${token}`, "Last-Event-ID": String(lastEventId) },
          signal,
        });
        if (response.status === 401 || response.status === 403) {
          connection.textContent = "Access denied";
          connection.classList.remove("connected");
          return;
        }
        if (!response.ok || !response.body) throw new Error(`Stream failed (${response.status})`);
        connection.textContent = "Live updates connected";
        connection.classList.add("connected");
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        while (!signal.aborted) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          let boundary;
          while ((boundary = buffer.indexOf("\n\n")) >= 0) {
            const block = buffer.slice(0, boundary);
            buffer = buffer.slice(boundary + 2);
            const id = block.match(/^id: (\d+)$/m);
            if (id) lastEventId = Math.max(lastEventId, Number(id[1]));
            if (block.includes("\ndata: ")) {
              refresh().catch((error) => setStatus(error.message));
            }
          }
        }
        if (!signal.aborted) connection.textContent = "Reconnecting…";
      } catch (error) {
        if (signal.aborted) return;
        connection.textContent = "Live stream unavailable · reconnecting";
      }
      await new Promise((resolve) => setTimeout(resolve, 1800));
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    token = document.querySelector("#token").value;
    projectId = document.querySelector("#project-id").value.trim();
    setStatus("Authenticating and loading project data…");
    try {
      await refresh();
      workspace.hidden = false;
      document.querySelector("#token").value = "";
      setStatus("Connected. The dashboard remains available if live updates disconnect.");
      connectStream();
    } catch (error) {
      workspace.hidden = true;
      connection.textContent = "Not connected";
      setStatus(error.message);
    }
  });

  document.querySelector("#refresh-button").addEventListener("click", () => {
    refresh().then(() => setStatus("Dashboard refreshed.")).catch((error) => setStatus(error.message));
  });
  ["#timeline-agent-filter", "#timeline-category-filter", "#timeline-order"].forEach((selector) => {
    const el = document.querySelector(selector);
    if (el) el.addEventListener("change", renderTimeline);
  });
  document.querySelector("#analyze-button").addEventListener("click", async () => {
    setStatus("Analyzing the configured checkout…");
    try {
      const run = await api("/analysis", {
        method: "POST",
        body: JSON.stringify({ project_id: projectId }),
      });
      await refresh();
      setStatus(
        run.warnings.length
          ? `Analysis complete with ${run.warnings.length} file warning(s): ${run.warnings.map((warning) => `${warning.path} (${warning.kind})`).join(", ")}`
          : "Repository analysis complete.",
      );
    } catch (error) {
      setStatus(error.message);
    }
  });
  document.querySelector("#dependencies-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      const path = document.querySelector("#dependency-path").value;
      const result = await api(`/analysis/dependencies?project_id=${encodeURIComponent(projectId)}&path=${encodeURIComponent(path)}`);
      document.querySelector("#dependency-results").textContent = JSON.stringify(result, null, 2);
    } catch (error) {
      document.querySelector("#dependency-results").textContent = error.message;
    }
  });
  document.querySelector("#blast-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      const changed_paths = document.querySelector("#changed-paths").value.split(/\r?\n/).map((path) => path.trim()).filter(Boolean);
      const depth = Number(document.querySelector("#blast-depth").value);
      const result = await api("/analysis/blast-radius", {
        method: "POST",
        body: JSON.stringify({ project_id: projectId, changed_paths, depth }),
      });
      document.querySelector("#blast-results").textContent = JSON.stringify(result, null, 2);
    } catch (error) {
      document.querySelector("#blast-results").textContent = error.message;
    }
  });
  document.querySelector("#forecast-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    setStatus("Calculating a read-only merge forecast…");
    try {
      const body = {
        project_id: projectId,
        source_branch: document.querySelector("#forecast-source").value.trim(),
      };
      const target = document.querySelector("#forecast-target").value.trim();
      if (target) body.target_branch = target;
      const forecast = await api("/intelligence/merge-forecasts", {
        method: "POST",
        body: JSON.stringify(body),
      });
      await refresh();
      setStatus(`Forecast complete: ${forecast.risk_level} risk (${forecast.confidence} confidence).`);
    } catch (error) {
      setStatus(error.message);
    }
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
})();
