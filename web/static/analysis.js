export function setup({ api, makeItem, setStatus, date, refresh }) {
  let projectId;

  async function renderAnalysis(overview) {
    const inbox = document.querySelector("#inbox");
    inbox.replaceChildren();
    overview.inbox.forEach((notice) => inbox.append(makeItem(
      notice.kind,
      `${date(notice.created_at)} · ${JSON.stringify(notice.payload)}`,
      [[notice.read_at ? "read" : "unread", notice.read_at ? "" : "warning"]],
    )));
    if (!overview.inbox.length) inbox.append(makeItem("Inbox clear", "No notices are addressed to you."));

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
  ["#graph-language-filter", "#graph-dependency-filter"].forEach((selector) => {
    const el = document.querySelector(selector);
    if (el) {
      el.addEventListener("change", () => {
        renderGraph().catch((error) => setStatus(error.message));
      });
    }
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

  return overview => {
    projectId = overview.project.id;
    return renderAnalysis(overview);
  };
}
