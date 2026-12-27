import { Bot, CheckCircle2, FileCheck2, GitCommitHorizontal, History } from "lucide-react";

import type { DecisionTimelineEvent } from "@/lib/api/client";

const EVENT_LABELS: Record<string, string> = {
  created: "创建决策",
  updated: "更新决策",
  evidence_attached: "挂接证据",
  evidence_detached: "移除证据",
  assumption_added: "新增假设",
  assumption_resolved: "处理假设",
  option_added: "新增方案",
  option_updated: "更新方案",
  analysis_generated: "生成 AI 分析草稿",
  decided: "人工做出决定",
  follow_up_completed: "完成跟进",
  retrospected: "追加复盘",
  archived: "归档决策",
};

function EventIcon({ type }: { type: string }) {
  if (type === "analysis_generated") return <Bot className="h-3.5 w-3.5" />;
  if (type === "decided") return <CheckCircle2 className="h-3.5 w-3.5" />;
  if (type.includes("evidence")) return <FileCheck2 className="h-3.5 w-3.5" />;
  return <GitCommitHorizontal className="h-3.5 w-3.5" />;
}

export function DecisionTimeline({ events }: { events: DecisionTimelineEvent[] }) {
  return (
    <section>
      <div className="mb-3 flex items-center gap-2">
        <History className="h-4 w-4" />
        <h3 className="text-sm font-semibold">审计时间线</h3>
      </div>
      {events.length === 0 ? (
        <p className="rounded-lg border border-dashed px-3 py-6 text-center text-xs text-muted-foreground">
          暂无事件
        </p>
      ) : (
        <ol className="relative ml-2 border-l pl-4">
          {events.map((event) => (
            <li key={event.id} className="relative pb-4 last:pb-0">
              <span className="absolute -left-[25px] top-0.5 grid h-5 w-5 place-items-center rounded-full border bg-background text-muted-foreground">
                <EventIcon type={event.event_type} />
              </span>
              <p className="text-xs font-medium">
                {EVENT_LABELS[event.event_type] ?? event.event_type}
              </p>
              <p className="mt-0.5 font-mono text-[10px] text-muted-foreground">
                v{event.decision_version}
                {event.created_at ? ` · ${new Date(event.created_at).toLocaleString("zh-CN")}` : ""}
              </p>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
