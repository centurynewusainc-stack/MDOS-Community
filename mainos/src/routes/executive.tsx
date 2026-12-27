import { createFileRoute } from "@tanstack/react-router";
import { useState, useEffect } from "react";
import { Sidebar } from "@/components/os/Sidebar";
import { TopBar } from "@/components/os/TopBar";
import { useAuth } from "@/lib/auth/AuthProvider";
import {
  executiveAPI,
  type ExecutiveDashboard,
  type TeamGoal,
  type Dependency,
  type ExecutiveInsight,
} from "@/lib/api/client";
import { toast } from "sonner";
import {
  Crown,
  Target,
  AlertTriangle,
  GitBranch,
  Users,
  TrendingUp,
  TrendingDown,
  Loader2,
  CheckCircle2,
  XCircle,
  Clock,
  Shield,
} from "lucide-react";

export const Route = createFileRoute("/executive")({
  component: ExecutivePage,
  head: () => ({
    meta: [
      { title: "高管仪表盘 · MDOS" },
      {
        name: "description",
        content: "高管视图：团队目标、风险预警、跨部门依赖、团队健康。",
      },
    ],
  }),
});

const severityMeta: Record<string, { label: string; color: string }> = {
  critical: { label: "严重", color: "danger" },
  high: { label: "高", color: "warning" },
  medium: { label: "中", color: "chart-1" },
  low: { label: "低", color: "muted-foreground" },
};

function ExecutivePage() {
  const { user, org, permissions, loading: authLoading } = useAuth();
  const isAdmin = permissions?.can_manage === true;
  const [dashboard, setDashboard] = useState<ExecutiveDashboard | null>(null);
  const [goals, setGoals] = useState<TeamGoal[]>([]);
  const [insights, setInsights] = useState<ExecutiveInsight[]>([]);
  const [dependencies, setDependencies] = useState<Dependency[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!org) return;
    loadAll();
  }, [org]);

  async function loadAll() {
    if (!org) return;
    setLoading(true);
    try {
      const [dashRes, goalsRes, insightsRes, depsRes] = await Promise.allSettled([
        executiveAPI.getDashboard(org.id),
        executiveAPI.listGoals(org.id),
        executiveAPI.listInsights(org.id),
        executiveAPI.listDependencies(org.id),
      ]);
      if (dashRes.status === "fulfilled") setDashboard(dashRes.value);
      if (goalsRes.status === "fulfilled") setGoals(goalsRes.value.items);
      if (insightsRes.status === "fulfilled") setInsights(insightsRes.value.items);
      if (depsRes.status === "fulfilled") setDependencies(depsRes.value.items);
    } catch (err) {
      console.error("Failed to load executive data:", err);
    } finally {
      setLoading(false);
    }
  }

  if (authLoading || loading) {
    return (
      <div className="flex h-screen items-center justify-center bg-background">
        <Loader2 className="h-6 w-6 animate-spin text-gold" />
      </div>
    );
  }

  if (!user || !org) return null;

  if (!isAdmin) {
    return (
      <div className="flex h-screen w-full overflow-hidden bg-background">
        <Sidebar />
        <div className="flex flex-1 flex-col min-w-0">
          <TopBar />
          <div className="flex flex-1 items-center justify-center">
            <div className="text-center">
              <Shield className="h-12 w-12 text-muted-foreground mx-auto" />
              <h2 className="mt-4 text-[18px] font-bold text-foreground">需要管理员权限</h2>
              <p className="mt-2 text-[13px] text-muted-foreground">高管仪表盘仅对管理员开放</p>
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-screen w-full overflow-hidden bg-background">
      <Sidebar />
      <div className="flex flex-1 flex-col min-w-0">
        <TopBar />
        <div className="flex-1 overflow-y-auto">
          {/* Header */}
          <div className="border-b border-border bg-card px-8 py-5">
            <div className="flex items-center gap-3">
              <Crown className="h-5 w-5 text-gold" />
              <div>
                <h1 className="font-display text-[28px] leading-tight tracking-tight text-foreground">
                  高管仪表盘
                </h1>
                <p className="mt-1 text-[13px] text-muted-foreground">
                  组织级聚合视图 · 不读取个人记忆
                </p>
              </div>
            </div>

            {/* Stats Cards */}
            {dashboard && (
              <div className="mt-5 grid grid-cols-4 gap-4">
                <StatCard
                  icon={<Target className="h-5 w-5 text-chart-1" />}
                  label="团队目标"
                  value={String(dashboard.goals.total)}
                  sub={`${dashboard.goals.avg_progress}% 完成`}
                  color="chart-1"
                />
                <StatCard
                  icon={<GitBranch className="h-5 w-5 text-warning" />}
                  label="跨部门依赖"
                  value={String(dashboard.dependencies.total)}
                  sub={`${dashboard.dependencies.blocked} 阻塞`}
                  color="warning"
                />
                <StatCard
                  icon={<AlertTriangle className="h-5 w-5 text-danger" />}
                  label="风险洞察"
                  value={String(dashboard.insights.total)}
                  sub={`${dashboard.insights.critical} 严重`}
                  color="danger"
                />
                <StatCard
                  icon={<Users className="h-5 w-5 text-success" />}
                  label="团队健康"
                  value={String(dashboard.team_health.total_departments || 0)}
                  sub={`${dashboard.team_health.total_members || 0} 成员`}
                  color="success"
                />
              </div>
            )}
          </div>

          {/* Content */}
          <div className="p-8">
            <div className="grid grid-cols-2 gap-6">
              {/* Goals Progress */}
              <div className="rounded-xl border border-border bg-card p-5">
                <h3 className="flex items-center gap-2 text-[14px] font-semibold text-foreground mb-4">
                  <Target className="h-4 w-4 text-chart-1" />
                  团队目标进度
                </h3>
                {goals.length === 0 ? (
                  <p className="text-[12px] text-muted-foreground">暂无目标</p>
                ) : (
                  <div className="space-y-3">
                    {goals.slice(0, 5).map((g) => {
                      const progress =
                        g.target_value && g.target_value > 0
                          ? Math.round(((g.current_value || 0) / g.target_value) * 100)
                          : 0;
                      return (
                        <div key={g.id}>
                          <div className="flex items-center justify-between text-[12px]">
                            <span className="text-foreground font-medium truncate max-w-[200px]">
                              {g.title}
                            </span>
                            <span className="text-muted-foreground">{progress}%</span>
                          </div>
                          <div className="mt-1 h-2 rounded-full bg-surface overflow-hidden">
                            <div
                              className={`h-full rounded-full transition-all ${
                                progress >= 80
                                  ? "bg-success"
                                  : progress >= 50
                                    ? "bg-gold"
                                    : "bg-warning"
                              }`}
                              style={{ width: `${Math.min(progress, 100)}%` }}
                            />
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

              {/* Insights */}
              <div className="rounded-xl border border-border bg-card p-5">
                <h3 className="flex items-center gap-2 text-[14px] font-semibold text-foreground mb-4">
                  <AlertTriangle className="h-4 w-4 text-danger" />
                  风险与洞察
                </h3>
                {insights.length === 0 ? (
                  <p className="text-[12px] text-muted-foreground">暂无洞察</p>
                ) : (
                  <div className="space-y-2">
                    {insights.slice(0, 5).map((i) => (
                      <div
                        key={i.id}
                        className={`rounded-lg border px-3 py-2 ${
                          i.severity === "critical"
                            ? "border-danger/30 bg-danger/5"
                            : i.severity === "high"
                              ? "border-warning/30 bg-warning/5"
                              : "border-border bg-surface"
                        }`}
                      >
                        <div className="flex items-center justify-between">
                          <span className="text-[12px] font-medium text-foreground truncate max-w-[200px]">
                            {i.title}
                          </span>
                          <span
                            className={`rounded-full px-1.5 py-0.5 text-[9px] font-medium ${
                              i.severity === "critical"
                                ? "bg-danger/10 text-danger"
                                : i.severity === "high"
                                  ? "bg-warning/10 text-warning"
                                  : "bg-surface text-muted-foreground"
                            }`}
                          >
                            {severityMeta[i.severity || "low"]?.label || i.severity}
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Dependencies */}
              <div className="rounded-xl border border-border bg-card p-5">
                <h3 className="flex items-center gap-2 text-[14px] font-semibold text-foreground mb-4">
                  <GitBranch className="h-4 w-4 text-warning" />
                  跨部门依赖
                </h3>
                {dependencies.length === 0 ? (
                  <p className="text-[12px] text-muted-foreground">暂无依赖</p>
                ) : (
                  <div className="space-y-2">
                    {dependencies.slice(0, 5).map((d) => (
                      <div
                        key={d.id}
                        className="flex items-center justify-between rounded-lg border border-border bg-surface px-3 py-2"
                      >
                        <span className="text-[12px] text-foreground truncate max-w-[200px]">
                          {d.title}
                        </span>
                        <span
                          className={`rounded-full px-1.5 py-0.5 text-[9px] font-medium ${
                            d.status === "blocked"
                              ? "bg-danger/10 text-danger"
                              : d.status === "pending"
                                ? "bg-warning/10 text-warning"
                                : d.status === "completed"
                                  ? "bg-success/10 text-success"
                                  : "bg-surface text-muted-foreground"
                          }`}
                        >
                          {d.status === "blocked"
                            ? "阻塞"
                            : d.status === "pending"
                              ? "待处理"
                              : d.status === "completed"
                                ? "已完成"
                                : d.status}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Goal Breakdown */}
              <div className="rounded-xl border border-border bg-card p-5">
                <h3 className="flex items-center gap-2 text-[14px] font-semibold text-foreground mb-4">
                  <TrendingUp className="h-4 w-4 text-success" />
                  目标完成概览
                </h3>
                {dashboard && (
                  <div className="space-y-4">
                    <div className="flex items-center justify-between">
                      <span className="text-[12px] text-muted-foreground">总目标数</span>
                      <span className="text-[14px] font-bold text-foreground">
                        {dashboard.goals.total}
                      </span>
                    </div>
                    <div className="flex items-center justify-between">
                      <span className="text-[12px] text-muted-foreground">平均完成率</span>
                      <span
                        className={`text-[14px] font-bold ${
                          dashboard.goals.avg_progress >= 80
                            ? "text-success"
                            : dashboard.goals.avg_progress >= 50
                              ? "text-gold"
                              : "text-warning"
                        }`}
                      >
                        {dashboard.goals.avg_progress}%
                      </span>
                    </div>
                    <div className="flex items-center justify-between">
                      <span className="text-[12px] text-muted-foreground">已完成</span>
                      <span className="text-[14px] font-bold text-success">
                        {dashboard.goals.completed}
                      </span>
                    </div>
                    <div className="flex items-center justify-between">
                      <span className="text-[12px] text-muted-foreground">阻塞依赖</span>
                      <span
                        className={`text-[14px] font-bold ${dashboard.dependencies.blocked > 0 ? "text-danger" : "text-success"}`}
                      >
                        {dashboard.dependencies.blocked}
                      </span>
                    </div>
                    <div className="flex items-center justify-between">
                      <span className="text-[12px] text-muted-foreground">严重洞察</span>
                      <span
                        className={`text-[14px] font-bold ${dashboard.insights.critical > 0 ? "text-danger" : "text-success"}`}
                      >
                        {dashboard.insights.critical}
                      </span>
                    </div>
                  </div>
                )}
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

function StatCard({
  icon,
  label,
  value,
  sub,
  color,
}: {
  icon: React.ReactNode;
  label: string;
  value: string;
  sub: string;
  color: string;
}) {
  return (
    <div className="rounded-xl border border-border bg-card p-4">
      <div className="flex items-center gap-2">
        {icon}
        <span className="text-[12px] text-muted-foreground">{label}</span>
      </div>
      <div className="mt-2 text-[24px] font-bold text-foreground">{value}</div>
      <div className="mt-0.5 text-[11px] text-muted-foreground">{sub}</div>
    </div>
  );
}
