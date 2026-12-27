import { createFileRoute, useRouter } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { Sidebar } from "@/components/os/Sidebar";
import { TopBar } from "@/components/os/TopBar";
import { cn } from "@/lib/utils";
import {
  FileText,
  MessageSquare,
  Users,
  Briefcase,
  Layers,
  Calendar,
  CheckCircle2,
  Sparkles,
  TrendingUp,
  Activity,
  Bot,
} from "lucide-react";
import { useAuth } from "@/lib/auth/AuthProvider";
import { analyticsAPI, type AnalyticsOverview, type BusinessMetric } from "@/lib/api/client";
import { Markdown } from "@/components/ui/Markdown";

export const Route = createFileRoute("/analytics/")({
  component: AnalyticsPage,
  head: () => ({
    meta: [
      { title: "数据分析 · MDOS" },
      {
        name: "description",
        content: "企业数据分析中心：知识资产、项目任务、AI 使用等多维度数据洞察。",
      },
    ],
  }),
});

const healthColor = { on_track: "bg-success", at_risk: "bg-gold", off_track: "bg-danger" } as const;

function AnalyticsPage() {
  const { org, user, loading } = useAuth();
  const router = useRouter();
  const [data, setData] = useState<AnalyticsOverview | null>(null);
  const [llmInsight, setLlmInsight] = useState("");
  const [insightLoading, setInsightLoading] = useState(false);
  const [metrics, setMetrics] = useState<BusinessMetric[]>([]);
  const [metricSaving, setMetricSaving] = useState(false);
  const [metricDraft, setMetricDraft] = useState({
    metric_key: "revenue",
    label: "营收",
    value: "",
    unit: "元",
    period: "本月",
  });

  const generateInsight = async () => {
    if (!org || insightLoading) return;
    setInsightLoading(true);
    setLlmInsight("");
    try {
      const res = await analyticsAPI.llmInsight(org.id);
      setLlmInsight(res.content);
    } catch (e: any) {
      setLlmInsight("生成失败，请稍后重试");
    } finally {
      setInsightLoading(false);
    }
  };

  useEffect(() => {
    if (loading) return;
    if (!user) {
      router.navigate({ to: "/login" });
      return;
    }
    if (!org) return;
    Promise.all([analyticsAPI.overview(org.id), analyticsAPI.businessMetrics(org.id)])
      .then(([overview, businessMetrics]) => {
        setData(overview);
        setMetrics(businessMetrics.items);
      })
      .catch(console.error);
  }, [loading, org, router, user]);

  if (loading) {
    return (
      <div className="flex h-screen items-center justify-center bg-background">
        <div className="text-sm text-muted-foreground">Loading...</div>
      </div>
    );
  }

  if (!user || !org) return null;

  const saveMetric = async () => {
    if (!metricDraft.label.trim() || !metricDraft.value.trim() || metricSaving) return;
    setMetricSaving(true);
    try {
      const saved = await analyticsAPI.createBusinessMetric(org.id, {
        ...metricDraft,
        value: Number(metricDraft.value),
      });
      setMetrics((current) => [saved, ...current]);
      setMetricDraft((current) => ({ ...current, value: "" }));
    } finally {
      setMetricSaving(false);
    }
  };

  const k = data?.kpis;
  const kpis = [
    {
      label: "知识文档",
      value: String(k?.documents ?? "—"),
      unit: "篇",
      delta: k ? `${k.comments} 条批注` : "—",
      up: true,
      icon: FileText,
      color: "chart-1",
    },
    {
      label: "AI 对话",
      value: String(k?.messages ?? "—"),
      unit: "条",
      delta: k ? `${k.conversations} 个会话` : "—",
      up: true,
      icon: MessageSquare,
      color: "chart-2",
    },
    {
      label: "在跑项目",
      value: String(k?.projects ?? "—"),
      unit: "个",
      delta: k ? `${k.tasks} 项任务` : "—",
      up: true,
      icon: Briefcase,
      color: "chart-3",
    },
    {
      label: "团队成员",
      value: String(k?.members ?? "—"),
      unit: "人",
      delta: k ? `${k.agents} 位 AI 顾问` : "—",
      up: true,
      icon: Users,
      color: "chart-4",
    },
  ];

  const maxStatus = Math.max(1, ...(data?.task_status.map((s) => s.count) ?? [1]));
  const maxPriority = Math.max(1, ...(data?.task_priority.map((s) => s.count) ?? [1]));
  const maxActivity = Math.max(1, ...(data?.activity.map((a) => a.count) ?? [1]));

  return (
    <div className="flex h-screen w-full overflow-hidden bg-background">
      <Sidebar />
      <div className="flex flex-1 flex-col min-w-0">
        <TopBar />
        <div className="flex-1 overflow-y-auto">
          <div className="border-b border-border px-8 pt-8 pb-6">
            <div className="flex items-start justify-between">
              <div>
                <div className="text-[10.5px] font-semibold uppercase tracking-[0.14em] text-gold">
                  Analytics
                </div>
                <h1 className="mt-1 font-display text-[32px] leading-none tracking-tight">
                  数据分析中心
                </h1>
                <p className="mt-2 text-[14px] text-muted-foreground">
                  基于组织真实数据的多维度洞察
                </p>
              </div>
              <div className="flex items-center gap-2">
                <button className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface px-3 py-2 text-[12.5px] text-foreground hover:bg-surface-2">
                  <Calendar className="h-4 w-4" />
                  全部时间
                </button>
              </div>
            </div>
          </div>

          <div className="px-8 py-6">
            <div className="mb-5 rounded-xl border border-border bg-surface p-4 shadow-card">
              <div className="flex flex-wrap items-end gap-3">
                <div className="min-w-[160px] flex-1">
                  <div className="mb-1 text-[11px] text-muted-foreground">经营指标名称</div>
                  <input
                    value={metricDraft.label}
                    onChange={(e) =>
                      setMetricDraft({
                        ...metricDraft,
                        label: e.target.value,
                        metric_key: e.target.value.toLowerCase().replace(/\s+/g, "_") || "metric",
                      })
                    }
                    className="w-full rounded-md border border-border bg-card px-2.5 py-2 text-[12px]"
                    placeholder="如：本月回款"
                  />
                </div>
                <div className="w-28">
                  <div className="mb-1 text-[11px] text-muted-foreground">数值</div>
                  <input
                    value={metricDraft.value}
                    onChange={(e) => setMetricDraft({ ...metricDraft, value: e.target.value })}
                    type="number"
                    className="w-full rounded-md border border-border bg-card px-2.5 py-2 text-[12px]"
                  />
                </div>
                <div className="w-20">
                  <div className="mb-1 text-[11px] text-muted-foreground">单位</div>
                  <input
                    value={metricDraft.unit}
                    onChange={(e) => setMetricDraft({ ...metricDraft, unit: e.target.value })}
                    className="w-full rounded-md border border-border bg-card px-2.5 py-2 text-[12px]"
                  />
                </div>
                <button
                  onClick={saveMetric}
                  disabled={metricSaving}
                  className="rounded-md bg-primary px-3 py-2 text-[12px] font-medium text-primary-foreground disabled:opacity-50"
                >
                  {metricSaving ? "保存中" : "录入指标"}
                </button>
              </div>
              {metrics.length > 0 && (
                <div className="mt-3 flex flex-wrap gap-2">
                  {metrics.slice(0, 6).map((metric) => (
                    <span
                      key={metric.id}
                      className="rounded-full border border-border bg-card px-2 py-1 text-[11px]"
                    >
                      <b>{metric.label}</b> {metric.value}
                      {metric.unit} · {metric.period}
                    </span>
                  ))}
                </div>
              )}
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
              {kpis.map((kpi) => {
                const Icon = kpi.icon;
                return (
                  <div
                    key={kpi.label}
                    className="rounded-xl border border-border bg-card p-5 shadow-card"
                  >
                    <div className="flex items-center justify-between">
                      <span className="text-[12px] text-muted-foreground">{kpi.label}</span>
                      <div
                        className={cn(
                          "flex h-8 w-8 items-center justify-center rounded-lg",
                          `bg-${kpi.color}/12`,
                        )}
                      >
                        <Icon className={cn("h-4 w-4", `text-${kpi.color}`)} />
                      </div>
                    </div>
                    <div className="mt-3 flex items-baseline gap-1.5">
                      <span className="font-display text-[28px] leading-none tracking-tight">
                        {kpi.value}
                      </span>
                      <span className="text-[12px] text-muted-foreground">{kpi.unit}</span>
                    </div>
                    <div className="mt-2 inline-flex items-center gap-0.5 rounded-md px-1.5 py-0.5 text-[10.5px] font-medium bg-success/10 text-success">
                      {kpi.up ? (
                        <TrendingUp className="h-3 w-3" />
                      ) : (
                        <Activity className="h-3 w-3" />
                      )}
                      {kpi.delta}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          <div className="px-8 pb-8">
            <div className="mb-4 rounded-xl border border-gold/25 bg-gradient-to-br from-card to-gold/5 p-5 shadow-card">
              <div className="flex items-center justify-between gap-4">
                <div className="flex items-center gap-2.5">
                  <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-gold/15">
                    <Sparkles className="h-4.5 w-4.5 text-gold" />
                  </div>
                  <div>
                    <h3 className="text-[14px] font-semibold text-foreground">AI 经营洞察报告</h3>
                    <p className="text-[11px] text-muted-foreground">
                      基于实时经营数据，由 AI 生成 CEO 视角的分析与建议
                    </p>
                  </div>
                </div>
                <button
                  onClick={generateInsight}
                  disabled={insightLoading}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-primary px-3.5 py-2 text-[12.5px] font-medium text-primary-foreground hover:opacity-90 disabled:opacity-60"
                >
                  <Sparkles className="h-3.5 w-3.5" />
                  {insightLoading ? "生成中..." : "生成洞察"}
                </button>
              </div>
              {llmInsight && (
                <div className="mt-4 rounded-lg border border-border bg-card/70 p-4">
                  <Markdown content={llmInsight} compact />
                </div>
              )}
            </div>

            <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
              <ChartCard
                title="任务状态分布"
                subtitle="看板各泳道任务数量"
                icon={Layers}
                color="chart-1"
                rows={(data?.task_status ?? []).map((s) => ({
                  label: s.label,
                  value: s.count,
                  width: (s.count / maxStatus) * 100,
                }))}
              />
              <ChartCard
                title="任务优先级"
                subtitle="P0 / P1 / P2 / P3"
                icon={TrendingUp}
                color="chart-3"
                rows={(data?.task_priority ?? []).map((p) => ({
                  label: p.key,
                  value: p.count,
                  width: (p.count / maxPriority) * 100,
                }))}
              />
              <ChartCard
                title="项目健康度"
                subtitle="所有项目的状态分布"
                icon={Activity}
                color="chart-4"
                rows={(data?.project_health ?? []).map((h) => ({
                  label: h.label,
                  value: h.count,
                  width:
                    (h.count / Math.max(1, ...(data?.project_health.map((x) => x.count) ?? [1]))) *
                    100,
                  dot: healthColor[h.key as keyof typeof healthColor],
                }))}
              />
            </div>
          </div>

          <div className="px-8 pb-8">
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
              <div className="rounded-xl border border-border bg-card p-5 shadow-card">
                <div className="flex items-center gap-2.5">
                  <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-chart-5/12">
                    <Bot className="h-4.5 w-4.5 text-chart-5" />
                  </div>
                  <div>
                    <h3 className="text-[14px] font-semibold text-foreground">AI 顾问矩阵</h3>
                    <p className="text-[11px] text-muted-foreground">{k?.agents ?? 0} 位角色顾问</p>
                  </div>
                </div>
                <div className="mt-5 space-y-2.5">
                  {(data?.agents ?? []).map((a) => (
                    <div key={a.id} className="flex items-center gap-3">
                      <span
                        className={cn(
                          "h-2 w-2 rounded-full",
                          a.is_builtin ? "bg-gold" : "bg-muted-foreground/40",
                        )}
                      />
                      <span className="flex-1 text-[12.5px] text-foreground">{a.name}</span>
                      <span className="text-[11px] text-muted-foreground">{a.category}</span>
                    </div>
                  ))}
                  {(data?.agents ?? []).length === 0 && (
                    <div className="text-center text-[12px] text-muted-foreground py-6">
                      暂无 AI 顾问
                    </div>
                  )}
                </div>
              </div>

              <div className="rounded-xl border border-border bg-card p-5 shadow-card">
                <div className="flex items-center gap-2.5">
                  <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-chart-2/12">
                    <Sparkles className="h-4.5 w-4.5 text-chart-2" />
                  </div>
                  <div>
                    <h3 className="text-[14px] font-semibold text-foreground">AI 对话活跃度</h3>
                    <p className="text-[11px] text-muted-foreground">每日消息量</p>
                  </div>
                </div>
                <div className="mt-5 flex h-32 items-end gap-2">
                  {(data?.activity ?? []).map((a) => (
                    <div key={a.date} className="flex flex-1 flex-col items-center gap-1.5">
                      <div
                        className="w-full rounded-t-md bg-gradient-to-t from-chart-2/60 to-chart-2"
                        style={{ height: `${Math.max(6, (a.count / maxActivity) * 100)}%` }}
                      />
                      <span className="text-[9.5px] text-muted-foreground tabular-nums">
                        {a.date.slice(5)}
                      </span>
                    </div>
                  ))}
                  {(data?.activity ?? []).length === 0 && (
                    <div className="flex-1 flex items-center justify-center text-[12px] text-muted-foreground">
                      暂无对话数据
                    </div>
                  )}
                </div>
              </div>

              <div className="rounded-xl border border-border bg-card p-5 shadow-card">
                <div className="flex items-center gap-2.5">
                  <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-chart-1/12">
                    <CheckCircle2 className="h-4.5 w-4.5 text-chart-1" />
                  </div>
                  <div>
                    <h3 className="text-[14px] font-semibold text-foreground">项目概览</h3>
                    <p className="text-[11px] text-muted-foreground">
                      {k?.projects ?? 0} 个项目 · {k?.tasks_done ?? 0} 项已完成
                    </p>
                  </div>
                </div>
                <div className="mt-5 space-y-2.5">
                  {(data?.projects ?? []).map((p) => (
                    <div key={p.id} className="flex items-center gap-3">
                      <span
                        className={cn(
                          "h-2 w-2 rounded-full",
                          healthColor[p.health as keyof typeof healthColor],
                        )}
                      />
                      <div className="min-w-0 flex-1">
                        <div className="flex items-baseline justify-between">
                          <span className="truncate text-[12.5px] font-medium text-foreground">
                            {p.name}
                          </span>
                          <span className="text-[11px] text-muted-foreground tabular-nums">
                            {p.progress}%
                          </span>
                        </div>
                        <div className="mt-1 h-1 w-full overflow-hidden rounded-full bg-muted">
                          <div
                            className="h-full rounded-full bg-[image:var(--gradient-gold)]"
                            style={{ width: `${p.progress}%` }}
                          />
                        </div>
                      </div>
                      <span className="text-[11px] text-muted-foreground tabular-nums">
                        {p.tasks} 任务
                      </span>
                    </div>
                  ))}
                  {(data?.projects ?? []).length === 0 && (
                    <div className="text-center text-[12px] text-muted-foreground py-6">
                      暂无项目
                    </div>
                  )}
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

function ChartCard({
  title,
  subtitle,
  icon: Icon,
  color,
  rows,
}: {
  title: string;
  subtitle: string;
  icon: any;
  color: string;
  rows: { label: string; value: number; width: number; dot?: string }[];
}) {
  return (
    <div className="rounded-xl border border-border bg-card p-5 shadow-card">
      <div className="flex items-center gap-2.5">
        <div
          className={cn("flex h-9 w-9 items-center justify-center rounded-lg", `bg-${color}/12`)}
        >
          <Icon className={cn("h-4.5 w-4.5", `text-${color}`)} />
        </div>
        <div>
          <h3 className="text-[14px] font-semibold text-foreground">{title}</h3>
          <p className="text-[11px] text-muted-foreground">{subtitle}</p>
        </div>
      </div>

      <div className="mt-5 space-y-2.5">
        {rows.map((r) => (
          <div key={r.label} className="flex items-center gap-3">
            {r.dot && <span className={cn("h-2 w-2 rounded-full", r.dot)} />}
            <span className="w-12 text-[11px] text-muted-foreground">{r.label}</span>
            <div className="flex-1 h-6 bg-surface-2 rounded-md overflow-hidden">
              <div
                className={cn("h-full rounded-md bg-gradient-to-r", `from-${color}/60 to-${color}`)}
                style={{ width: `${Math.max(2, r.width)}%` }}
              />
            </div>
            <span className="w-8 text-right text-[11px] font-medium tabular-nums">{r.value}</span>
          </div>
        ))}
        {rows.length === 0 && (
          <div className="py-6 text-center text-[12px] text-muted-foreground">暂无数据</div>
        )}
      </div>
    </div>
  );
}
