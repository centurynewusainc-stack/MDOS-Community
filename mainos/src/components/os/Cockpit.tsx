import { useEffect, useState } from "react";
import { useRouter } from "@tanstack/react-router";
import { cn } from "@/lib/utils";
import { useAuth } from "@/lib/auth/AuthProvider";
import {
  FileText,
  MessageSquare,
  Bot,
  Users,
  TrendingUp,
  ArrowRight,
  Sparkles,
  Target,
  Wallet,
  LineChart,
  Briefcase,
  CheckCircle2,
  AlertTriangle,
  Scale,
  Gauge,
} from "lucide-react";
import { agentAPI, analyticsAPI, dashboardAPI, type DashboardStats } from "@/lib/api/client";
import { useAICapability } from "@/lib/ai-capabilities-provider";
import { presentAICapability } from "@/lib/ai-capabilities";
import { cockpitHeroCopy } from "@/lib/cockpit-status";
import { MemoryPanel } from "@/components/os/MemoryPanel";
import { Markdown } from "@/components/ui/Markdown";

interface Insight {
  tone: "danger" | "warning" | "success";
  title: string;
  body: string;
  sources: string[];
  kind: string;
}

const agentMeta: Record<string, { icon: any; color: string; desc: string }> = {
  strategy: { icon: Target, color: "gold", desc: "SWOT · 商业模式 · 竞争分析" },
  finance: { icon: Wallet, color: "chart-4", desc: "成本 · 现金流 · 融资推演" },
  marketing: { icon: LineChart, color: "chart-1", desc: "研究 · 用户洞察 · 竞争情报" },
  sales: { icon: TrendingUp, color: "chart-2", desc: "客户画像 · 话术 · 商机评估" },
  legal: { icon: Scale, color: "chart-5", desc: "条款提炼 · 风险扫描" },
  general: { icon: Sparkles, color: "chart-3", desc: "基于企业知识训练" },
};

const insightMeta: Record<Insight["kind"], { icon: any; label: string }> = {
  project: { icon: AlertTriangle, label: "高风险" },
  task: { icon: AlertTriangle, label: "需关注" },
  knowledge: { icon: CheckCircle2, label: "机会" },
  execution: { icon: Gauge, label: "执行力" },
};

const toneMap = {
  danger: { bar: "bg-danger", chip: "bg-danger/10 text-danger border-danger/20" },
  warning: { bar: "bg-warning", chip: "bg-warning/15 text-warning border-warning/30" },
  success: { bar: "bg-success", chip: "bg-success/10 text-success border-success/20" },
};

export function Cockpit() {
  const { org } = useAuth();
  const aiCapability = useAICapability();
  const router = useRouter();
  const [stats, setStats] = useState<DashboardStats | null>(null);
  const [loading, setLoading] = useState(true);
  const [insights, setInsights] = useState<Insight[]>([]);

  useEffect(() => {
    if (!org) return;
    dashboardAPI
      .stats(org.id)
      .then(setStats)
      .catch(console.error)
      .finally(() => setLoading(false));
    analyticsAPI
      .insights(org.id)
      .then((d) => setInsights(d.insights))
      .catch(console.error);
  }, [org]);

  const completionRate =
    stats && stats.tasks > 0 ? Math.round((stats.tasks_done / stats.tasks) * 100) : 0;
  const aiLabel = aiCapability.capability
    ? presentAICapability(aiCapability.capability).label
    : aiCapability.status === "loading" || aiCapability.status === "idle"
      ? "AI 状态检测中"
      : "AI 状态暂不可用";
  const hero = cockpitHeroCopy({
    aiLabel,
    documentCount: stats?.documents ?? 0,
    messageCount: stats?.messages ?? 0,
    insightCount: insights.length,
  });

  if (loading) {
    return (
      <div className="flex-1 flex items-center justify-center">
        <div className="text-sm text-muted-foreground">Loading dashboard...</div>
      </div>
    );
  }

  const kpis = [
    {
      label: "知识库文档",
      value: stats?.documents || 0,
      unit: "篇",
      icon: FileText,
      color: "chart-1",
    },
    {
      label: "AI 对话",
      value: stats?.conversations || 0,
      unit: "次",
      icon: MessageSquare,
      color: "chart-2",
    },
    { label: "AI Agent", value: stats?.agents || 0, unit: "个", icon: Bot, color: "chart-3" },
    { label: "团队成员", value: stats?.members || 0, unit: "人", icon: Users, color: "chart-4" },
  ];

  return (
    <div className="flex-1 overflow-y-auto">
      {/* Hero */}
      <div className="relative border-b border-border">
        <div className="absolute inset-0 grid-bg opacity-60 pointer-events-none" />
        <div className="relative px-8 pt-8 pb-6">
          <div className="flex items-start justify-between gap-6">
            <div>
              <div className="inline-flex items-center gap-2 rounded-full border border-border bg-surface px-2.5 py-1 text-[11px] text-muted-foreground">
                <span
                  className={`h-1.5 w-1.5 rounded-full ${aiCapability.capability?.executable ? "bg-success pulse-dot" : "bg-muted-foreground"}`}
                />
                {hero.badge}
              </div>
              <h1 className="mt-4 font-display text-[42px] leading-[1.05] tracking-tight text-foreground">
                早上好。<span className="text-executive italic">这是今天需要你做的决策。</span>
              </h1>
              <p className="mt-3 max-w-2xl text-[14px] text-muted-foreground">{hero.summary}</p>
            </div>
          </div>

          {/* KPI cards */}
          <div className="mt-8 grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-4">
            {kpis.map((k) => (
              <div
                key={k.label}
                className="group relative overflow-hidden rounded-xl border border-border bg-card p-4 shadow-card hover:border-border-strong transition"
              >
                <div className="flex items-center justify-between">
                  <div className="text-[12px] text-muted-foreground">{k.label}</div>
                  <div
                    className={cn(
                      "flex h-8 w-8 items-center justify-center rounded-lg",
                      `bg-${k.color}/12`,
                    )}
                  >
                    <k.icon className={cn("h-4 w-4", `text-${k.color}`)} />
                  </div>
                </div>
                <div className="mt-3 flex items-baseline gap-1">
                  <span className="font-display text-[36px] leading-none tracking-tight">
                    {k.value}
                  </span>
                  <span className="text-[13px] text-muted-foreground">{k.unit}</span>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* Content grid */}
      <div className="px-8 py-8 space-y-8">
        {/* Continuous Memory — Today's Priorities */}
        <div className="xl:col-span-3">
          <MemoryPanel />
        </div>

        <div className="grid grid-cols-1 xl:grid-cols-3 gap-6">
          {/* AI Insights */}
          <section className="xl:col-span-2 space-y-4">
            <SectionHead
              eyebrow="经营提示"
              title="今日经营概览"
              hint="基于当前知识库与项目数据的规则汇总"
            />
            <div className="space-y-3">
              {insights.length === 0 && (
                <div className="rounded-xl border border-border bg-card p-6 text-center text-[13px] text-muted-foreground shadow-card">
                  暂无经营提示。补充知识库或项目数据后再刷新查看。
                </div>
              )}
              {insights.map((it) => {
                const t = toneMap[it.tone];
                const meta = insightMeta[it.kind] ?? insightMeta.execution;
                const Icon = meta.icon;
                return (
                  <article
                    key={it.title}
                    className="group relative overflow-hidden rounded-xl border border-border bg-card shadow-card"
                  >
                    <div className={cn("absolute inset-y-0 left-0 w-[3px]", t.bar)} />
                    <div className="p-5 pl-6">
                      <div className="flex items-center gap-2">
                        <span
                          className={cn(
                            "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10.5px] font-medium",
                            t.chip,
                          )}
                        >
                          <Icon className="h-3 w-3" /> {meta.label}
                        </span>
                      </div>
                      <h3 className="mt-3 text-[16px] font-semibold tracking-tight text-foreground">
                        {it.title}
                      </h3>
                      <Markdown content={it.body} compact className="mt-1.5" />
                      <div className="mt-3 flex flex-wrap items-center gap-1.5">
                        <span className="text-[10.5px] text-muted-foreground mr-1">依据：</span>
                        {it.sources.map((s) => (
                          <button
                            key={s}
                            onClick={() => router.navigate({ to: "/knowledge" })}
                            className="inline-flex items-center gap-1 rounded-md border border-border bg-surface-2 px-1.5 py-0.5 text-[10.5px] text-muted-foreground hover:text-foreground transition"
                          >
                            <FileText className="h-2.5 w-2.5" /> {s}
                          </button>
                        ))}
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>

            {/* Recent Documents */}
            <div className="pt-4">
              <SectionHead
                eyebrow="知识库"
                title="最近文档"
                hint={`${stats?.documents || 0} 篇文档`}
                action="查看全部"
                onAction={() => router.navigate({ to: "/knowledge" })}
              />
              <div className="mt-3 overflow-hidden rounded-xl border border-border bg-card shadow-card divide-y divide-border">
                {stats?.recent_documents.slice(0, 5).map((doc) => (
                  <button
                    key={doc.id}
                    onClick={() => router.navigate({ to: "/knowledge" })}
                    className="w-full flex items-center gap-3 px-4 py-3 hover:bg-surface-2 cursor-pointer transition text-left"
                  >
                    <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-chart-1/12">
                      <FileText className="h-4 w-4 text-chart-1" />
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="text-[13px] font-medium text-foreground truncate">
                        {doc.title}
                      </div>
                      <div className="text-[11px] text-muted-foreground">
                        {new Date(doc.updated_at).toLocaleDateString()}
                      </div>
                    </div>
                    <span className="text-[10.5px] px-1.5 py-0.5 rounded border border-border text-muted-foreground uppercase">
                      {doc.file_type}
                    </span>
                  </button>
                ))}
              </div>
            </div>
          </section>

          {/* Right side */}
          <section className="space-y-6">
            <div>
              <SectionHead
                eyebrow="Agent Center"
                title="常驻智能体"
                action="管理"
                onAction={() => router.navigate({ to: "/agents" })}
              />
              <div className="mt-3 grid grid-cols-2 gap-2.5">
                {(stats?.agents ?? 0) > 0 ? (
                  <AgentGrid orgId={org?.id || ""} />
                ) : (
                  <div className="col-span-2 rounded-xl border border-border bg-card p-4 text-center text-[12px] text-muted-foreground">
                    暂无智能体
                  </div>
                )}
              </div>
            </div>

            <div className="rounded-xl border border-border p-4 bg-[image:var(--gradient-executive)] text-white shadow-elevated overflow-hidden relative">
              <div className="absolute -right-6 -top-6 h-24 w-24 rounded-full bg-gold/30 blur-2xl" />
              <div className="relative">
                <div className="flex items-center gap-2 text-[11px] uppercase tracking-widest text-white/70">
                  <Briefcase className="h-3 w-3" /> 任务执行力
                </div>
                <div className="mt-3 flex items-end gap-2">
                  <div className="font-display text-[44px] leading-none">
                    {completionRate}
                    <span className="text-[18px] text-white/60">/100</span>
                  </div>
                </div>
                <div className="mt-1 text-[11.5px] text-white/70">
                  {stats ? `${stats.tasks_done}/${stats.tasks} 项任务已完成` : "暂无任务数据"}
                </div>
              </div>
            </div>

            <div className="rounded-xl border border-border bg-card shadow-card p-4">
              <div className="flex items-center gap-2 text-[12px] text-muted-foreground">
                <MessageSquare className="h-3.5 w-3.5" /> 最近 AI 对话
              </div>
              <div className="mt-3 space-y-2.5">
                {(stats?.recent_conversations ?? []).slice(0, 4).map((c) => (
                  <button
                    key={c.id}
                    onClick={() => router.navigate({ to: "/" })}
                    className="block w-full text-left"
                  >
                    <div className="truncate text-[12.5px] font-medium text-foreground">
                      {c.title}
                    </div>
                    <div className="text-[10.5px] text-muted-foreground">
                      {c.updated_at ? new Date(c.updated_at).toLocaleString() : ""}
                    </div>
                  </button>
                ))}
                {(stats?.recent_conversations ?? []).length === 0 && (
                  <div className="text-[12px] text-muted-foreground">暂无对话记录</div>
                )}
              </div>
            </div>
          </section>
        </div>
        {/* inner grid */}
      </div>
      {/* outer content */}
    </div>
  );
}

function SectionHead({
  eyebrow,
  title,
  hint,
  action,
  onAction,
}: {
  eyebrow: string;
  title: string;
  hint?: string;
  action?: string;
  onAction?: () => void;
}) {
  return (
    <div className="flex items-end justify-between">
      <div>
        <div className="text-[10.5px] font-semibold uppercase tracking-[0.14em] text-gold">
          {eyebrow}
        </div>
        <h2 className="mt-1 font-display text-[22px] leading-none tracking-tight">{title}</h2>
        {hint && <div className="mt-1 text-[11.5px] text-muted-foreground">{hint}</div>}
      </div>
      {action && (
        <button
          onClick={onAction}
          className="inline-flex items-center gap-1 text-[12px] text-muted-foreground hover:text-foreground transition"
        >
          {action} <ArrowRight className="h-3 w-3" />
        </button>
      )}
    </div>
  );
}

function AgentGrid({ orgId }: { orgId: string }) {
  const router = useRouter();
  const [agents, setAgents] = useState<any[]>([]);
  useEffect(() => {
    if (!orgId) return;
    agentAPI.list(orgId).then(setAgents).catch(console.error);
  }, [orgId]);
  const shown = agents.slice(0, 6);
  return (
    <div className="col-span-2 grid grid-cols-2 gap-2.5">
      {shown.map((a) => {
        const meta = agentMeta[a.category] ?? agentMeta.general;
        const Icon = meta.icon;
        return (
          <button
            key={a.id}
            onClick={() => router.navigate({ to: "/agents" })}
            className="group relative rounded-xl border border-border bg-card p-3 text-left transition hover:border-border-strong shadow-card"
          >
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-[image:var(--gradient-gold)]">
              <Icon className="h-4 w-4 text-gold-foreground" />
            </div>
            <div className="mt-2.5 text-[13px] font-semibold text-foreground">{a.name}</div>
            <div className="mt-0.5 text-[11px] leading-snug text-muted-foreground line-clamp-2">
              {meta.desc}
            </div>
          </button>
        );
      })}
    </div>
  );
}
