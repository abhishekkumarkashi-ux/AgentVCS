export const TASK_STATUSES = ["todo", "in_progress", "done"];

export class ApiError extends Error {
  constructor(message, status, detail = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

export function normalizeBaseUrl(baseUrl = "") {
  return String(baseUrl || "").replace(/\/+$/, "");
}

async function parseErrorResponse(response) {
  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  const detail = payload && typeof payload.detail === "string" ? payload.detail : null;
  const message = detail || `Request failed with HTTP ${response.status}`;
  return new ApiError(message, response.status, payload);
}

export function createApiClient({ baseUrl = "", fetchImpl = globalThis.fetch } = {}) {
  const root = normalizeBaseUrl(baseUrl);

  async function request(path, { method = "GET", token = "", body = undefined } = {}) {
    const headers = {};
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
    }
    const response = await fetchImpl(`${root}${path}`, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    if (!response.ok) {
      throw await parseErrorResponse(response);
    }
    if (response.status === 204) {
      return null;
    }
    return response.json();
  }

  return {
    health() {
      return request("/api/health");
    },
    register({ username, password, displayName = "" }) {
      return request("/api/auth/register", {
        method: "POST",
        body: { username, password, display_name: displayName },
      });
    },
    login({ username, password }) {
      return request("/api/auth/login", {
        method: "POST",
        body: { username, password },
      });
    },
    me(token) {
      return request("/api/auth/me", { token });
    },
    logout(token) {
      return request("/api/auth/logout", { method: "POST", token });
    },
    listTasks(token, { status = "" } = {}) {
      const query = status ? `?status=${encodeURIComponent(status)}` : "";
      return request(`/api/tasks${query}`, { token });
    },
    createTask(token, { title, description = "", status = "todo" }) {
      return request("/api/tasks", {
        method: "POST",
        token,
        body: { title, description, status },
      });
    },
    updateTask(token, taskId, patch) {
      return request(`/api/tasks/${taskId}`, {
        method: "PATCH",
        token,
        body: patch,
      });
    },
    deleteTask(token, taskId) {
      return request(`/api/tasks/${taskId}`, {
        method: "DELETE",
        token,
      });
    },
  };
}

export function summarizeTasks(tasks = []) {
  return tasks.reduce(
    (counts, task) => {
      const key = TASK_STATUSES.includes(task.status) ? task.status : "todo";
      counts[key] += 1;
      counts.total += 1;
      return counts;
    },
    { total: 0, todo: 0, in_progress: 0, done: 0 }
  );
}
