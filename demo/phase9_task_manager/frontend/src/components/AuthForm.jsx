import { useState } from "react";

export function AuthForm({ api, onAuthenticated, onError }) {
  const [mode, setMode] = useState("login");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(event) {
    event.preventDefault();
    onError("");
    setSubmitting(true);
    try {
      const result =
        mode === "register"
          ? await api.register({ username, password, displayName })
          : await api.login({ username, password });
      onAuthenticated(result);
    } catch (err) {
      onError(err.message || "Authentication failed.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <section className="card auth-card">
      <div className="tabs">
        <button
          type="button"
          className={mode === "login" ? "active" : "secondary"}
          onClick={() => setMode("login")}
        >
          Login
        </button>
        <button
          type="button"
          className={mode === "register" ? "active" : "secondary"}
          onClick={() => setMode("register")}
        >
          Register
        </button>
      </div>
      <form onSubmit={handleSubmit} className="stack">
        <label>
          Username
          <input
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            required
            minLength={3}
            placeholder="alice"
          />
        </label>
        {mode === "register" ? (
          <label>
            Display name
            <input
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              placeholder="Alice"
            />
          </label>
        ) : null}
        <label>
          Password
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
            minLength={mode === "register" ? 8 : 1}
            placeholder="Minimum 8 characters"
          />
        </label>
        <button type="submit" disabled={submitting}>
          {submitting ? "Working..." : mode === "register" ? "Create account" : "Sign in"}
        </button>
      </form>
    </section>
  );
}
