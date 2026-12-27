import { useEffect, useState } from "react";
import { useRouter } from "@tanstack/react-router";
import { cn } from "@/lib/utils";
import { useAuth } from "@/lib/auth/AuthProvider";
import {
  AlertTriangle,
  Clock,
  CheckCircle2,
  Lightbulb,
  CalendarClock,
  ShieldAlert,
  Target,
  ArrowRight,
  Zap,
} from "lucide-react";
import { memoryAPI, type Memory, type RiskOpportunityOverview } from "@/lib/api/client";

type PriorityItem = {
  memory: Memory;
  kind: "deadline" | "risk" | "decision" | "opportunity";
  urgency: number; // higher = more urgent
};

const kindMeta: Record<
  PriorityItem["kind"],
  { icon: any; label: string; bar: string; chip: string }
> = {
  deadline: {
    icon: CalendarClock,
    label: "承诺到期",
    bar: "bg-danger",
    chip: "bg-danger/10 text-danger border-danger/20",
  },
  risk: {
    icon: ShieldAlert,
    label: "风险预警",
    bar: "bg-warning",
    chip: "bg-warning/15 text-warning border-warning/30",
  },
  decision: {
    icon: Target,
    label: "待决策",
    bar: "bg-chart-3",
    chip: "bg-chart-3/10 text-chart-3 border-chart-3/20",
  },
  opportunity: {
    icon: Lightbulb,
    label: "机会",
    bar: "bg-success",
    chip: "bg-success/10 text-success border-success/20",
  },
};

function computeUrgency(m: Memory): number {
  let score = 0;
  if (m.deadline) {
    const daysLeft = Math.ceil((new Date(m.deadline).getTime() - Date.now()) / 86400000);
    if (daysLeft <= 0) score += 100;
    else if (daysLeft <= 1) score += 80;
    else if (daysLeft <= 3) score += 60;
    else if (daysLeft <= 7) score += 40;
  }
  score += m.confidence * 20;
  return score;
}

function deadlineLabel(deadline: string): string {
  const days = Math.ceil((new Date(deadline).getTime() - Date.now()) / 86400000);
  if (days <= 0) return "已过期";
  if (days === 1) return "明天到期";
  if (days <= 7) return `${days} 天后到期`;
  return `${days} 天后`;
}

function deadlineColor(deadline: string): string {
  const days = Math.ceil((new Date(deadline).getTime() - Date.now()) / 86400000);
  if (days <= 0) return "text-danger";
  if (days <= 1) return "text-danger";
  if (days <= 3) return "text-warning";
  return "text-muted-foreground";
}

function MemoryCard({ item }: { item: PriorityItem }) {
  const meta = kindMeta[item.kind];
  const Icon = meta.icon;
  const m = item.memory;

  return (
    <article className="group relative overflow-hidden rounded-xl border border-border bg-card shadow-card">
      <div className={cn("absolute inset-y-0 left-0 w-[3px]", meta.bar)} />
      <div className="p-4 pl-5">
        <div className="flex items-center justify-between gap-2">
          <span
            className={cn(
              "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10.5px] font-medium",
              meta.chip,
            )}
          >
            <Icon className="h-3 w-3" /> {meta.label}
          </span>
          {m.deadline && item.kind === "deadline" && (
            <span className={cn("text-[11px] font-semibold", deadlineColor(m.deadline))}>
              {deadlineLabel(m.deadline)}
            </span>
          )}
        </div>
        <h4 className="mt-2 text-[13.5px] font-semibold leading-snug text-foreground line-clamp-2">
          {m.title}
        </h4>
        {m.content && (
          <p className="mt-1 text-[12px] leading-relaxed text-muted-foreground line-clamp-2">
            {m.content}
          </p>
        )}
        <div className="mt-2 flex flex-wrap items-center gap-1.5">
          {m.related_person && (
            <span className="inline-flex items-center rounded-md border border-border bg-surface-2 px-1.5 py-0.5 text-[10px] text-muted-foreground">
              👤 {m.related_person}
            </span>
          )}
          {m.related_project && (
            <span className="inline-flex items-center rounded-md border border-border bg-surface-2 px-1.5 py-0.5 text-[10px] text-muted-foreground">
              📁 {m.related_project}
            </span>
          )}
          {m.related_organization && (
            <span className="inline-flex items-center rounded-md border border-border bg-surface-2 px-1.5 py-0.5 text-[10px] text-muted-foreground">
              🏢 {m.related_organization}
            </span>
          )}
          <span className="text-[10px] text-muted-foreground/60 ml-auto">
            置信度 {Math.round(m.confidence * 100)}%
          </span>
        </div>
      </div>
    </article>
  );
}

function StatCard({
  label,
  value,
  icon: Icon,
  color,
}: {
  label: string;
  value: number | string;
  icon: any;
  color: string;
}) {
  return (
    <div className="flex items-center gap-3 rounded-xl border border-border bg-card p-3 shadow-card">
      <div
        className={cn(
          "flex h-9 w-9 shrink-0 items-center justify-center rounded-lg",
          `bg-${color}/12`,
        )}
      >
        <Icon className={cn("h-4 w-4", `text-${color}`)} />
      </div>
      <div>
        <div className="text-[11px] text-muted-foreground">{label}</div>
        <div className="font-display text-[22px] leading-none tracking-tight">{value}</div>
      </div>
    </div>
  );
}

export function MemoryPanel() {
  const { org } = useAuth();
  const router = useRouter();
  const [priorities, setPriorities] = useState<PriorityItem[]>([]);
  const [stats, setStats] = useState<{
    total: number;
    confirmed: number;
    pending: number;
  } | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!org) return;

    let cancelled = false;

    async function load() {
      try {
        const [deadlinesRes, graphRes, statsRes] = await Promise.allSettled([
          memoryAPI.deadlines(org!.id, 14),
          memoryAPI.riskOverview(org!.id),
          memoryAPI.stats(org!.id),
        ]);

        if (cancelled) return;

        const items: PriorityItem[] = [];

        // Deadline memories → highest priority
        if (deadlinesRes.status === "fulfilled") {
          for (const m of deadlinesRes.value.items) {
            items.push({
              memory: m,
              kind: "deadline",
              urgency: computeUrgency(m),
            });
          }
        }

        // Risk / opportunity / decision
        if (graphRes.status === "fulfilled") {
          const ov = graphRes.value as RiskOpportunityOverview;
          for (const m of ov.risks) {
            items.push({ memory: m, kind: "risk", urgency: computeUrgency(m) + 30 });
          }
          for (const m of ov.pending_decisions) {
            items.push({ memory: m, kind: "decision", urgency: computeUrgency(m) + 20 });
          }
          for (const m of ov.opportunities.slice(0, 2)) {
            items.push({ memory: m, kind: "opportunity", urgency: computeUrgency(m) + 10 });
          }
        }

        // Deduplicate by id and sort
        const seen = new Set<string>();
        const deduped = items
          .filter((it) => {
            if (seen.has(it.memory.id)) return false;
            seen.add(it.memory.id);
            return true;
          })
          .sort((a, b) => b.urgency - a.urgency)
          .slice(0, 5);

        setPriorities(deduped);

        // Stats
        if (statsRes.status === "fulfilled") {
          const s = statsRes.value;
          setStats({
            total: s.total,
            confirmed: s.by_status?.confirmed ?? 0,
            pending: s.by_status?.candidate ?? 0,
          });
        }
      } catch (err) {
        console.error("MemoryPanel load error:", err);
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    load();
    return () => {
      cancelled = true;
    };
  }, [org]);

  if (loading) {
    return (
      <section>
        <div className="flex items-end justify-between">
          <div>
            <div className="text-[10.5px] font-semibold uppercase tracking-[0.14em] text-gold">
              连续记忆
            </div>
            <h2 className="mt-1 font-display text-[22px] leading-none tracking-tight">今日重点</h2>
          </div>
        </div>
        <div className="mt-4 space-y-3">
          {[1, 2, 3].map((i) => (
            <div
              key={i}
              className="h-[90px] animate-pulse rounded-xl border border-border bg-card/60"
            />
          ))}
        </div>
      </section>
    );
  }

  // No memories at all → empty state
  if (!stats || stats.total === 0) {
    return (
      <section>
        <div className="flex items-end justify-between">
          <div>
            <div className="text-[10.5px] font-semibold uppercase tracking-[0.14em] text-gold">
              连续记忆
            </div>
            <h2 className="mt-1 font-display text-[22px] leading-none tracking-tight">今日重点</h2>
          </div>
        </div>
        <div className="mt-4 rounded-xl border border-border bg-card p-6 text-center shadow-card">
          <div className="flex justify-center">
            <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-chart-3/10">
              <Zap className="h-6 w-6 text-chart-3" />
            </div>
          </div>
          <p className="mt-3 text-[13px] text-muted-foreground">
            暂无记忆数据。先连接文档源并在每日行动页准备；AI 启用时只生成待审核候选。
          </p>
          <button
            onClick={() => router.navigate({ to: "/knowledge" })}
            className="mt-3 inline-flex items-center gap-1 text-[12px] text-gold hover:text-gold/80 transition"
          >
            打开知识库 <ArrowRight className="h-3 w-3" />
          </button>
        </div>
      </section>
    );
  }

  return (
    <section>
      <div className="flex items-end justify-between">
        <div>
          <div className="text-[10.5px] font-semibold uppercase tracking-[0.14em] text-gold">
            连续记忆
          </div>
          <h2 className="mt-1 font-display text-[22px] leading-none tracking-tight">今日重点</h2>
          <div className="mt-1 text-[11.5px] text-muted-foreground">
            基于 {stats.total} 条记忆的综合分析
          </div>
        </div>
      </div>

      {/* Mini stats row */}
      <div className="mt-4 grid grid-cols-3 gap-2.5">
        <StatCard label="正式记忆" value={stats.confirmed} icon={CheckCircle2} color="chart-1" />
        <StatCard label="待确认" value={stats.pending} icon={Clock} color="chart-4" />
        <StatCard label="总记忆" value={stats.total} icon={Zap} color="chart-3" />
      </div>

      {/* Priority cards */}
      <div className="mt-4 space-y-3">
        {priorities.length > 0 ? (
          priorities.map((item) => <MemoryCard key={item.memory.id} item={item} />)
        ) : (
          <div className="rounded-xl border border-border bg-card p-5 text-center text-[13px] text-muted-foreground shadow-card">
            <CheckCircle2 className="mx-auto h-5 w-5 text-success mb-2" />
            当前没有紧急事项，一切按计划推进。
          </div>
        )}
      </div>

      {priorities.length > 0 && (
        <button
          onClick={() => router.navigate({ to: "/knowledge" })}
          className="mt-3 inline-flex items-center gap-1 text-[12px] text-muted-foreground hover:text-foreground transition ml-auto"
        >
          查看全部记忆 <ArrowRight className="h-3 w-3" />
        </button>
      )}
    </section>
  );
}
