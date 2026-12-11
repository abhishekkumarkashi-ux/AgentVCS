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
  let latestCoordination = null;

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
    const riskAgentSelect = document.querySelector("#risk-agent-filter");
    const prevAgent = agentSelect.value;
    const prevRiskAgent = riskAgentSelect ? riskAgentSelect.value : "";
    agentSelect.replaceChildren();
    if (riskAgentSelect) riskAgentSelect.replaceChildren();
    const allOpt = document.createElement("option");
    allOpt.value = "";
    allOpt.textContent = "All agents";
    agentSelect.append(allOpt);
    if (riskAgentSelect) riskAgentSelect.append(allOpt.cloneNode(true));
    overview.agents.forEach((agent) => {
      const opt = document.createElement("option");
      opt.value = agent.id;
      opt.textContent = `${agent.label} (${agent.tool})`;
      agentSelect.append(opt);
      if (riskAgentSelect) riskAgentSelect.append(opt.cloneNode(true));
    });
    agentSelect.value = overview.agents.some((a) => a.id === prevAgent) ? prevAgent : "";
    if (riskAgentSelect) {
      riskAgentSelect.value = overview.agents.some((a) => a.id === prevRiskAgent) ? prevRiskAgent : "";
    }

    overview.events.forEach((event) => {
      lastEventId = Math.max(lastEventId, event.seq);
    });
    renderTimeline();

    const [contracts, apiConsumers, compat] = await Promise.all([
      api(`/analysis/contracts?project_id=${encodeURIComponent(projectId)}`),
      api(`/analysis/api-consumers?project_id=${encodeURIComponent(projectId)}`),
      api(`/analysis/contract-compatibility?project_id=${encodeURIComponent(projectId)}`),
    ]);
    const contractList = document.querySelector("#contracts");
    contractList.replaceChildren();
    contracts.changes.forEach((change) => contractList.append(makeItem(
      `${change.kind}: ${change.endpoint_id || change.symbol || change.path}`,
      `${change.source_file || change.path} · ${change.before !== undefined && change.after !== undefined ? `${JSON.stringify(change.before)} → ${JSON.stringify(change.after)}` : "public interface changed"}`,
      [[change.breaking ? "potentially breaking" : "additive", change.breaking ? "danger" : ""]],
    )));
    if (!contracts.changes.length) contractList.append(makeItem("No detected changes", "Analyze the repository to compare against the previous snapshot."));

    const consumerList = document.querySelector("#api-consumers");
    if (consumerList) {
      consumerList.replaceChildren();
      apiConsumers.endpoints.forEach((ep) => {
        const consumerDesc = ep.consumers.length
          ? ep.consumers.map((c) => `${c.path} [${c.language || "js"}, conf ${c.confidence}]`).join(", ")
          : "no static frontend consumers detected";
        const providerDesc = ep.providers.length
          ? ep.providers.map((p) => p.path).join(", ")
          : "OpenAPI definition only";
        const ownerTags = ep.active_claims.map((claim) => [`claimed: ${claim.label} (${claim.tool})`, "warning"]);
        consumerList.append(makeItem(
          ep.endpoint_id,
          `Backend: ${providerDesc} · Consumers: ${consumerDesc} · Impacted tests: ${ep.affected_tests.length}`,
          [[`${ep.consumers.length} consumer(s)`, ep.consumers.length ? "" : "warning"], ...ownerTags],
        ));
      });
      if (!apiConsumers.endpoints.length) {
        consumerList.append(makeItem("No API endpoints mapped", "Analyze a repository with FastAPI routes or OpenAPI specs."));
      }
    }

    const compatList = document.querySelector("#contract-compatibility");
    if (compatList) {
      compatList.replaceChildren();
      compat.changes.forEach((change) => {
        const consumerPaths = change.api_consumers.flatMap((ep) => (ep.consumers || []).map((c) => c.path));
        const why = consumerPaths.length
          ? `Impacts ${consumerPaths.join(", ")}`
          : `${change.affected_files.length} downstream file(s)`;
        compatList.append(makeItem(
          `${change.endpoint_id || change.symbol || change.path} (${change.kind})`,
          `${why} · ${change.affected_tests.length} test(s) affected`,
          [[change.breaking ? "breaking" : "compatible", change.breaking ? "danger" : ""]],
        ));
      });
      compat.affected_claims.forEach((owner) => compatList.append(makeItem(
        `Claim holder affected: ${owner.label} (${owner.tool})`,
        `Holds ${owner.claim_path} · affected by ${owner.affected_paths.join(", ")}`,
        [["notify owner", "warning"]],
      )));
      if (!compat.changes.length && !compat.affected_claims.length) {
        compatList.append(makeItem("No compatibility alerts", "Detected API contracts are consistent with the previous snapshot."));
      }
    }

    await renderGraph();
    await renderIntelligence();
  }

  function renderCoordinationRisks() {
    if (!latestCoordination) return;
    const riskList = document.querySelector("#coordination-risks");
    const agentFilter = document.querySelector("#risk-agent-filter")?.value || "";
    const severityFilter = document.querySelector("#risk-severity-filter")?.value || "";
    const filtered = latestCoordination.risks.filter((risk) => {
      if (agentFilter && !(risk.affected_agents || []).includes(agentFilter)) return false;
      if (severityFilter && risk.severity !== severityFilter) return false;
      return true;
    });
    const breakdown = latestCoordination.risk_breakdown || {};
    const hardSet = new Set((breakdown.hard_ownership_conflicts || []).map((r) => `${r.risk_type}:${(r.affected_resources || []).join(",")}`));
    const contractSet = new Set((breakdown.contract_compatibility_risks || []).map((r) => `${r.risk_type}:${(r.affected_resources || []).join(",")}`));
    riskList.replaceChildren();
    filtered.forEach((risk) => {
      const key = `${risk.risk_type}:${(risk.affected_resources || []).join(",")}`;
      const category = hardSet.has(key) ? "hard conflict" : (contractSet.has(key) ? "contract" : "advisory");
      const evidenceNote = (risk.evidence || []).map((ev) => ev.kind || "evidence").join(", ");
      riskList.append(makeItem(
        risk.risk_type.replace(/_/g, " "),
        `${risk.affected_resources.join(", ")} · Why: ${evidenceNote || "dependency overlap"} · ${risk.recommended_mitigation}`,
        [
          [risk.severity, risk.severity === "high" || risk.severity === "critical" ? "danger" : "warning"],
          [category, category === "hard conflict" ? "danger" : ""],
        ],
      ));
    });
    if (!filtered.length) {
      riskList.append(makeItem("No matching coordination risks", "No current claim or dependency risks match the active filters."));
    }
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

    latestCoordination = coordination;
    renderCoordinationRisks();
  }

  async function renderGraph() {
    const langFilter = document.querySelector("#graph-language-filter")?.value || "";
    const depFilter = document.querySelector("#graph-dependency-filter")?.value || "";
    const params = new URLSearchParams({ project_id: projectId, limit: "200" });
    if (langFilter) params.set("language", langFilter);
    if (depFilter) params.set("dependency_type", depFilter);
    const result = await api(`/analysis/graph?${params.toString()}`);
    const host = document.querySelector("#graph");
    const graphWarning = document.querySelector("#graph-warning");
    const graphSummary = document.querySelector("#graph-summary");
    if (graphSummary) {
      const langs = Object.entries(result.languages || {}).map(([k, v]) => `${k}: ${v}`).join(", ") || "none";
      const unresolvedCount = (result.unresolved || []).length;
      graphSummary.textContent = `Nodes by language: ${langs} · ${result.total_edges ?? result.edges.length} edge(s) · ${unresolvedCount} unresolved reference(s).`;
    }
    graphWarning.hidden = !result.truncated;
    graphWarning.textContent = result.truncated
      ? "Graph size or filter page limit reached; some nodes or edges are omitted. Consult the API's truncated flag."
      : "";
    host.replaceChildren();
    const visibleNodes = result.nodes.filter((node) => node.kind === "file" || node.kind === "endpoint").slice(0, 60);
    if (!visibleNodes.length) {
      host.append(makeItem("No matching dependency nodes", "Run repository analysis or clear graph filters to populate it."));
      return;
    }
    const width = Math.max(650, visibleNodes.length * 125);
    const height = 220;
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.setAttribute("width", width);
    svg.setAttribute("height", height);
    const positions = new Map(visibleNodes.map((node, index) => [
      node.id,
      {
        x: 45 + index * 115,
        y: index % 2 ? 145 : 65,
        label: node.kind === "endpoint"
          ? `[API] ${node.endpoint_id || node.path}`
          : `[${node.language || "py"}] ${node.path}`,
      },
    ]));
    const allowedEdges = new Set([
      "import",
      "from_import",
      "type_import",
      "re_export",
      "require",
      "component_usage",
      "consumes_endpoint",
      "implements_endpoint",
      "uses_schema",
    ]);
    result.edges
      .filter((edge) => allowedEdges.has(edge.type))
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
  ["#graph-language-filter", "#graph-dependency-filter"].forEach((selector) => {
    const el = document.querySelector(selector);
    if (el) {
      el.addEventListener("change", () => {
        renderGraph().catch((error) => setStatus(error.message));
      });
    }
  });
  ["#risk-agent-filter", "#risk-severity-filter"].forEach((selector) => {
    const el = document.querySelector(selector);
    if (el) el.addEventListener("change", renderCoordinationRisks);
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
