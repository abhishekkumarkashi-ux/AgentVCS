import { useState } from "react";
import { TASK_STATUSES } from "../api/client.js";

export function TaskForm({ onCreate, disabled = false }) {
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [status, setStatus] = useState("todo");

  async function handleSubmit(event) {
    event.preventDefault();
    if (!title.trim()) {
      return;
    }
    const created = await onCreate({
      title: title.trim(),
      description: description.trim(),
      status,
    });
    if (created) {
      setTitle("");
      setDescription("");
      setStatus("todo");
    }
  }

  return (
    <form className="card stack" onSubmit={handleSubmit}>
      <h2>New Task</h2>
      <label>
        Title
        <input
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          required
          placeholder="Implement API validation"
        />
      </label>
      <label>
        Description
        <textarea
          rows={2}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          placeholder="Acceptance notes"
        />
      </label>
      <label>
        Initial status
        <select value={status} onChange={(e) => setStatus(e.target.value)}>
          {TASK_STATUSES.map((item) => (
            <option key={item} value={item}>
              {item}
            </option>
          ))}
        </select>
      </label>
      <button type="submit" disabled={disabled}>
        Add Task
      </button>
    </form>
  );
}
