import { formatPriorityLabel, type TaskPriority } from "../types/task.ts";

export interface TaskPriorityBadgeProps {
  priority?: TaskPriority;
}

export function TaskPriorityBadge({ priority }: TaskPriorityBadgeProps) {
  const label = formatPriorityLabel(priority);
  return <span className="pill">{`Priority: ${label}`}</span>;
}
