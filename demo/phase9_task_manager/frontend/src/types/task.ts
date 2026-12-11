export type TaskStatus = "todo" | "in_progress" | "done";

export type TaskPriority = "low" | "medium" | "high" | { level: string; weight: number };

export interface TaskRecord {
  id: number;
  title: string;
  description: string;
  status: TaskStatus;
  priority?: TaskPriority;
  owner_id?: number;
  owner_username: string;
  created_at?: string;
  updated_at: string;
}

export interface TaskListResponse {
  tasks: TaskRecord[];
  total: number;
}

export function formatPriorityLabel(priority?: TaskPriority): string {
  if (!priority) {
    return "medium";
  }
  if (typeof priority === "string") {
    return priority;
  }
  return `${priority.level} (${priority.weight})`;
}
