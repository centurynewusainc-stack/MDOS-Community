import { Link } from "@tanstack/react-router";
import { CalendarClock, Mail, CheckCircle2, AlertTriangle, ArrowRight } from "lucide-react";
import type { SecretaryOverview as Overview, SecretarySignal } from "@/lib/api/client";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";

const labels: Record<SecretarySignal["kind"], string> = {
  reply_needed: "等我回复",
  waiting_other: "等待对方",
  review_thread: "核对线程",
  meeting: "会前准备",
  conflict: "日程冲突",
  reminder: "提醒事项",
  completion_review: "核对完成",
  evidence_review: "证据需复核",
};
const automationLabels: Record<Overview["automation_status"], string> = {
  running: "本地自动更新已启动",
  disabled: "自动更新已关闭",
  local_model_required: "配置本地模型后可自动更新",
  not_running: "后台更新尚未启动，可手动准备和生成",
};

export function SecretaryOverview({
  data,
  onComplete,
  completing,
}: {
  data: Overview;
  onComplete: (actionId: string) => void;
  completing: boolean;
}) {
  const groups = [
    {
      title: "需要跟进的沟通",
      icon: Mail,
      kinds: ["reply_needed", "waiting_other", "review_thread"],
    },
    { title: "日程与提醒", icon: CalendarClock, kinds: ["meeting", "conflict", "reminder"] },
    { title: "工作结果复核", icon: CheckCircle2, kinds: ["completion_review", "evidence_review"] },
  ];
  return (
    <section aria-label="秘书跟进工作台" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
        <span>
          {automationLabels[data.automation_status]} · 后端运行期间每{" "}
          {Math.ceil(data.refresh_seconds / 60)} 分钟检查一批资料
        </span>
        <span>
          读取于 {new Date(data.generated_at).toLocaleTimeString()} · {data.timezone}
        </span>
      </div>
      <div className="grid gap-3 lg:grid-cols-3">
        {groups.map(({ title, icon: Icon, kinds }) => {
          const signals = data.signals.filter((item) => kinds.includes(item.kind));
          return (
            <Card key={title} className="border-border bg-card shadow-none">
              <CardContent className="p-4">
                <h2 className="mb-3 flex items-center gap-2 text-sm font-semibold">
                  <Icon className="h-4 w-4 text-primary" />
                  {title}
                  <Badge variant="secondary">{signals.length}</Badge>
                </h2>
                {!signals.length ? (
                  <p className="text-xs text-muted-foreground">
                    当前已同步、可访问的资料中暂无此类提示。
                  </p>
                ) : (
                  <div className="max-h-80 space-y-3 overflow-y-auto">
                    {signals.map((signal) => (
                      <article key={signal.id} className="rounded-lg border border-border p-3">
                        <div className="mb-1 flex items-start gap-2">
                          {signal.kind === "conflict" && (
                            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-destructive" />
                          )}
                          <span className="text-xs font-medium">{signal.title}</span>
                        </div>
                        <div className="text-[10px] text-muted-foreground">
                          {labels[signal.kind]}
                          {signal.occurred_at &&
                            ` · ${new Date(signal.occurred_at).toLocaleString()}`}
                        </div>
                        <p className="mt-2 text-xs leading-relaxed text-muted-foreground">
                          {signal.detail}
                        </p>
                        <div className="mt-2 flex flex-wrap gap-2">
                          {signal.document_ids.map((id, index) => (
                            <Button key={id} variant="outline" size="sm" asChild>
                              <Link to="/knowledge" search={{ document: id }}>
                                查看原文{signal.document_ids.length > 1 ? index + 1 : ""}
                              </Link>
                            </Button>
                          ))}
                          {signal.can_complete && signal.action_id && (
                            <Button
                              size="sm"
                              disabled={completing}
                              onClick={() => onComplete(signal.action_id!)}
                            >
                              确认行动完成
                            </Button>
                          )}
                        </div>
                      </article>
                    ))}
                  </div>
                )}
              </CardContent>
            </Card>
          );
        })}
      </div>
      <Card className="border-border bg-card shadow-none">
        <CardContent className="p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-semibold">
              七日工作复盘{" "}
              <span className="font-normal text-muted-foreground">
                {data.weekly_review.since} — {data.weekly_review.through}
              </span>
            </h2>
            <Badge variant="outline">事实汇总 · 非 AI 绩效评价</Badge>
          </div>
          <p className="mt-3 text-sm leading-relaxed">{data.weekly_review.summary}</p>
          <div className="mt-3 flex flex-wrap gap-2">
            <Button variant="outline" size="sm" asChild>
              <Link to="/memories">
                集中审核候选记忆
                <ArrowRight className="ml-1 h-3 w-3" />
              </Link>
            </Button>
            <Button variant="outline" size="sm" asChild>
              <Link to="/workflows">
                拆分与执行工作流
                <ArrowRight className="ml-1 h-3 w-3" />
              </Link>
            </Button>
            <Button variant="outline" size="sm" asChild>
              <Link to="/decisions">
                研究决策与复盘
                <ArrowRight className="ml-1 h-3 w-3" />
              </Link>
            </Button>
          </div>
          <ul className="mt-3 space-y-1 text-xs text-muted-foreground">
            {data.scope_notes.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        </CardContent>
      </Card>
    </section>
  );
}
