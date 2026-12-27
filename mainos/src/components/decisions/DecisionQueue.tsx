import { AlertTriangle, CalendarClock, ChevronRight, LockKeyhole } from "lucide-react";

import type { Decision, DecisionStatus } from "@/lib/api/client";
import { decisionStatusLabel } from "@/lib/decisions";

export type DecisionQueueFilter = "all" | "reassessment" | DecisionStatus;

const FILTERS: { value: DecisionQueueFilter; label: string }[] = [
  { value: "all", label: "全部" },
  { value: "reassessment", label: "需重评" },
  { value: "open", label: "待决定" },
  { value: "decided", label: "已决定" },
  { value: "retrospected", label: "已复盘" },
  { value: "archived", label: "已归档" },
];

export function DecisionQueue({
  decisions,
  selectedId,
  filter,
  loading,
  onFilter,
  onSelect,
}: {
  decisions: Decision[];
  selectedId: string | null;
  filter: DecisionQueueFilter;
  loading: boolean;
  onFilter: (filter: DecisionQueueFilter) => void;
  onSelect: (id: string) => void;
}) {
  return (
    <aside className="rounded-2xl border bg-card shadow-sm lg:sticky lg:top-4 lg:h-[calc(100vh-7rem)]">
      <div className="border-b px-4 py-4">
        <p className="font-mono text-[10px] uppercase tracking-[0.18em] text-muted-foreground">
          决策队列
        </p>
        <div className="mt-3 flex flex-wrap gap-1.5" aria-label="决策状态筛选">
          {FILTERS.map((item) => (
            <button
              key={item.value}
              type="button"
              onClick={() => onFilter(item.value)}
              className={`rounded-full px-2.5 py-1 text-xs transition-colors focus-visible:ring-2 focus-visible:ring-ring ${
                filter === item.value
                  ? "bg-slate-950 text-white dark:bg-amber-300 dark:text-slate-950"
                  : "bg-muted text-muted-foreground hover:text-foreground"
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>
      <div className="max-h-[calc(100vh-14rem)] space-y-1 overflow-y-auto p-2">
        {loading ? (
          <p className="px-3 py-10 text-center text-sm text-muted-foreground">正在读取决策…</p>
        ) : decisions.length === 0 ? (
          <div className="px-4 py-10 text-center">
            <p className="text-sm font-medium">当前队列为空</p>
            <p className="mt-1 text-xs leading-5 text-muted-foreground">
              新建一个需要证据和复盘的重要决定。
            </p>
          </div>
        ) : (
          decisions.map((decision) => (
            <button
              key={decision.id}
              type="button"
              onClick={() => onSelect(decision.id)}
              className={`group w-full rounded-xl border px-3 py-3 text-left transition-all focus-visible:ring-2 focus-visible:ring-ring ${
                selectedId === decision.id
                  ? "border-cyan-400 bg-cyan-50 shadow-sm dark:bg-cyan-950/20"
                  : "border-transparent hover:border-border hover:bg-muted/60"
              }`}
            >
              <div className="flex items-start gap-2">
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                    <span>{decisionStatusLabel(decision.status)}</span>
                    {decision.visibility === "private" && <LockKeyhole className="h-3 w-3" />}
                    {decision.needs_reassessment && (
                      <span className="inline-flex items-center gap-1 text-amber-700 dark:text-amber-300">
                        <AlertTriangle className="h-3 w-3" /> 需重评
                      </span>
                    )}
                  </div>
                  <h3 className="mt-1.5 truncate text-sm font-semibold">{decision.title}</h3>
                  <p className="mt-1 line-clamp-2 text-xs leading-5 text-muted-foreground">
                    {decision.question}
                  </p>
                  {decision.next_review_at && (
                    <p className="mt-2 flex items-center gap-1 font-mono text-[10px] text-muted-foreground">
                      <CalendarClock className="h-3 w-3" />
                      复盘 {new Date(decision.next_review_at).toLocaleDateString("zh-CN")}
                    </p>
                  )}
                </div>
                <ChevronRight className="mt-1 h-4 w-4 shrink-0 text-muted-foreground transition-transform group-hover:translate-x-0.5" />
              </div>
            </button>
          ))
        )}
      </div>
    </aside>
  );
}
