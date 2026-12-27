export type KanbanTask = {
  id: string;
  status: string;
  order_index?: number;
};

export type DragPlan<Task extends KanbanTask> = {
  taskId: string;
  fromStatus: string;
  targetStatus: string;
  targetIndex: number;
  statusChanged: boolean;
  before: Task[];
  after: Task[];
  targetLaneIds: string[];
};

function reindex<Task extends KanbanTask>(tasks: Task[]): Task[] {
  const nextIndex = new Map<string, number>();
  return tasks.map((task) => {
    const index = nextIndex.get(task.status) ?? 0;
    nextIndex.set(task.status, index + 1);
    return { ...task, order_index: index };
  });
}

export function planTaskDrop<Task extends KanbanTask>(
  tasks: Task[],
  taskId: string,
  targetStatus: string,
  targetIndex: number,
): DragPlan<Task> {
  const moving = tasks.find((task) => task.id === taskId);
  if (!moving) throw new Error("Task not found");

  const before = tasks.map((task) => ({ ...task }));
  const remaining = tasks.filter((task) => task.id !== taskId).map((task) => ({ ...task }));
  const originalLane = tasks.filter((task) => task.status === moving.status);
  const originalIndex = originalLane.findIndex((task) => task.id === taskId);
  let resolvedTargetIndex = Math.max(0, targetIndex);
  if (moving.status === targetStatus && originalIndex >= 0 && originalIndex < resolvedTargetIndex) {
    resolvedTargetIndex -= 1;
  }

  const targetLane = remaining.filter((task) => task.status === targetStatus);
  resolvedTargetIndex = Math.min(resolvedTargetIndex, targetLane.length);
  const beforeTarget = targetLane[resolvedTargetIndex];
  let insertionIndex = remaining.length;
  if (beforeTarget) {
    insertionIndex = remaining.findIndex((task) => task.id === beforeTarget.id);
  } else if (targetLane.length > 0) {
    insertionIndex =
      remaining.findIndex((task) => task.id === targetLane[targetLane.length - 1].id) + 1;
  }

  const moved = { ...moving, status: targetStatus };
  remaining.splice(insertionIndex, 0, moved);
  const after = reindex(remaining);
  return {
    taskId,
    fromStatus: moving.status,
    targetStatus,
    targetIndex: resolvedTargetIndex,
    statusChanged: moving.status !== targetStatus,
    before,
    after,
    targetLaneIds: after.filter((task) => task.status === targetStatus).map((task) => task.id),
  };
}

export function applyDragPlan<Task extends KanbanTask>(
  _tasks: Task[],
  plan: DragPlan<Task>,
): Task[] {
  return plan.after.map((task) => ({ ...task }));
}

export function rollbackDragPlan<Task extends KanbanTask>(
  _tasks: Task[],
  plan: DragPlan<Task>,
): Task[] {
  return plan.before.map((task) => ({ ...task }));
}
