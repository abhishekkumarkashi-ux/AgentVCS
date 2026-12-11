import { useCallback, useEffect, useMemo, useState } from "react";
import { createApiClient, summarizeTasks, TASK_STATUSES } from "./api/client.js";
import { AuthForm } from "./components/AuthForm.jsx";
import { TaskForm } from "./components/TaskForm.jsx";
import { TaskList } from "./components/TaskList.jsx";

export default function App() {
  const api = useMemo(() => createApiClient(), []);
  const [token, setToken] = useState("");
  const [user, setUser] = useState(null);
  const [tasks, setTasks] = useState([]);
  const [statusFilter, setStatusFilter] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const loadTasks = useCallback(
    async (authToken, filterValue) => {
      if (!authToken) {
        return;
      }
      setLoading(true);
      setError("");
      try {
        const payload = await api.listTasks(authToken, { status: filterValue });
        setTasks(payload.tasks || []);
      } catch (err) {
        setError(err.message || "Failed to load tasks.");
      } finally {
        setLoading(false);
      }
    },
    [api]
  );

  useEffect(() => {
    if (token) {
      loadTasks(token, statusFilter);
    }
  }, [token, statusFilter, loadTasks]);

  function handleAuthenticated(authPayload) {
    setToken(authPayload.token);
    setUser(authPayload.user);
    setError("");
  }

  async function handleLogout() {
    try {
      if (token) {
        await api.logout(token);
      }
    } finally {
      setToken("");
      setUser(null);
      setTasks([]);
    }
  }

  async function handleCreateTask(payload) {
    setError("");
    try {
      await api.createTask(token, payload);
      await loadTasks(token, statusFilter);
      return true;
    } catch (err) {
      setError(err.message || "Failed to create task.");
      return false;
    }
  }

  async function handleUpdateTask(taskId, patch) {
    setError("");
    try {
      await api.updateTask(token, taskId, patch);
      await loadTasks(token, statusFilter);
    } catch (err) {
      setError(err.message || "Failed to update task.");
    }
  }

  async function handleDeleteTask(taskId) {
    setError("");
    try {
      await api.deleteTask(token, taskId);
      await loadTasks(token, statusFilter);
    } catch (err) {
      setError(err.message || "Failed to delete task.");
    }
  }

  const counts = useMemo(() => summarizeTasks(tasks), [tasks]);

  return (
    <main className="container">
      <header className="topbar">
        <div>
          <p className="eyebrow">AGENTVCS PHASE 9 VALIDATION APP</p>
          <h1>Team Task Manager</h1>
        </div>
        {user ? (
          <div className="row">
            <span className="badge">Signed in as {user.display_name}</span>
            <button type="button" className="secondary" onClick={handleLogout}>
              Sign out
            </button>
          </div>
        ) : null}
      </header>

      {error ? (
        <div role="alert" className="alert">
          {error}
        </div>
      ) : null}

      {!user ? (
        <AuthForm api={api} onAuthenticated={handleAuthenticated} onError={setError} />
      ) : (
        <div className="workspace">
          <section className="summary">
            <div className="stat">
              <span>Visible</span>
              <strong>{counts.total}</strong>
            </div>
            <div className="stat">
              <span>Todo</span>
              <strong>{counts.todo}</strong>
            </div>
            <div className="stat">
              <span>In Progress</span>
              <strong>{counts.in_progress}</strong>
            </div>
            <div className="stat">
              <span>Done</span>
              <strong>{counts.done}</strong>
            </div>
          </section>

          <div className="grid">
            <TaskForm onCreate={handleCreateTask} disabled={loading} />
            <section className="card">
              <div className="row between">
                <h2>Tasks</h2>
                <select
                  aria-label="Filter by status"
                  value={statusFilter}
                  onChange={(e) => setStatusFilter(e.target.value)}
                >
                  <option value="">All statuses</option>
                  {TASK_STATUSES.map((item) => (
                    <option key={item} value={item}>
                      {item}
                    </option>
                  ))}
                </select>
              </div>
              {loading ? <p className="muted">Loading tasks...</p> : null}
              <TaskList tasks={tasks} onUpdate={handleUpdateTask} onDelete={handleDeleteTask} />
            </section>
          </div>
        </div>
      )}
    </main>
  );
}
