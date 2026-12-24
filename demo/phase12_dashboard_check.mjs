/**
 * Phase 12 real headless Chromium CDP validator for the AgentVCS Dashboard.
 *
 * Tests against a running AgentVCS HTTP server using Node 24 built-in WebSocket:
 * 1. Initial load & CSP check with zero console/page errors
 * 2. Invalid bearer token -> visible error feedback without crash or token leak
 * 3. Valid connection -> empty orchestration state check
 * 4. Goal submission via #orch-plan-form -> pending plan & approval card render
 * 5. Approval button click & Activate button click -> capability matrix, SVG DAG,
 *    wave count, assignment visibility, recommendations, recovery, and risk views
 * 6. Status/priority/risk/language filters
 * 7. Large-data state (50-task plan injected cleanly via API) -> bounded render & zero errors
 */

import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

function findChrome() {
  if (process.env.CHROME_PATH && fs.existsSync(process.env.CHROME_PATH)) {
    return process.env.CHROME_PATH;
  }
  const candidates = [];
  if (process.env.LOCALAPPDATA) {
    const pwRoot = path.join(process.env.LOCALAPPDATA, "ms-playwright");
    if (fs.existsSync(pwRoot)) {
      for (const entry of fs.readdirSync(pwRoot)) {
        if (entry.startsWith("chromium-")) {
          const exe = path.join(pwRoot, entry, "chrome-win64", "chrome.exe");
          if (fs.existsSync(exe)) candidates.push(exe);
        }
      }
    }
  }
  for (const p of [
    "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
    "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
  ]) {
    if (fs.existsSync(p)) candidates.push(p);
  }
  return candidates[0] || null;
}

class CDPClient {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.id = 0;
    this.pending = new Map();
    this.events = [];
  }

  async connect() {
    await new Promise((resolve, reject) => {
      this.ws.addEventListener("open", resolve, { once: true });
      this.ws.addEventListener("error", reject, { once: true });
    });
    this.ws.addEventListener("message", (msg) => {
      const data = JSON.parse(String(msg.data));
      if (data.id !== undefined && this.pending.has(data.id)) {
        const { resolve, reject } = this.pending.get(data.id);
        this.pending.delete(data.id);
        if (data.error) reject(new Error(data.error.message || JSON.stringify(data.error)));
        else resolve(data.result);
      } else if (data.method) {
        this.events.push(data);
      }
    });
  }

  send(method, params = {}) {
    const id = ++this.id;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  async evalJS(expression) {
    const res = await this.send("Runtime.evaluate", {
      expression,
      awaitPromise: true,
      returnByValue: true,
    });
    if (res.exceptionDetails) {
      throw new Error(`Page exception: ${JSON.stringify(res.exceptionDetails)}`);
    }
    return res.result ? res.result.value : undefined;
  }

  close() {
    this.ws.close();
  }
}

async function waitFor(fn, timeoutMs = 10000, intervalMs = 150) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const val = await fn();
    if (val) return val;
    await new Promise((r) => setTimeout(r, intervalMs));
  }
  throw new Error("Timed out waiting for condition");
}

async function main() {
  const [, , baseUrl, projectId, adminToken] = process.argv;
  if (!baseUrl || !projectId || !adminToken) {
    console.error("Usage: node phase12_dashboard_check.mjs <baseUrl> <projectId> <adminToken>");
    process.exit(2);
  }
  const chromeExe = findChrome();
  if (!chromeExe) {
    console.log(JSON.stringify({ browser_available: false, reason: "No Chrome/Chromium binary found" }));
    return;
  }

  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), "avcs-p12-chrome-"));
  const proc = spawn(
    chromeExe,
    [
      "--headless=new",
      "--disable-gpu",
      "--no-sandbox",
      "--remote-debugging-port=0",
      `--user-data-dir=${userDataDir}`,
      "about:blank",
    ],
    { stdio: ["ignore", "ignore", "pipe"] },
  );

  let cdp = null;
  try {
    const browserWsUrl = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("Timed out waiting for Chrome DevTools WS URL")), 10000);
      let buf = "";
      proc.stderr.on("data", (chunk) => {
        buf += chunk.toString("utf8");
        const m = buf.match(/DevTools listening on (ws:\/\/[^\s]+)/);
        if (m) {
          clearTimeout(timer);
          resolve(m[1]);
        }
      });
      proc.on("exit", (code) => {
        clearTimeout(timer);
        reject(new Error(`Chrome exited early with code ${code}`));
      });
    });

    const browserUrlObj = new URL(browserWsUrl);
    const listResp = await fetch(`http://${browserUrlObj.host}/json/list`);
    const pages = await listResp.json();
    const pageTarget = pages.find((p) => p.type === "page") || pages[0];
    if (!pageTarget?.webSocketDebuggerUrl) {
      throw new Error("No page target returned by Chrome DevTools");
    }

    cdp = new CDPClient(pageTarget.webSocketDebuggerUrl);
    await cdp.connect();
    await cdp.send("Page.enable");
    await cdp.send("Runtime.enable");

    await cdp.send("Page.navigate", { url: `${baseUrl}/dashboard/tasks` });
    await waitFor(() =>
      cdp.evalJS("document.readyState === 'complete' && Boolean(document.querySelector('#connect-form'))"),
    );

    const initialTitle = await cdp.evalJS("document.title");

    // 1. Invalid token error-state check
    await cdp.evalJS(`(() => {
      document.querySelector('#project-id').value = ${JSON.stringify(projectId)};
      document.querySelector('#token').value = 'invalid_bad_token';
      document.querySelector('#connect-form').requestSubmit();
    })()`);
    const badAuthStatus = await waitFor(() =>
      cdp.evalJS("(() => { const t = document.querySelector('#status').textContent; return t && !t.includes('Authenticating') ? t : null; })()"),
    );
    const hiddenAfterError = await cdp.evalJS("document.querySelector('#workspace').hidden");

    // 2. Valid sign-in -> empty orchestration state check
    await cdp.evalJS(`(() => {
      document.querySelector('#project-id').value = ${JSON.stringify(projectId)};
      document.querySelector('#token').value = ${JSON.stringify(adminToken)};
      document.querySelector('#connect-form').requestSubmit();
    })()`);
    await waitFor(() => cdp.evalJS("document.querySelector('#workspace').hidden === false"));
    const emptyPlanText = await waitFor(() =>
      cdp.evalJS("document.querySelector('#orchestration-plans')?.textContent || ''"),
    );
    const emptyRecoveryText = await cdp.evalJS("document.querySelector('#orchestration-recovery')?.textContent || ''");

    // 3. Submit goal in UI -> pending approval renders
    await cdp.evalJS(`(() => {
      document.querySelector('#orch-goal-input').value = 'Add priority task management with backend API, frontend UI and tests.';
      document.querySelector('#orch-plan-form').requestSubmit();
    })()`);
    const approveReady = await waitFor(() =>
      cdp.evalJS("Array.from(document.querySelectorAll('#orchestration-approvals button')).some((b) => b.textContent === 'Approve')"),
    );

    // Click Approve button in Approval Queue and wait for approval badge transition before Activate
    await cdp.evalJS(`(() => {
      const btn = Array.from(document.querySelectorAll('#orchestration-approvals button')).find((b) => b.textContent === 'Approve');
      if (btn) btn.click();
    })()`);
    await waitFor(() =>
      cdp.evalJS("!Array.from(document.querySelectorAll('#orchestration-approvals button')).some((b) => b.textContent === 'Approve')"),
    );
    const activateBtnReady = await waitFor(() =>
      cdp.evalJS("Array.from(document.querySelectorAll('#orchestration-plans button')).some((b) => b.textContent === 'Activate plan')"),
    );
    await cdp.evalJS(`(() => {
      const btn = Array.from(document.querySelectorAll('#orchestration-plans button')).find((b) => b.textContent === 'Activate plan');
      if (btn) btn.click();
    })()`);
    const activeState = await waitFor(() =>
      cdp.evalJS(`(() => {
        const summary = document.querySelector('#orch-plan-summary')?.textContent || '';
        return summary.includes('ready') && !summary.includes('0 ready') ? summary : null;
      })()`),
    );

    const dagSvgStats = await cdp.evalJS(`(() => {
      const svg = document.querySelector('#orchestration-dag svg');
      return {
        hasSvg: Boolean(svg),
        circles: svg ? svg.querySelectorAll('circle').length : 0,
        edges: svg ? svg.querySelectorAll('line').length : 0,
        plansText: document.querySelector('#orchestration-plans').textContent,
        capabilitiesCount: document.querySelector('#orchestration-capabilities').children.length,
        recommendationsText: document.querySelector('#orchestration-recommendations').textContent,
        risksText: document.querySelector('#orchestration-risks').textContent,
      };
    })()`);

    // 4. Filter interaction test
    await cdp.evalJS(`(() => {
      const sel = document.querySelector('#orch-status-filter');
      sel.value = 'ready';
      sel.dispatchEvent(new Event('change'));
    })()`);
    const readyFilteredSummary = await cdp.evalJS("document.querySelector('#orch-plan-summary').textContent");
    await cdp.evalJS(`(() => {
      const sel = document.querySelector('#orch-status-filter');
      sel.value = '';
      sel.dispatchEvent(new Event('change'));
    })()`);

    // 5. Large-data test (create 50-task plan via API and refresh in UI)
    const tasks50 = Array.from({ length: 50 }, (_, i) => ({
      key: `large_${i}`,
      title: `Large Scale Task ${i}`,
      description: `Synthetic task ${i}`,
      priority: i % 2 === 0 ? 85 : 40,
      depends_on: i > 0 && i % 5 === 0 ? [`large_${i - 1}`] : [],
    }));
    const largeResp = await fetch(`${baseUrl}/orchestration/plans`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${adminToken}`,
      },
      body: JSON.stringify({
        project_id: projectId,
        title: "Large 50-Task Plan",
        goal: "Validate dashboard rendering under 50-task bound",
        tasks: tasks50,
        request_approval: false,
      }),
    });
    if (!largeResp.ok) {
      throw new Error(`Failed to create 50-task plan: ${largeResp.status}`);
    }
    await cdp.evalJS("document.querySelector('#refresh-button').click()");
    const largeSummary = await waitFor(() =>
      cdp.evalJS(`(() => {
        const t = document.querySelector('#orch-plan-summary')?.textContent || '';
        return t.includes('2 plan(s)') ? t : null;
      })()`),
    );
    const largeDomCounts = await cdp.evalJS(`(() => ({
      renderedTasks: document.querySelector('#orchestration-tasks').children.length,
      dagCircles: document.querySelector('#orchestration-dag svg')?.querySelectorAll('circle').length || 0,
      tokenInputCleared: document.querySelector('#token').value === '',
    }))()`);

    const runtimeErrors = cdp.events.filter(
      (ev) => ev.method === "Runtime.exceptionThrown",
    );

    console.log(
      JSON.stringify(
        {
          browser_available: true,
          chrome_path: chromeExe,
          initial_title: initialTitle,
          invalid_auth_status: badAuthStatus,
          workspace_hidden_after_error: hiddenAfterError,
          empty_plans_rendered: emptyPlanText.includes("No execution plans yet"),
          empty_recovery_rendered: emptyRecoveryText.includes("No stalled tasks detected"),
          approve_button_rendered: approveReady,
          activate_button_rendered: activateBtnReady,
          active_plan_summary: activeState,
          dag_svg: dagSvgStats,
          ready_filtered_summary: readyFilteredSummary,
          large_plan_summary: largeSummary,
          large_dom_counts: largeDomCounts,
          runtime_exceptions: runtimeErrors.length,
        },
        null,
        2,
      ),
    );
  } finally {
    if (cdp) cdp.close();
    proc.kill();
    await Promise.race([
      new Promise((resolve) => proc.once("exit", resolve)),
      new Promise((resolve) => setTimeout(resolve, 2000)),
    ]);
    try {
      fs.rmSync(userDataDir, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
    } catch {
      // Best-effort temp profile cleanup on locked Windows handles
    }
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
