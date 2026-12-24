export function setup({ api, makeItem, setStatus, date, refresh }) {
  let projectId;

  let latestCoordination = null;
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

    renderMatrix(forecasts);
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
  function renderMatrix(forecasts) {
    const container = document.querySelector("#forecast-matrix");
    container.replaceChildren();
    if (!forecasts.length) {
      container.textContent = "Run a forecast to start comparing branches.";
      return;
    }
    const branches = [...new Set(forecasts.flatMap(f => [f.source_branch, f.target_branch]))];
    const table = document.createElement("table");
    const header = table.createTHead().insertRow();
    for (const name of ["From / To", ...branches]) {
      const th = document.createElement("th");
      th.textContent = name;
      th.scope = "col";
      header.append(th);
    }
    const body = table.createTBody();
    for (const source of branches) {
      const row = body.insertRow();
      const th = document.createElement("th");
      th.scope = "row";
      th.textContent = source;
      row.append(th);
      for (const target of branches) {
        const cell = row.insertCell();
        if (source === target) {
          cell.textContent = "—";
          continue;
        }
        const result = forecasts.find(f => f.source_branch === source && f.target_branch === target);
        const button = document.createElement("button");
        const count = result?.conflicting_files.length;
        button.textContent = !result ? "Check" : result.status !== "complete" ? "Unknown" :
          count ? count + " conflict(s)" : result.risk_level + " risk";
        button.className = !result || result.status !== "complete" ? "ghost" :
          count || ["critical", "high"].includes(result.risk_level) ? "danger" :
          result.risk_level === "low" ? "low" : "warning";
        button.title = source + " → " + target + (result ? " · " + date(result.created_at) : " · No recent forecast");
        button.onclick = () => {
          document.querySelector("#forecast-source").value = source;
          document.querySelector("#forecast-target").value = target;
          document.querySelector("#forecast-form button").focus();
        };
        cell.append(button);
      }
    }
    container.append(table);
  }
  ["#risk-agent-filter", "#risk-severity-filter"].forEach((selector) => {
    const el = document.querySelector(selector);
    if (el) el.addEventListener("change", renderCoordinationRisks);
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

  return overview => {
    projectId = overview.project.id;
    return renderIntelligence();
  };
}
