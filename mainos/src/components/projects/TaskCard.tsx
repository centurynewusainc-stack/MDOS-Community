import { cn } from "@/lib/utils";
import type { ProjectTask } from "@/lib/api/client";
import { Avatar, AvatarStack } from "./Avatar";
import { Markdown } from "@/components/ui/Markdown";
import {
  CalendarDays,
  MessageSquare,
  Paperclip,
  CheckSquare,
  FileText,
  GripVertical,
} from "lucide-react";

const priorityStyle: Record<ProjectTask["priority"], string> = {
  P0: "bg-danger/10 text-danger border-danger/30",
  P1: "bg-gold/15 text-gold border-gold/30",
  P2: "bg-chart-1/10 text-chart-1 border-chart-1/30",
  P3: "bg-muted text-muted-foreground border-border",
};

export function TaskCard({
  task,
  onOpen,
  onDragStart,
  onDragEnd,
}: {
  task: ProjectTask;
  onOpen: (task: ProjectTask) => void;
  onDragStart?: (task: ProjectTask) => void;
  onDragEnd?: () => void;
}) {
  const reviewerNames = task.reviewer_names ?? [];

  return (
    <article
      draggable
      onDragStart={(e) => {
        e.dataTransfer.setData("text/plain", task.id);
        e.dataTransfer.effectAllowed = "move";
        onDragStart?.(task);
      }}
      onDragEnd={onDragEnd}
      onClick={() => onOpen(task)}
      className="group rounded-lg border border-border bg-surface p-3 shadow-card hover:shadow-elevated hover:border-border-strong transition cursor-pointer"
    >
      <div className="flex items-start gap-1.5">
        <GripVertical className="h-3.5 w-3.5 text-muted-foreground/40 mt-0.5 opacity-0 group-hover:opacity-100 transition" />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5 mb-1.5">
            <span
              className={cn(
                "inline-flex items-center rounded border px-1.5 py-0 text-[10px] font-semibold tabular-nums",
                priorityStyle[task.priority],
              )}
            >
              {task.priority}
            </span>
            {(task.tags ?? []).slice(0, 2).map((t) => (
              <span key={t} className="text-[10.5px] text-muted-foreground">
                #{t}
              </span>
            ))}
          </div>

          <h4 className="text-[13px] font-medium leading-snug text-foreground">{task.title}</h4>

          {task.description && <Markdown content={task.description} compact className="mt-1" />}

          {task.progress > 0 && task.progress < 100 && (
            <div className="mt-2.5">
              <div className="flex items-center justify-between text-[10px] text-muted-foreground mb-1">
                <span>进度</span>
                <span className="tabular-nums text-foreground">{task.progress}%</span>
              </div>
              <div className="h-1 w-full overflow-hidden rounded-full bg-muted">
                <div
                  className="h-full rounded-full bg-[image:var(--gradient-gold)]"
                  style={{ width: `${task.progress}%` }}
                />
              </div>
            </div>
          )}

          {task.linked_docs && task.linked_docs.length > 0 && (
            <div className="mt-2 flex items-center gap-1.5 rounded-md bg-surface-2 px-2 py-1 text-[11px] text-muted-foreground">
              <FileText className="h-3 w-3 text-gold" />
              <span className="truncate">{task.linked_docs[0]}</span>
            </div>
          )}

          <div className="mt-3 flex items-center justify-between">
            <div className="flex items-center gap-3 text-[11px] text-muted-foreground">
              <span className="inline-flex items-center gap-1">
                <CalendarDays className="h-3 w-3" />
                {task.due_label ?? "—"}
              </span>
              {task.subtasks && (
                <span className="inline-flex items-center gap-1">
                  <CheckSquare className="h-3 w-3" />
                  {task.subtasks.done}/{task.subtasks.total}
                </span>
              )}
              {task.comments > 0 && (
                <span className="inline-flex items-center gap-1">
                  <MessageSquare className="h-3 w-3" />
                  {task.comments}
                  {(task.unread_comments ?? 0) > 0 && (
                    <span className="inline-flex items-center rounded-full bg-gold/20 px-1.5 py-0 text-[9.5px] font-bold leading-3 text-gold">
                      {(task.unread_comments ?? 0) > 99 ? "99+" : task.unread_comments}
                    </span>
                  )}
                </span>
              )}
              {task.attachments > 0 && (
                <span className="inline-flex items-center gap-1">
                  <Paperclip className="h-3 w-3" />
                  {task.attachments}
                </span>
              )}
            </div>
            <div className="flex items-center gap-1">
              {reviewerNames.length > 0 && <AvatarStack names={reviewerNames} max={2} size="xs" />}
              {task.assignee_name && <Avatar name={task.assignee_name} size="sm" />}
            </div>
          </div>
        </div>
      </div>
    </article>
  );
}
