export function setup({ api, makeItem, setStatus, date, refresh }) {
  let projectId;

  let latestOrchestration = null;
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

  return overview => {
    projectId = overview.project.id;
    return renderOrchestration();
  };
}
