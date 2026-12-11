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
  let latestOrchestration = null;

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
    await renderOrchestration();
  }

  function taskMatchesLang(task, lang) {
    if (!lang) return true;
    const files = task.relevant_files || [];
    if (lang === "python") return files.some((p) => p.endsWith(".py")) || (task.required_capabilities || []).includes("python_backend");
    if (lang === "javascript") return files.some((p) => /\.(?:js|jsx|mjs|cjs)$/i.test(p));
    if (lang === "typescript") return files.some((p) => /\.(?:ts|tsx)$/i.test(p)) || (task.required_capabilities || []).includes("js_ts");
    return true;
  }

  function renderOrchestrationTasks() {
    if (!latestOrchestration) return;
    const { plans, capabilities, recovery, risks, approvals, recommendation, validationByTask } = latestOrchestration;
    const agentFilter = document.querySelector("#orch-agent-filter")?.value || "";
    const statusFilter = document.querySelector("#orch-status-filter")?.value || "";
    const priorityFilter = document.querySelector("#orch-priority-filter")?.value || "";
    const riskFilter = document.querySelector("#orch-risk-filter")?.value || "";
    const langFilter = document.querySelector("#orch-language-filter")?.value || "";

    const orchAgentSelect = document.querySelector("#orch-agent-filter");
    if (orchAgentSelect) {
      const prevOrchAgent = orchAgentSelect.value;
      orchAgentSelect.replaceChildren();
      const defOpt = document.createElement("option");
      defOpt.value = "";
      defOpt.textContent = "All agents";
      orchAgentSelect.append(defOpt);
      capabilities.forEach((cap) => {
        const opt = document.createElement("option");
        opt.value = cap.agent_id;
        opt.textContent = `${cap.label} (${cap.tool})`;
        orchAgentSelect.append(opt);
      });
      orchAgentSelect.value = capabilities.some((c) => c.agent_id === prevOrchAgent) ? prevOrchAgent : "";
    }

    const planList = document.querySelector("#orchestration-plans");
    const taskList = document.querySelector("#orchestration-tasks");
    const dagHost = document.querySelector("#orchestration-dag");
    const planSummary = document.querySelector("#orch-plan-summary");
    planList.replaceChildren();
    taskList.replaceChildren();
    dagHost.replaceChildren();

    const capabilityLabelById = new Map(capabilities.map((cap) => [cap.agent_id, `${cap.label} (${cap.tool})`]));

    plans.slice(0, 5).forEach((plan) => {
      const card = makeItem(
        plan.title,
        `Status: ${plan.status} · ${(plan.tasks || []).length} tasks · ${(plan.waves || []).length} wave(s) · created ${date(plan.created_at)}`,
        [[plan.status, plan.status === "active" ? "" : "warning"]],
      );
      if (plan.status === "pending_approval" || plan.status === "approved") {
        const actBtn = document.createElement("button");
        actBtn.type = "button";
        actBtn.className = "secondary";
        actBtn.textContent = "Activate plan";
        actBtn.addEventListener("click", async () => {
          try {
            await api(`/orchestration/plans/${encodeURIComponent(plan.id)}/activate`, { method: "POST", body: "{}" });
            await refresh();
            setStatus(`Activated plan ${plan.title}.`);
          } catch (err) {
            setStatus(err.message);
          }
        });
        card.append(actBtn);
      }
      planList.append(card);
    });
    if (!plans.length) planList.append(makeItem("No execution plans yet", "Submit a development goal above to decompose tasks."));

    const allTasks = plans.flatMap((p) => p.tasks || []);
    const filteredTasks = allTasks.filter((t) => {
      if (agentFilter && t.assigned_agent_id !== agentFilter) return false;
      if (statusFilter && t.status !== statusFilter) return false;
      if (riskFilter && t.risk_level !== riskFilter) return false;
      if (priorityFilter === "high" && t.priority < 80) return false;
      if (priorityFilter === "medium" && (t.priority < 50 || t.priority >= 80)) return false;
      if (priorityFilter === "low" && t.priority >= 50) return false;
      if (!taskMatchesLang(t, langFilter)) return false;
      return true;
    });

    if (planSummary) {
      const readyCount = allTasks.filter((t) => t.status === "ready").length;
      const runCount = allTasks.filter((t) => t.status === "in_progress" || t.status === "assigned").length;
      const doneCount = allTasks.filter((t) => t.status === "completed").length;
      planSummary.textContent = `${plans.length} plan(s) · ${readyCount} ready, ${runCount} active, ${doneCount} completed (showing ${filteredTasks.length} filtered).`;
    }

    filteredTasks.slice(0, 20).forEach((task) => {
      const valSummary = validationByTask[task.id]
        ? ` · Validation: ${validationByTask[task.id].status}`
        : "";
      const depsText = (task.depends_on || []).length
        ? `Deps: ${task.depends_on.map((d) => d.task_id).join(", ")}`
        : "Root task";
      const assignedLabel = task.assigned_agent_id
        ? `Assigned: ${capabilityLabelById.get(task.assigned_agent_id) || task.assigned_agent_id}`
        : "Unassigned";
      taskList.append(makeItem(
        `${task.title} (P${task.priority})`,
        `${assignedLabel} · ${depsText} · Capabilities: ${(task.required_capabilities || []).join(", ") || "any"} · Files: ${(task.relevant_files || []).join(", ") || "none"}${valSummary}`,
        [
          [task.status, task.status === "failed" || task.status === "blocked" ? "danger" : (task.status === "completed" ? "" : "warning")],
          [task.risk_level, task.risk_level === "high" || task.risk_level === "critical" ? "danger" : ""],
        ],
      ));
    });
    if (!filteredTasks.length) taskList.append(makeItem("No tasks match filters", "Clear filters or generate an execution plan."));

    // Render task dependency SVG for filtered tasks
    const dagNodes = filteredTasks.slice(0, 24);
    if (!dagNodes.length) {
      dagHost.append(makeItem("No task graph nodes", "Generate a plan or clear task filters."));
    } else {
      const width = Math.max(650, dagNodes.length * 140);
      const height = 200;
      const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
      svg.setAttribute("width", width);
      svg.setAttribute("height", height);
      const pos = new Map(dagNodes.map((t, i) => [t.id, { x: 55 + i * 130, y: i % 2 ? 135 : 65, title: `${t.title.slice(0, 18)} (${t.status})` }]));
      dagNodes.forEach((t) => {
        (t.depends_on || []).forEach((dep) => {
          const from = pos.get(dep.task_id);
          const to = pos.get(t.id);
          if (!from || !to) return;
          const line = document.createElementNS(svg.namespaceURI, "line");
          line.setAttribute("x1", from.x);
          line.setAttribute("y1", from.y);
          line.setAttribute("x2", to.x);
          line.setAttribute("y2", to.y);
          svg.append(line);
        });
      });
      pos.forEach((p) => {
        const c = document.createElementNS(svg.namespaceURI, "circle");
        c.setAttribute("cx", p.x);
        c.setAttribute("cy", p.y);
        c.setAttribute("r", "7");
        svg.append(c);
        const lbl = document.createElementNS(svg.namespaceURI, "text");
        lbl.setAttribute("x", p.x + 10);
        lbl.setAttribute("y", p.y + 4);
        lbl.textContent = p.title;
        svg.append(lbl);
      });
      dagHost.append(svg);
    }

    const capList = document.querySelector("#orchestration-capabilities");
    capList.replaceChildren();
    capabilities.forEach((cap) => {
      const m = cap.measured_metrics || {};
      const relStr = m.verification_reliability_score === null || m.verification_reliability_score === undefined
        ? "unmeasured"
        : `${m.verification_reliability_score}/100`;
      capList.append(makeItem(
        `${cap.label} · ${cap.tool}`,
        `Skills: ${(cap.declared_capabilities || []).join(", ") || "none"} · Workload ${m.current_workload}/${cap.max_concurrent_tasks} · Completed ${m.historical_completed_tasks} · Reliability ${relStr}`,
        [[cap.availability_status, cap.availability_status === "available" ? "" : "warning"]],
      ));
    });
    if (!capabilities.length) capList.append(makeItem("No registered agents", "Register agent sessions to see capabilities."));

    const recList = document.querySelector("#orchestration-recommendations");
    recList.replaceChildren();
    if (recommendation && (recommendation.candidates || []).length) {
      recommendation.candidates.slice(0, 5).forEach((cand) => recList.append(makeItem(
        `Recommended for task: ${cand.label} (${cand.score})`,
        `${cand.explanation}${cand.uncertainties.length ? ` · Uncertainties: ${cand.uncertainties.join("; ")}` : ""}`,
        [[cand.eligible ? "eligible" : "ineligible", cand.eligible ? "" : "warning"]],
      )));
    } else {
      recList.append(makeItem("No active recommendation", "Recommendations compute automatically when ready tasks exist."));
    }

    const apprList = document.querySelector("#orchestration-approvals");
    apprList.replaceChildren();
    approvals.slice(0, 20).forEach((appr) => {
      const card = makeItem(
        `${appr.action_type} · ${appr.resource_id}`,
        `Status: ${appr.status} · Risk: ${appr.risk_level} · Expires: ${date(appr.expires_at)}`,
        [[appr.status, appr.status === "pending" ? "warning" : (appr.status === "rejected" ? "danger" : "")]],
      );
      if (appr.status === "pending") {
        const row = document.createElement("div");
        row.className = "inline-controls";
        const yesBtn = document.createElement("button");
        yesBtn.type = "button";
        yesBtn.className = "secondary";
        yesBtn.textContent = "Approve";
        yesBtn.addEventListener("click", async () => {
          try {
            await api(`/orchestration/approvals/${encodeURIComponent(appr.id)}/decide`, {
              method: "POST",
              body: JSON.stringify({ approved: true, note: "Approved via dashboard" }),
            });
            await refresh();
            setStatus(`Approved ${appr.action_type}.`);
          } catch (err) {
            setStatus(err.message);
          }
        });
        const noBtn = document.createElement("button");
        noBtn.type = "button";
        noBtn.className = "secondary";
        noBtn.textContent = "Reject";
        noBtn.addEventListener("click", async () => {
          try {
            await api(`/orchestration/approvals/${encodeURIComponent(appr.id)}/decide`, {
              method: "POST",
              body: JSON.stringify({ approved: false, note: "Rejected via dashboard" }),
            });
            await refresh();
            setStatus(`Rejected ${appr.action_type}.`);
          } catch (err) {
            setStatus(err.message);
          }
        });
        row.append(yesBtn, noBtn);
        card.append(row);
      }
      apprList.append(card);
    });
    if (!approvals.length) apprList.append(makeItem("No approval requests", "Governance approvals appear here."));

    const recovList = document.querySelector("#orchestration-recovery");
    recovList.replaceChildren();
    (recovery.alerts || []).forEach((al) => recovList.append(makeItem(
      `${al.condition}: ${al.title}`,
      `${al.reason} · Suggested: ${al.recommended_action}`,
      [[al.safe_to_reassign ? "safe reassign" : "grace/verify", "warning"]],
    )));
    if (!(recovery.alerts || []).length) recovList.append(makeItem("No stalled tasks detected", "All active tasks are within heartbeat and lease bounds."));

    const orchRiskList = document.querySelector("#orchestration-risks");
    orchRiskList.replaceChildren();
    (risks.integration_risks || []).forEach((ir) => orchRiskList.append(makeItem(
      ir.risk_type.replace(/_/g, " "),
      ir.reason,
      [[ir.severity, ir.severity === "high" ? "danger" : "warning"]],
    )));
    (risks.integration_checkpoints || []).slice(0, 5).forEach((cp) => orchRiskList.append(makeItem(
      `Checkpoint: ${cp.endpoint_id}`,
      `Providers: ${cp.providers.join(", ") || "spec"} · Consumers: ${cp.consumers.join(", ")} · Tests: ${cp.affected_tests.length}`,
      [["checkpoint", ""]],
    )));
    if (!(risks.integration_risks || []).length && !(risks.integration_checkpoints || []).length) {
      orchRiskList.append(makeItem("No integration risks", "Cross-language integration checkpoints appear after analysis."));
    }
  }

  async function renderOrchestration() {
    const pq = `project_id=${encodeURIComponent(projectId)}`;
    const [plans, capabilities, recovery, risks, approvals] = await Promise.all([
      api(`/orchestration/plans?${pq}&limit=10`),
      api(`/orchestration/capabilities?${pq}`),
      api(`/orchestration/recovery?${pq}`),
      api(`/orchestration/risks?${pq}`),
      api(`/orchestration/approvals?${pq}`),
    ]);
    const allTasks = plans.flatMap((p) => p.tasks || []);
    const readyTask = allTasks.find((t) => t.status === "ready") || allTasks[0] || null;
    const recommendation = readyTask
      ? await api(`/orchestration/tasks/${encodeURIComponent(readyTask.id)}/recommend`).catch(() => null)
      : null;
    const validationByTask = {};
    for (const t of allTasks.slice(0, 6)) {
      const detail = await api(`/orchestration/tasks/${encodeURIComponent(t.id)}`).catch(() => null);
      if (detail && detail.validation_runs && detail.validation_runs.length) {
        validationByTask[t.id] = detail.validation_runs[0];
      }
    }
    latestOrchestration = { plans, capabilities, recovery, risks, approvals, recommendation, validationByTask };
    renderOrchestrationTasks();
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
  ["#orch-agent-filter", "#orch-status-filter", "#orch-priority-filter", "#orch-risk-filter", "#orch-language-filter"].forEach((selector) => {
    const el = document.querySelector(selector);
    if (el) el.addEventListener("change", renderOrchestrationTasks);
  });
  const orchPlanForm = document.querySelector("#orch-plan-form");
  if (orchPlanForm) {
    orchPlanForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const goal = document.querySelector("#orch-goal-input").value.trim();
      if (!goal) return;
      setStatus("Decomposing goal into draft execution plan…");
      try {
        const plan = await api("/orchestration/plans", {
          method: "POST",
          body: JSON.stringify({ project_id: projectId, goal, request_approval: true }),
        });
        document.querySelector("#orch-goal-input").value = "";
        await refresh();
        setStatus(`Created draft plan (${(plan.tasks || []).length} tasks) awaiting admin approval.`);
      } catch (error) {
        setStatus(error.message);
      }
    });
  }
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
