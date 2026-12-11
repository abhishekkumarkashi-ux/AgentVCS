import test from "node:test";
import assert from "node:assert/strict";

import { ApiError, createApiClient, normalizeBaseUrl, summarizeTasks } from "../src/api/client.js";

test("normalizeBaseUrl strips trailing slashes", () => {
  assert.equal(normalizeBaseUrl("http://127.0.0.1:8001///"), "http://127.0.0.1:8001");
  assert.equal(normalizeBaseUrl(""), "");
});

test("summarizeTasks counts statuses accurately", () => {
  const counts = summarizeTasks([
    { id: 1, status: "todo" },
    { id: 2, status: "in_progress" },
    { id: 3, status: "done" },
    { id: 4, status: "done" },
  ]);
  assert.deepEqual(counts, { total: 4, todo: 1, in_progress: 1, done: 2 });
});

test("createApiClient sends auth headers, payloads, and normalizes API errors", async () => {
  const calls = [];
  const fakeFetch = async (url, options) => {
    calls.push({ url, options });
    if (url.endsWith("/api/auth/login")) {
      return new Response(
        JSON.stringify({ token: "tm_abc", token_type: "bearer", user: { id: 1, username: "alice" } }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    }
    if (url.endsWith("/api/tasks?status=todo")) {
      return new Response(JSON.stringify({ tasks: [{ id: 1, title: "Demo", status: "todo" }], total: 1 }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    if (url.endsWith("/api/tasks/99")) {
      return new Response(JSON.stringify({ detail: "Task not found." }), {
        status: 404,
        headers: { "Content-Type": "application/json" },
      });
    }
    return new Response(null, { status: 204 });
  };

  const api = createApiClient({ baseUrl: "http://127.0.0.1:8001/", fetchImpl: fakeFetch });
  const auth = await api.login({ username: "alice", password: "StrongPass123!" });
  assert.equal(auth.token, "tm_abc");

  const list = await api.listTasks("tm_abc", { status: "todo" });
  assert.equal(list.total, 1);
  assert.equal(calls[1].options.headers.Authorization, "Bearer tm_abc");

  await api.deleteTask("tm_abc", 1);

  await assert.rejects(
    () => api.updateTask("tm_abc", 99, { status: "done" }),
    (err) => err instanceof ApiError && err.status === 404 && err.message === "Task not found."
  );
});

test("createApiClient handles priority field returned on /api/tasks", async () => {
  const fakeFetch = async () =>
    new Response(
      JSON.stringify({
        tasks: [{ id: 7, title: "Typed contract", status: "todo", priority: "high" }],
        total: 1,
      }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    );
  const api = createApiClient({ baseUrl: "http://127.0.0.1:8001", fetchImpl: fakeFetch });
  const payload = await api.listTasks("tm_abc");
  assert.equal(payload.tasks[0].priority, "high");
});
