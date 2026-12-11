import { useState } from "react";
import { TASK_STATUSES } from "../api/client.js";
import { TaskPriorityBadge } from "./TaskPriorityBadge.tsx";

function TaskItem({ task, onUpdate, onDelete }) {
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(task.title);
  const [description, setDescription] = useState(task.description);

  async function saveEdit(event) {
    event.preventDefault();
    await onUpdate(task.id, { title, description });
    setEditing(false);
  }

  return (
    <li className="task-item">
      {editing ? (
        <form onSubmit={saveEdit} className="stack">
          <input value={title} onChange={(e) => setTitle(e.target.value)} required />
          <textarea rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
          <div className="row">
            <button type="submit">Save</button>
            <button type="button" className="secondary" onClick={() => setEditing(false)}>
              Cancel
            </button>
          </div>
        </form>
      ) : (
        <div className="task-row">
          <div>
            <strong>{task.title}</strong>
            <TaskPriorityBadge priority={task.priority} />
            <p className="muted">{task.description || "No description"}</p>
            <small className="meta">
              Owner: {task.owner_username} | Updated: {task.updated_at}
            </small>
          </div>
          <div className="task-actions">
            <select
              aria-label={`Status for ${task.title}`}
              value={task.status}
              onChange={(e) => onUpdate(task.id, { status: e.target.value })}
            >
              {TASK_STATUSES.map((item) => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
            </select>
            <button type="button" className="secondary" onClick={() => setEditing(true)}>
              Edit
            </button>
            <button type="button" className="danger" onClick={() => onDelete(task.id)}>
              Delete
            </button>
          </div>
        </div>
      )}
    </li>
  );
}

export function TaskList({ tasks, onUpdate, onDelete }) {
  if (!tasks.length) {
    return <p className="muted">No tasks match the current filter.</p>;
  }
  return (
    <ul className="task-list">
      {tasks.map((task) => (
        <TaskItem key={task.id} task={task} onUpdate={onUpdate} onDelete={onDelete} />
      ))}
    </ul>
  );
}
