import { createFileRoute } from "@tanstack/react-router";
import { useState, useEffect } from "react";
import { Sidebar } from "@/components/os/Sidebar";
import { TopBar } from "@/components/os/TopBar";
import { useAuth } from "@/lib/auth/AuthProvider";
import {
  growthAPI,
  type GrowthDashboard,
  type Reflection,
  type Experience,
  type JudgmentPattern,
} from "@/lib/api/client";
import { toast } from "sonner";
import {
  Sprout,
  Plus,
  BookOpen,
  Lightbulb,
  AlertTriangle,
  TrendingUp,
  Loader2,
  Pen,
  CheckCircle2,
  Clock,
  Target,
  RefreshCw,
} from "lucide-react";

export const Route = createFileRoute("/growth")({
  component: GrowthPage,
  head: () => ({
    meta: [
      { title: "成长仪表盘 · MDOS" },
      {
        name: "description",
        content: "学习与成长：反思记录、经验沉淀、判断偏差检测。",
      },
    ],
  }),
});

const reflectionTypeMeta: Record<string, { label: string; color: string }> = {
  daily: { label: "日反思", color: "chart-1" },
  weekly: { label: "周反思", color: "chart-2" },
  monthly: { label: "月反思", color: "chart-3" },
  ad_hoc: { label: "临时反思", color: "muted-foreground" },
};

const experienceTypeMeta: Record<string, { label: string; color: string }> = {
  lesson: { label: "教训", color: "danger" },
  principle: { label: "原则", color: "chart-1" },
  anti_pattern: { label: "反模式", color: "warning" },
  method: { label: "方法", color: "success" },
};

function GrowthPage() {
  const { user, org, loading: authLoading } = useAuth();
  const [dashboard, setDashboard] = useState<GrowthDashboard | null>(null);
  const [reflections, setReflections] = useState<Reflection[]>([]);
  const [experiences, setExperiences] = useState<Experience[]>([]);
  const [patterns, setPatterns] = useState<JudgmentPattern[]>([]);
  const [loading, setLoading] = useState(true);
  const [showCreateReflection, setShowCreateReflection] = useState(false);
  const [newTitle, setNewTitle] = useState("");
  const [newContent, setNewContent] = useState("");
  const [newType, setNewType] = useState("daily");
  const [creating, setCreating] = useState(false);
  const [activeTab, setActiveTab] = useState<"reflections" | "experiences" | "patterns">(
    "reflections",
  );

  useEffect(() => {
    if (!org) return;
    loadAll();
  }, [org]);

  async function loadAll() {
    if (!org) return;
    setLoading(true);
    try {
      const [dashRes, refRes, expRes, patRes] = await Promise.allSettled([
        growthAPI.getDashboard(org.id),
        growthAPI.listReflections(org.id),
        growthAPI.listExperiences(org.id),
        growthAPI.listPatterns(org.id),
      ]);
      if (dashRes.status === "fulfilled") setDashboard(dashRes.value);
      if (refRes.status === "fulfilled") setReflections(refRes.value.items);
      if (expRes.status === "fulfilled") setExperiences(expRes.value.items);
      if (patRes.status === "fulfilled") setPatterns(patRes.value.items);
    } catch (err) {
      console.error("Failed to load growth data:", err);
    } finally {
      setLoading(false);
    }
  }

  async function handleCreateReflection() {
    if (!org || !newTitle || !newContent) return;
    setCreating(true);
    try {
      await growthAPI.createReflection(org.id, {
        reflection_type: newType,
        title: newTitle,
        content: newContent,
      });
      toast.success("反思已创建");
      setShowCreateReflection(false);
      setNewTitle("");
      setNewContent("");
      loadAll();
    } catch (err: any) {
      toast.error(err.message || "创建失败");
    } finally {
      setCreating(false);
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

  return (
    <div className="flex h-screen w-full overflow-hidden bg-background">
      <Sidebar />
      <div className="flex flex-1 flex-col min-w-0">
        <TopBar />
        <div className="flex-1 overflow-y-auto">
          {/* Header */}
          <div className="border-b border-border bg-card px-8 py-5">
            <div className="flex items-center justify-between">
              <div>
                <div className="inline-flex items-center gap-2 rounded-full border border-border bg-surface px-2.5 py-1 text-[11px] text-muted-foreground">
                  <Sprout className="h-3.5 w-3.5 text-success" />
                  学习与成长
                </div>
                <h1 className="mt-3 font-display text-[28px] leading-tight tracking-tight text-foreground">
                  成长仪表盘
                </h1>
                <p className="mt-1 text-[13px] text-muted-foreground">
                  从真实工作结果中形成个人能力和方法论
                </p>
              </div>
              <div className="flex items-center gap-2">
                <button
                  onClick={() => setShowCreateReflection(!showCreateReflection)}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-gold/10 border border-gold/20 px-3 py-1.5 text-[12px] font-medium text-gold hover:bg-gold/20 transition"
                >
                  <Pen className="h-3.5 w-3.5" /> 写反思
                </button>
              </div>
            </div>

            {/* Stats */}
            {dashboard && (
              <div className="mt-4 flex items-center gap-6 text-[12px]">
                <div className="flex items-center gap-1.5 text-muted-foreground">
                  <BookOpen className="h-3.5 w-3.5 text-chart-1" />
                  反思{" "}
                  <span className="font-medium text-foreground">
                    {dashboard.stats.total_reflections}
                  </span>
                </div>
                <div className="h-3 w-px bg-border" />
                <div className="text-muted-foreground">
                  经验{" "}
                  <span className="font-medium text-success">
                    {dashboard.stats.total_experiences}
                  </span>
                </div>
                <div className="h-3 w-px bg-border" />
                <div className="text-muted-foreground">
                  偏差{" "}
                  <span className="font-medium text-warning">
                    {dashboard.stats.active_patterns}
                  </span>
                </div>
              </div>
            )}

            {/* Create Reflection Form */}
            {showCreateReflection && (
              <div className="mt-4 rounded-lg border border-border bg-surface p-4 space-y-3">
                <div className="flex gap-2">
                  <select
                    value={newType}
                    onChange={(e) => setNewType(e.target.value)}
                    className="h-8 rounded-lg border border-border bg-card px-2 text-[12px] text-foreground"
                  >
                    {Object.entries(reflectionTypeMeta).map(([k, v]) => (
                      <option key={k} value={k}>
                        {v.label}
                      </option>
                    ))}
                  </select>
                  <input
                    type="text"
                    placeholder="反思标题"
                    value={newTitle}
                    onChange={(e) => setNewTitle(e.target.value)}
                    className="flex-1 h-8 rounded-lg border border-border bg-card px-3 text-[12px] text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-gold/50"
                  />
                </div>
                <textarea
                  placeholder="今天做了什么？学到了什么？有什么可以改进的？"
                  value={newContent}
                  onChange={(e) => setNewContent(e.target.value)}
                  rows={4}
                  className="w-full rounded-lg border border-border bg-card px-3 py-2 text-[12px] text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-gold/50 resize-none"
                />
                <div className="flex justify-end gap-2">
                  <button
                    onClick={() => setShowCreateReflection(false)}
                    className="rounded-lg border border-border px-3 py-1.5 text-[11px] text-muted-foreground hover:text-foreground transition"
                  >
                    取消
                  </button>
                  <button
                    onClick={handleCreateReflection}
                    disabled={creating || !newTitle || !newContent}
                    className="inline-flex items-center gap-1 rounded-lg bg-gold px-3 py-1.5 text-[11px] font-medium text-white hover:bg-gold/90 transition disabled:opacity-50"
                  >
                    {creating ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <Pen className="h-3 w-3" />
                    )}
                    创建
                  </button>
                </div>
              </div>
            )}

            {/* Tabs */}
            <div className="mt-4 flex items-center gap-1 border-b border-border -mb-px">
              {(["reflections", "experiences", "patterns"] as const).map((tab) => {
                const labels = {
                  reflections: "反思记录",
                  experiences: "经验沉淀",
                  patterns: "判断偏差",
                };
                const counts = {
                  reflections: reflections.length,
                  experiences: experiences.length,
                  patterns: patterns.length,
                };
                return (
                  <button
                    key={tab}
                    onClick={() => setActiveTab(tab)}
                    className={`inline-flex items-center gap-1.5 border-b-2 px-4 py-2.5 text-[13px] font-medium transition ${
                      activeTab === tab
                        ? "border-gold text-gold"
                        : "border-transparent text-muted-foreground hover:text-foreground hover:border-border"
                    }`}
                  >
                    {labels[tab]}
                    <span
                      className={`ml-0.5 rounded-full px-1.5 py-0.5 text-[10px] ${
                        activeTab === tab
                          ? "bg-gold/10 text-gold"
                          : "bg-surface text-muted-foreground"
                      }`}
                    >
                      {counts[tab]}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Content */}
          <div className="p-8">
            {/* Reflections Tab */}
            {activeTab === "reflections" && (
              <div className="space-y-3">
                {reflections.length === 0 ? (
                  <div className="flex flex-col items-center py-16 text-center">
                    <BookOpen className="h-8 w-8 text-muted-foreground" />
                    <p className="mt-3 text-[13px] text-muted-foreground">暂无反思记录</p>
                    <p className="mt-1 text-[11px] text-muted-foreground">点击"写反思"开始记录</p>
                  </div>
                ) : (
                  reflections.map((r) => (
                    <div key={r.id} className="rounded-xl border border-border bg-card p-4">
                      <div className="flex items-center justify-between">
                        <div className="flex items-center gap-2">
                          <span
                            className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                              r.type === "daily"
                                ? "bg-chart-1/10 text-chart-1"
                                : r.type === "weekly"
                                  ? "bg-chart-2/10 text-chart-2"
                                  : "bg-surface text-muted-foreground"
                            }`}
                          >
                            {reflectionTypeMeta[r.type]?.label || r.type}
                          </span>
                          <h3 className="text-[14px] font-semibold text-foreground">{r.title}</h3>
                        </div>
                        <span className="text-[10px] text-muted-foreground">
                          {r.created_at ? new Date(r.created_at).toLocaleDateString() : ""}
                        </span>
                      </div>
                      {r.ai_insights && (
                        <div className="mt-3 rounded-lg bg-gold/5 border border-gold/20 p-3">
                          <p className="text-[12px] text-foreground leading-relaxed">
                            {r.ai_insights}
                          </p>
                        </div>
                      )}
                      {r.ai_suggestions && r.ai_suggestions.length > 0 && (
                        <div className="mt-2 flex flex-wrap gap-1.5">
                          {r.ai_suggestions.map((s: any, i: number) => (
                            <span
                              key={i}
                              className="inline-flex items-center gap-1 rounded-full bg-success/10 px-2 py-0.5 text-[10px] text-success"
                            >
                              <Lightbulb className="h-2.5 w-2.5" />
                              {s.suggestion || s}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  ))
                )}
              </div>
            )}

            {/* Experiences Tab */}
            {activeTab === "experiences" && (
              <div className="space-y-3">
                {experiences.length === 0 ? (
                  <div className="flex flex-col items-center py-16 text-center">
                    <Lightbulb className="h-8 w-8 text-muted-foreground" />
                    <p className="mt-3 text-[13px] text-muted-foreground">暂无经验沉淀</p>
                    <p className="mt-1 text-[11px] text-muted-foreground">
                      写反思后自动生成可复用经验
                    </p>
                  </div>
                ) : (
                  experiences.map((e) => (
                    <div key={e.id} className="rounded-xl border border-border bg-card p-4">
                      <div className="flex items-center justify-between">
                        <div className="flex items-center gap-2">
                          <span
                            className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                              e.type === "lesson"
                                ? "bg-danger/10 text-danger"
                                : e.type === "principle"
                                  ? "bg-chart-1/10 text-chart-1"
                                  : e.type === "anti_pattern"
                                    ? "bg-warning/10 text-warning"
                                    : "bg-success/10 text-success"
                            }`}
                          >
                            {experienceTypeMeta[e.type]?.label || e.type}
                          </span>
                          <h3 className="text-[14px] font-semibold text-foreground">{e.title}</h3>
                        </div>
                        <div className="flex items-center gap-2 text-[10px] text-muted-foreground">
                          <span>置信度 {Math.round((e.confidence || 0) * 100)}%</span>
                          <span>应用 {e.times_applied || 0} 次</span>
                        </div>
                      </div>
                      <p className="mt-2 text-[12px] text-muted-foreground leading-relaxed">
                        {e.content}
                      </p>
                    </div>
                  ))
                )}
              </div>
            )}

            {/* Patterns Tab */}
            {activeTab === "patterns" && (
              <div className="space-y-3">
                {patterns.length === 0 ? (
                  <div className="flex flex-col items-center py-16 text-center">
                    <AlertTriangle className="h-8 w-8 text-muted-foreground" />
                    <p className="mt-3 text-[13px] text-muted-foreground">暂无判断偏差</p>
                    <p className="mt-1 text-[11px] text-muted-foreground">
                      系统会分析决策结果，识别重复判断模式
                    </p>
                  </div>
                ) : (
                  patterns.map((p) => (
                    <div
                      key={p.id}
                      className="rounded-xl border border-warning/20 bg-warning/5 p-4"
                    >
                      <div className="flex items-center justify-between">
                        <div className="flex items-center gap-2">
                          <AlertTriangle className="h-4 w-4 text-warning" />
                          <h3 className="text-[14px] font-semibold text-foreground">{p.name}</h3>
                          <span
                            className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                              p.impact === "high"
                                ? "bg-danger/10 text-danger"
                                : p.impact === "medium"
                                  ? "bg-warning/10 text-warning"
                                  : "bg-surface text-muted-foreground"
                            }`}
                          >
                            影响: {p.impact || "中"}
                          </span>
                        </div>
                        <span className="text-[10px] text-muted-foreground">
                          出现 {p.frequency} 次
                        </span>
                      </div>
                      {p.mitigation && (
                        <div className="mt-3 rounded-lg bg-card border border-border p-3">
                          <p className="text-[12px] font-medium text-foreground mb-1">规避建议</p>
                          <p className="text-[12px] text-muted-foreground leading-relaxed">
                            {p.mitigation}
                          </p>
                        </div>
                      )}
                    </div>
                  ))
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
