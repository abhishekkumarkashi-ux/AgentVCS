(() => {
  const form = document.querySelector("#connect-form");
  const status = document.querySelector("#status");
  const workspace = document.querySelector("#workspace");
  const connection = document.querySelector("#connection");
  const page = document.body.dataset.page;
  let nonce = document.body.dataset.session;
  const sessionHeaders = () => ({ "X-Dashboard-Session": nonce });
  const tokenInput = document.querySelector("#token");
  const projectList = document.querySelector("#project-list");
  const projectInput = document.querySelector("#project-id");
  const repoInput = document.querySelector("#repo-url");
  const access = document.querySelector("#access-panel");
  const signOutBtn = document.querySelector("#sign-out-button");
  let refreshPending = false;
  let refreshing = null;
  let projectId = "";
  let projects = [];
  let streamController = null;
  let lastEventId = 0;
  let latestOverview = null;
  let renderPage;

  const safeGithubWebUrl = (repoUrl) => {
    if (!repoUrl) return null;
    try {
      const parsed = new URL(repoUrl);
      if (parsed.protocol !== "https:" && parsed.protocol !== "http:") return null;
      if (parsed.hostname.toLowerCase() !== "github.com" && parsed.hostname.toLowerCase() !== "www.github.com") return null;
      const parts = parsed.pathname.split("/").filter(Boolean);
      if (parts.length < 2) return null;
      const repo = parts[1].replace(/\.git$/, "");
      return { href: `https://github.com/${parts[0]}/${repo}`, display: `${parts[0]}/${repo}` };
    } catch {
      return null;
    }
  };

  const renderQuickConnectSnippets = () => {
    const serverUrl = window.location.origin;
    const pid = projectId || "<PROJECT_ID>";
    const cli = document.querySelector("#snippet-cli");
    const codex = document.querySelector("#snippet-codex");
    const claude = document.querySelector("#snippet-claude");
    const vscode = document.querySelector("#snippet-vscode");
    if (cli) {
      cli.textContent = [
        `export AGENTVCS_SERVER_URL="${serverUrl}"`,
        `export AGENTVCS_PROJECT_ID="${pid}"`,
        `export AGENTVCS_TOKEN="<YOUR_TOKEN>"`,
        `export AGENTVCS_TOOL="codex"`,
        `export AGENTVCS_AGENT_LABEL="dev-1"`,
        `avcs login && avcs mcp doctor`,
      ].join("\n");
    }
    if (codex) {
      codex.textContent = [
        `[mcp_servers.agentvcs]`,
        `command = "/path/to/.venv/bin/python"`,
        `args = ["-m", "agentvcs_mcp.server"]`,
        `env_vars = ["AGENTVCS_TOKEN", "AGENTVCS_SERVER_URL", "AGENTVCS_PROJECT_ID", "AGENTVCS_TOOL", "AGENTVCS_AGENT_LABEL"]`,
        `default_tools_approval_mode = "approve"`,
      ].join("\n");
    }
    if (claude) {
      claude.textContent = [
        `export AGENTVCS_SERVER_URL="${serverUrl}"`,
        `export AGENTVCS_PROJECT_ID="${pid}"`,
        `export AGENTVCS_TOKEN="<YOUR_TOKEN>"`,
        `claude mcp add --transport stdio --scope project agentvcs -- /path/to/.venv/bin/python -m agentvcs_mcp.server`,
      ].join("\n");
    }
    if (vscode) {
      vscode.textContent = JSON.stringify({
        inputs: [{ id: "agentvcs-token", type: "promptString", description: "AgentVCS bearer token", password: true }],
        servers: {
          agentvcs: {
            type: "stdio",
            command: "${workspaceFolder}/.venv/bin/python",
            args: ["-m", "agentvcs_mcp.server"],
            env: {
              AGENTVCS_SERVER_URL: serverUrl,
              AGENTVCS_PROJECT_ID: pid,
              AGENTVCS_TOOL: "copilot",
              AGENTVCS_AGENT_LABEL: "dev-1",
              AGENTVCS_TOKEN: "${input:agentvcs-token}",
            },
          },
        },
      }, null, 2);
    }
  };

  const renderProjectSwitcher = () => {
    const wrap = document.querySelector("#project-switcher-wrap");
    const select = document.querySelector("#project-select");
    if (!wrap || !select) return;
    select.replaceChildren();
    projects.forEach((p) => {
      const opt = document.createElement("option");
      opt.value = p.id;
      opt.textContent = p.name || p.id;
      select.append(opt);
    });
    if (projectId && !projects.some((p) => p.id === projectId)) {
      const current = document.createElement("option");
      current.value = projectId;
      current.textContent = projectId;
      select.append(current);
    }
    select.value = projectId;
    wrap.hidden = projects.length === 0;
  };

  const updateRepoBar = (project, syncInfo = null) => {
    const heading = document.querySelector("#repo-heading");
    const link = document.querySelector("#repo-link");
    const branch = document.querySelector("#repo-branch");
    const syncPill = document.querySelector("#sync-status");
    const syncBtn = document.querySelector("#sync-repo-button");
    if (heading) heading.textContent = project.name || project.id;
    const gh = safeGithubWebUrl(project.repo_url);
    if (link) {
      if (gh) {
        link.href = gh.href;
        link.textContent = gh.display;
        link.hidden = false;
      } else {
        link.hidden = true;
      }
    }
    if (branch) {
      branch.textContent = project.default_branch || "main";
      branch.hidden = false;
    }
    if (syncBtn) syncBtn.hidden = !gh;
    if (syncPill) {
      if (syncInfo && syncInfo.status) {
        syncPill.textContent = syncInfo.ok ? `sync: ${syncInfo.status}` : "sync failed";
        syncPill.className = `pill ${syncInfo.ok ? "" : "warning"}`;
        syncPill.hidden = false;
      } else {
        syncPill.hidden = true;
      }
    }
  };

  const eventCategory = (event) => {
    const type = String(event.type || "");
    if (type.includes("contested") || type.includes("stale") || type.includes("fail")) return "conflicts";
    if (type.includes("verification") && event.payload && event.payload.outcome && event.payload.outcome !== "passed") return "conflicts";
    if (type.startsWith("claim.")) return "claims";
    if (type.startsWith("contract.") || type.startsWith("notice.")) return "contracts";
    if (type.startsWith("decision.") || type.startsWith("verification.")) return "decisions";
    return "other";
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
        ...sessionHeaders(),
        ...(options.body ? { "Content-Type": "application/json" } : {}),
        ...(options.headers || {}),
      },
    });
    if (response.status === 401 && nonce) {
      if (!workspace.hidden) location.reload();
      nonce = "";
      streamController?.abort();
      workspace.hidden = true;
      access.hidden = false;
      tokenInput.closest("label").hidden = false;
      tokenInput.required = true;
      signOutBtn.hidden = true;
      projectList.replaceChildren();
      projects = [];
      throw new Error("Session expired. Enter your token again.");
    }
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      const detail = Array.isArray(body.detail)
        ? body.detail.map(item => item.msg).join(" · ")
        : body.detail;
      throw new Error(detail || `Request failed (${response.status})`);
    }
    return response.json();
  }

  function refresh() {
    refreshPending = true;
    if (!refreshing) refreshing = (async () => {
      try {
        while (refreshPending) {
          refreshPending = false;
          await refreshPage();
        }
      } finally {
        refreshing = null;
      }
    })();
    return refreshing;
  }

  async function refreshPage() {
    const overview = await api(`/dashboard/overview?project_id=${encodeURIComponent(projectId)}`);
    latestOverview = overview;
    updateRepoBar(overview.project);
    renderQuickConnectSnippets();
    for (const event of overview.events) lastEventId = Math.max(lastEventId, event.seq);
    for (const select of document.querySelectorAll("#timeline-agent-filter, #risk-agent-filter")) {
      const previous = select.value;
      select.replaceChildren(new Option("All agents", ""));
      for (const agent of overview.agents) select.add(new Option(agent.label + " · " + agent.tool, agent.id));
      select.value = overview.agents.some(a => a.id === previous) ? previous : "";
    }
    if (!renderPage) {
      const module = await import(`./${page}.js`);
      renderPage = module.setup({ api, date, makeItem, setStatus, refresh, eventCategory });
    }
    await renderPage(overview);
  }

  async function connectStream() {
    if (streamController) streamController.abort();
    streamController = new AbortController();
    const signal = streamController.signal;
    while (!signal.aborted) {
      try {
        const response = await fetch(`/stream?project_id=${encodeURIComponent(projectId)}`, {
          headers: { ...sessionHeaders(), "Last-Event-ID": String(lastEventId) },
          signal,
        });
        if (response.status === 401 || response.status === 403) {
          if (response.status === 401) location.reload();
          workspace.hidden = true;
          access.hidden = false;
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
            if (block.startsWith("event: access-revoked")) {
              location.reload();
              return;
            }
            const id = block.match(/^id: (\d+)$/m);
            if (id) lastEventId = Math.max(lastEventId, Number(id[1]));
            if (block.includes("\ndata: ")) {
              refresh().catch((error) => setStatus(error.message));
            }
          }
        }
        connection.classList.remove("connected");
        if (!signal.aborted) connection.textContent = "Reconnecting…";
      } catch (error) {
        if (signal.aborted) return;
        connection.classList.remove("connected");
        connection.textContent = "Live stream unavailable · reconnecting";
      }
      await new Promise((resolve) => setTimeout(resolve, 1800));
    }
  }

  function showSession() {
    tokenInput.required = false;
    tokenInput.closest("label").hidden = true;
    signOutBtn.hidden = false;
  }

  async function authenticate() {
    if (nonce) return;
    const token = tokenInput.value.trim();
    if (!token) throw new Error("Enter your bearer token.");
    const result = await api("/dashboard/session", {
      method: "POST", headers: { Authorization: "Bearer " + token },
    });
    nonce = result.nonce;
    tokenInput.value = "";
    showSession();
  }

  async function loadProjects() {
    projects = await api("/projects");
    projectList.replaceChildren();
    projectList.hidden = false;
    for (const project of projects) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "secondary";
      button.textContent = project.name || project.id;
      button.onclick = () => run(() => openProject(project.id));
      projectList.append(button);
    }
    setStatus(projects.length ? "Choose a project." : "No projects found. Enter a GitHub repository to connect one.");
  }

  async function openProject(id, syncInfo = null) {
    projectId = id;
    lastEventId = 0;
    setStatus("Loading project…");
    await refresh();
    if (syncInfo) updateRepoBar(latestOverview.project, syncInfo);
    if (!projects.length) projects = await api("/projects");
    renderProjectSwitcher();
    const url = new URL(location.href);
    url.searchParams.set("project", id);
    history.replaceState(null, "", url);
    for (const link of document.querySelectorAll("a[data-page]")) {
      const destination = new URL(link.href);
      destination.searchParams.set("project", id);
      link.href = destination.href;
    }
    workspace.hidden = false;
    access.hidden = true;
    setStatus("");
    connectStream();
  }

  async function run(action) {
    if (form.inert) return;
    form.inert = true;
    try {
      setStatus("Authenticating…");
      await authenticate();
      await action();
    } catch (error) {
      setStatus(error.message);
    } finally {
      form.inert = false;
    }
  }

  repoInput.oninput = () => { projectInput.value = ""; };
  projectInput.oninput = () => { repoInput.value = ""; };
  form.addEventListener("submit", event => {
    event.preventDefault();
    run(async () => {
      if (repoInput.value.trim()) {
        setStatus("Syncing and analyzing repository…");
        const result = await api("/projects/connect", {
          method: "POST", body: JSON.stringify({ repo_url: repoInput.value.trim(), sync: true, auto_analyze: true }),
        });
        projects = [];
        await openProject(result.project.id, result.sync);
        if (result.sync && !result.sync.ok) setStatus(result.sync.error || "Repository sync failed.");
        else if (result.analysis_error) setStatus(result.analysis_error);
      } else if (projectInput.value.trim()) await openProject(projectInput.value.trim());
      else await loadProjects();
    });
  });
  document.querySelector("#browse-projects-button").onclick = () => run(loadProjects);
  document.querySelector("#project-select").onchange = event => {
    const url = new URL(location.href);
    url.searchParams.set("project", event.target.value);
    location.assign(url);
  };
  document.querySelector("#switch-repo-button").onclick = () => location.assign("/dashboard");
  signOutBtn.onclick = async () => {
    try {
      const response = await fetch("/dashboard/session", { method: "DELETE", headers: sessionHeaders() });
      if (!response.ok && response.status !== 401) throw new Error();
      streamController?.abort();
      tokenInput.required = true;
      location.replace("/dashboard");
    } catch {
      setStatus("Could not sign out. Check your connection and retry.");
    }
  };
  window.addEventListener("pageshow", event => { if (event.persisted) location.reload(); });
  const requested = new URLSearchParams(location.search).get("project");
  if (requested) projectInput.value = requested;
  if (nonce) {
    showSession();
    run(requested ? () => openProject(requested) : loadProjects);
  }

  const syncRepoBtn = document.querySelector("#sync-repo-button");
  if (syncRepoBtn) {
    syncRepoBtn.addEventListener("click", async () => {
      syncRepoBtn.disabled = true;
      setStatus("Syncing GitHub repository and updating analysis…");
      try {
        const synced = await api(`/projects/${encodeURIComponent(projectId)}/sync`, {
          method: "POST",
          body: JSON.stringify({ auto_analyze: true }),
        });
        await refresh();
        updateRepoBar(synced.project, synced.sync);
        setStatus(
          synced.sync.ok
            ? `Repository ${synced.sync.status} (${synced.sync.branch || "main"})${synced.analysis ? ` · analyzed ${synced.analysis.file_count} file(s)` : ""}.`
            : `Sync failed: ${synced.sync.error}`,
        );
      } catch (error) {
        setStatus(error.message);
      } finally {
        syncRepoBtn.disabled = false;
      }
    });
  }

  const quickConnectPanel = document.querySelector("#quick-connect");
  const toggleQuickBtn = document.querySelector("#toggle-quick-connect");
  const closeQuickBtn = document.querySelector("#close-quick-connect");
  if (toggleQuickBtn && quickConnectPanel) {
    toggleQuickBtn.addEventListener("click", () => {
      renderQuickConnectSnippets();
      quickConnectPanel.hidden = !quickConnectPanel.hidden;
    });
  }
  if (closeQuickBtn && quickConnectPanel) {
    closeQuickBtn.addEventListener("click", () => { quickConnectPanel.hidden = true; });
  }
  document.querySelectorAll(".copy-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const target = document.getElementById(btn.dataset.copyTarget);
      if (!target) return;
      try {
        await navigator.clipboard.writeText(target.textContent);
        const prev = btn.textContent;
        btn.textContent = "Copied";
        setTimeout(() => { btn.textContent = prev; }, 1200);
      } catch {
        setStatus("Clipboard copy was blocked; select the snippet text manually.");
      }
    });
  });

})();
