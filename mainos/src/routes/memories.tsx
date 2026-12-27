import { createFileRoute, Link, useRouter } from "@tanstack/react-router";
import { documentNavigation } from "@/lib/document-navigation";
import { useState, useEffect, useCallback } from "react";
import { Sidebar } from "@/components/os/Sidebar";
import { TopBar } from "@/components/os/TopBar";
import { useAuth } from "@/lib/auth/AuthProvider";
import {
  memoryAPI,
  type Memory,
  type MemoryGraph,
  type MemoryTimelineItem,
  type RiskOpportunityOverview,
  type MemoryPipelineStatus,
} from "@/lib/api/client";
import { toast } from "sonner";
import {
  evidenceDocumentTarget,
  memoryEmptyState,
  memoryCanConfirm,
  runCandidateActionAndRefresh,
  selectableCandidateIds,
} from "./-memories.logic";
import {
  CheckCircle2,
  XCircle,
  Clock,
  Calendar,
  GitBranch,
  Search,
  Filter,
  ChevronDown,
  AlertTriangle,
  Lightbulb,
  Target,
  ShieldAlert,
  CalendarClock,
  Zap,
  User,
  Building2,
  FolderKanban,
  Tag,
  ArrowRight,
  RefreshCw,
  CheckSquare,
  Square,
  Network,
  Clock3 as TimelineIcon,
  Brain,
  Loader2,
} from "lucide-react";

export const Route = createFileRoute("/memories")({
  component: MemoriesPage,
  head: () => ({
    meta: [
      { title: "连续记忆 · MDOS" },
      {
        name: "description",
        content: "连续记忆管理：候选记忆审核、时间线追踪、知识图谱可视化，构建企业第二大脑。",
      },
      { property: "og:title", content: "MDOS 连续记忆" },
      {
        property: "og:description",
        content: "从文档中提取结构化记忆，构建人物、项目、承诺、风险的知识网络。",
      },
    ],
  }),
});

type TabKey = "candidates" | "timeline" | "graph";

const tabMeta: Record<TabKey, { label: string; icon: any; desc: string }> = {
  candidates: { label: "候选记忆", icon: Brain, desc: "待确认的 AI 提取结果" },
  timeline: { label: "时间线", icon: TimelineIcon, desc: "按时间追踪记忆变化" },
  graph: { label: "记忆图谱", icon: Network, desc: "人物、项目、风险关联网络" },
};

const typeMeta: Record<string, { label: string; icon: any; color: string }> = {
  person: { label: "人物", icon: User, color: "chart-1" },
  organization: { label: "组织", icon: Building2, color: "chart-2" },
  project: { label: "项目", icon: FolderKanban, color: "chart-3" },
  event: { label: "事件", icon: Calendar, color: "chart-4" },
  fact: { label: "事实", icon: CheckCircle2, color: "chart-5" },
  promise: { label: "承诺", icon: CalendarClock, color: "danger" },
  decision: { label: "决策", icon: Target, color: "chart-3" },
  risk: { label: "风险", icon: ShieldAlert, color: "warning" },
  opportunity: { label: "机会", icon: Lightbulb, color: "success" },
  action: { label: "行动", icon: Zap, color: "gold" },
};

const relationColors: Record<string, string> = {
  supports: "#22c55e",
  contradicts: "#ef4444",
  depends_on: "#f59e0b",
  caused_by: "#6366f1",
  related_to: "#94a3b8",
  part_of: "#06b6d4",
  alternative: "#a855f7",
};

function MemoriesPage() {
  const { org, user, loading: authLoading } = useAuth();
  const router = useRouter();
  const [activeTab, setActiveTab] = useState<TabKey>("candidates");
  const [candidates, setCandidates] = useState<Memory[]>([]);
  const [confirmed, setConfirmed] = useState<Memory[]>([]);
  const [timeline, setTimeline] = useState<MemoryTimelineItem[]>([]);
  const [graph, setGraph] = useState<MemoryGraph | null>(null);
  const [riskOverview, setRiskOverview] = useState<RiskOpportunityOverview | null>(null);
  const [pipeline, setPipeline] = useState<MemoryPipelineStatus | null>(null);
  const [stats, setStats] = useState<{
    total: number;
    byStatus: Record<string, number>;
    byType: Record<string, number>;
  } | null>(null);
  const [loading, setLoading] = useState(true);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [acting, setActing] = useState(false);
  const [typeFilter, setTypeFilter] = useState<string>("");
  const [searchQuery, setSearchQuery] = useState("");
  const [searchResults, setSearchResults] = useState<Memory[]>([]);
  const [searching, setSearching] = useState(false);

  const loadData = useCallback(async () => {
    if (!org) return;
    setLoading(true);
    try {
      const [candsRes, confRes, statsRes, graphRes, riskRes, tlRes, pipelineRes] =
        await Promise.allSettled([
          memoryAPI.candidates(org.id, { limit: 100 }),
          memoryAPI.confirmed(org.id, { limit: 100 }),
          memoryAPI.stats(org.id),
          memoryAPI.graph(org.id),
          memoryAPI.riskOverview(org.id),
          memoryAPI.timeline(org.id, 60),
          memoryAPI.pipelineStatus(org.id),
        ]);

      if (candsRes.status === "fulfilled") setCandidates(candsRes.value.items);
      if (confRes.status === "fulfilled") setConfirmed(confRes.value.items);
      if (statsRes.status === "fulfilled") {
        const s = statsRes.value;
        setStats({
          total: s.total,
          byStatus: s.by_status,
          byType: s.by_type,
        });
      }
      if (graphRes.status === "fulfilled") setGraph(graphRes.value);
      if (riskRes.status === "fulfilled") setRiskOverview(riskRes.value);
      if (tlRes.status === "fulfilled") setTimeline(tlRes.value.items);
      if (pipelineRes.status === "fulfilled") setPipeline(pipelineRes.value);
    } catch (err) {
      console.error("loadData error:", err);
    } finally {
      setLoading(false);
    }
  }, [org]);

  useEffect(() => {
    if (authLoading) return;
    if (!user) {
      router.navigate({ to: "/login" });
      return;
    }
    loadData();
  }, [authLoading, user, org, router, loadData]);

  useEffect(() => {
    if (!org || !searchQuery.trim()) {
      setSearchResults([]);
      setSearching(false);
      return;
    }
    const timer = setTimeout(() => {
      setSearching(true);
      memoryAPI
        .search(org.id, searchQuery.trim())
        .then((res) => setSearchResults(res.items))
        .catch(() => setSearchResults([]))
        .finally(() => setSearching(false));
    }, 400);
    return () => clearTimeout(timer);
  }, [org, searchQuery]);

  const handleConfirm = async (memoryId: string) => {
    if (!org || acting) return;
    setActing(true);
    try {
      await runCandidateActionAndRefresh(() => memoryAPI.confirm(org.id, memoryId), loadData);
      toast.success("记忆已确认");
    } catch (err: any) {
      toast.error(err?.message || "确认失败");
    } finally {
      setActing(false);
    }
  };

  const handleReject = async (memoryId: string) => {
    if (!org || acting) return;
    setActing(true);
    try {
      await runCandidateActionAndRefresh(() => memoryAPI.reject(org.id, memoryId), loadData);
      toast.success("记忆已拒绝");
    } catch (err: any) {
      toast.error(err?.message || "拒绝失败");
    } finally {
      setActing(false);
    }
  };

  const handleConfirmBatch = async () => {
    const confirmableIds = [...selectedIds].filter((id) =>
      candidates.some((memory) => memory.id === id && memoryCanConfirm(memory)),
    );
    if (!org || acting || confirmableIds.length === 0) return;
    setActing(true);
    try {
      const res = await memoryAPI.confirmBatch(org.id, confirmableIds);
      setSelectedIds(new Set());
      await loadData();
      toast.success(
        res.skipped > 0
          ? `已确认 ${res.confirmed} 条，${res.skipped} 条因证据变化未确认`
          : `已确认 ${res.confirmed} 条记忆`,
      );
    } catch (err: any) {
      toast.error(err?.message || "批量确认失败");
    } finally {
      setActing(false);
    }
  };

  const handleConfirmAll = async () => {
    const confirmableIds = selectableCandidateIds(candidates);
    if (!org || acting || confirmableIds.length === 0) return;
    setActing(true);
    try {
      const res = await memoryAPI.confirmBatch(org.id, confirmableIds);
      setSelectedIds(new Set());
      await loadData();
      toast.success(
        res.skipped > 0
          ? `已确认 ${res.confirmed} 条，${res.skipped} 条因证据变化未确认`
          : `已确认全部 ${res.confirmed} 条可确认记忆`,
      );
    } catch (err: any) {
      toast.error(err?.message || "全部确认失败");
    } finally {
      setActing(false);
    }
  };

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else if (candidates.some((memory) => memory.id === id && memoryCanConfirm(memory))) {
        next.add(id);
      }
      return next;
    });
  };

  const toggleSelectAll = () => {
    const selectableIds = selectableCandidateIds(filteredCandidates);
    if (selectableIds.length > 0 && selectableIds.every((id) => selectedIds.has(id))) {
      setSelectedIds(new Set());
    } else {
      setSelectedIds(new Set(selectableIds));
    }
  };

  const filteredCandidates = candidates.filter((m) => {
    if (typeFilter && m.memory_type !== typeFilter) return false;
    return true;
  });

  if (authLoading || loading) {
    return (
      <div className="flex h-screen items-center justify-center bg-background">
        <Loader2 className="h-6 w-6 animate-spin text-gold" />
      </div>
    );
  }

  if (!user || !org) return null;

  const pipelineState = pipeline ? memoryEmptyState(pipeline) : null;
  const pipelineSteps = pipeline
    ? ([
        ["来源", pipeline.source_count],
        ["解析中", pipeline.parse_pending_count],
        ["索引中", pipeline.index_pending_count],
        ["分析中", pipeline.analysis_pending_count],
        ["待确认", pipeline.candidate_count],
        ["已确认", pipeline.confirmed_count],
      ] as const)
    : [];

  return (
    <div className="flex h-screen w-full overflow-hidden bg-background">
      <Sidebar />
      <div className="flex flex-1 flex-col min-w-0">
        <TopBar />
        <div className="flex flex-1 min-h-0 flex-col">
          {/* Page header */}
          <div className="shrink-0 border-b border-border bg-card px-8 py-5">
            <div className="flex items-start justify-between gap-4">
              <div>
                <div className="inline-flex items-center gap-2 rounded-full border border-border bg-surface px-2.5 py-1 text-[11px] text-muted-foreground">
                  <span className="h-1.5 w-1.5 rounded-full bg-success pulse-dot" />
                  连续记忆引擎
                </div>
                <h1 className="mt-3 font-display text-[28px] leading-tight tracking-tight text-foreground">
                  连续记忆管理
                </h1>
                <p className="mt-1 text-[13px] text-muted-foreground">
                  从文档中提取结构化记忆，构建人物、项目、承诺、风险的知识网络
                </p>
              </div>
              <div className="flex items-center gap-2">
                <button
                  onClick={() => loadData()}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-1.5 text-[12px] text-muted-foreground hover:text-foreground transition"
                >
                  <RefreshCw className="h-3.5 w-3.5" /> 刷新
                </button>
              </div>
            </div>

            {pipeline && (
              <div className="mt-4 rounded-xl border border-border bg-surface/60 p-3.5">
                <div className="flex flex-wrap items-center gap-2">
                  {pipelineSteps.map(([label, count], index) => (
                    <div key={label} className="flex items-center gap-2">
                      <div className="rounded-lg border border-border bg-card px-3 py-2 text-center">
                        <div className="text-[10px] text-muted-foreground">{label}</div>
                        <div className="mt-0.5 text-[15px] font-semibold text-foreground">
                          {count}
                        </div>
                      </div>
                      {index < pipelineSteps.length - 1 && (
                        <ArrowRight className="h-3.5 w-3.5 text-muted-foreground/60" />
                      )}
                    </div>
                  ))}
                </div>
                {pipelineState && (
                  <div
                    className={`mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg px-3 py-2 text-[11.5px] ${
                      pipeline.failed_count > 0
                        ? "bg-danger/10 text-danger"
                        : "bg-gold/[0.08] text-muted-foreground"
                    }`}
                  >
                    <span>
                      <strong className="font-medium text-foreground">{pipelineState.title}</strong>
                      <span className="ml-2">{pipelineState.description}</span>
                    </span>
                    {pipelineState.action === "open_ai_settings" && (
                      <button
                        onClick={() =>
                          router.navigate({ to: "/settings", search: { section: "api" } })
                        }
                        className="font-medium text-gold hover:underline"
                      >
                        配置 AI
                      </button>
                    )}
                    {["connect_source", "retry_indexing", "retry_parsing"].includes(
                      pipelineState.action ?? "",
                    ) && (
                      <button
                        onClick={() => router.navigate({ to: "/knowledge" })}
                        className="font-medium text-gold hover:underline"
                      >
                        前往知识库
                      </button>
                    )}
                  </div>
                )}
              </div>
            )}

            {/* Stats bar */}
            {stats && (
              <div className="mt-4 flex items-center gap-4 text-[12px]">
                <div className="flex items-center gap-1.5 text-muted-foreground">
                  <Brain className="h-3.5 w-3.5 text-gold" />
                  <span>
                    总记忆 <span className="font-medium text-foreground">{stats.total}</span>
                  </span>
                </div>
                <div className="h-3 w-px bg-border" />
                <div className="text-muted-foreground">
                  候选{" "}
                  <span className="font-medium text-warning">{stats.byStatus.candidate || 0}</span>
                </div>
                <div className="h-3 w-px bg-border" />
                <div className="text-muted-foreground">
                  已确认{" "}
                  <span className="font-medium text-success">{stats.byStatus.confirmed || 0}</span>
                </div>
                {riskOverview && (
                  <>
                    <div className="h-3 w-px bg-border" />
                    <div className="text-muted-foreground">
                      风险{" "}
                      <span className="font-medium text-danger">
                        {riskOverview.summary.total_risks}
                      </span>
                    </div>
                    <div className="h-3 w-px bg-border" />
                    <div className="text-muted-foreground">
                      机会{" "}
                      <span className="font-medium text-success">
                        {riskOverview.summary.total_opportunities}
                      </span>
                    </div>
                  </>
                )}
              </div>
            )}

            {/* Tabs */}
            <div className="mt-4 flex items-center gap-1 border-b border-border -mb-px">
              {(["candidates", "timeline", "graph"] as TabKey[]).map((key) => {
                const meta = tabMeta[key];
                const Icon = meta.icon;
                const isActive = activeTab === key;
                const count =
                  key === "candidates"
                    ? candidates.length
                    : key === "timeline"
                      ? timeline.length
                      : (graph?.nodes?.length ?? 0);
                return (
                  <button
                    key={key}
                    onClick={() => setActiveTab(key)}
                    className={`inline-flex items-center gap-1.5 border-b-2 px-4 py-2.5 text-[13px] font-medium transition ${
                      isActive
                        ? "border-gold text-gold"
                        : "border-transparent text-muted-foreground hover:text-foreground hover:border-border"
                    }`}
                  >
                    <Icon className="h-3.5 w-3.5" />
                    {meta.label}
                    {count > 0 && (
                      <span
                        className={`ml-0.5 rounded-full px-1.5 py-0.5 text-[10px] ${
                          isActive ? "bg-gold/10 text-gold" : "bg-surface text-muted-foreground"
                        }`}
                      >
                        {count}
                      </span>
                    )}
                  </button>
                );
              })}

              {/* Search bar */}
              <div className="ml-auto flex items-center gap-2">
                <div className="relative">
                  <Search className="absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
                  <input
                    type="text"
                    placeholder="搜索记忆..."
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    className="h-8 w-48 rounded-lg border border-border bg-surface pl-8 pr-3 text-[12px] text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-gold/50"
                  />
                </div>
              </div>
            </div>
          </div>

          {/* Content */}
          <div className="flex-1 overflow-y-auto p-8">
            {/* Search results overlay */}
            {searchQuery.trim() && (
              <div className="mb-6">
                <h3 className="text-[13px] font-medium text-foreground mb-3">
                  搜索结果："{searchQuery}" {searching ? "..." : `(${searchResults.length} 条)`}
                </h3>
                {searchResults.length > 0 ? (
                  <div className="space-y-2">
                    {searchResults.map((m) => (
                      <MemoryListItem key={m.id} memory={m} />
                    ))}
                  </div>
                ) : !searching ? (
                  <div className="text-[12px] text-muted-foreground py-4 text-center">
                    未找到匹配的记忆
                  </div>
                ) : null}
              </div>
            )}

            {/* Candidates Tab */}
            {activeTab === "candidates" && (
              <CandidatesView
                candidates={filteredCandidates}
                selectedIds={selectedIds}
                acting={acting}
                typeFilter={typeFilter}
                onFilterChange={setTypeFilter}
                onToggleSelect={toggleSelect}
                onToggleSelectAll={toggleSelectAll}
                onConfirm={handleConfirm}
                onReject={handleReject}
                onConfirmBatch={handleConfirmBatch}
                onConfirmAll={handleConfirmAll}
              />
            )}

            {/* Timeline Tab */}
            {activeTab === "timeline" && <TimelineView items={timeline} />}

            {/* Graph Tab */}
            {activeTab === "graph" && graph && (
              <GraphView graph={graph} riskOverview={riskOverview} />
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

/* ─── Candidates View ─── */

function CandidatesView({
  candidates,
  selectedIds,
  acting,
  typeFilter,
  onFilterChange,
  onToggleSelect,
  onToggleSelectAll,
  onConfirm,
  onReject,
  onConfirmBatch,
  onConfirmAll,
}: {
  candidates: Memory[];
  selectedIds: Set<string>;
  acting: boolean;
  typeFilter: string;
  onFilterChange: (v: string) => void;
  onToggleSelect: (id: string) => void;
  onToggleSelectAll: () => void;
  onConfirm: (id: string) => void;
  onReject: (id: string) => void;
  onConfirmBatch: () => void;
  onConfirmAll: () => void;
}) {
  const selectableIds = selectableCandidateIds(candidates);
  const allSelected = selectableIds.length > 0 && selectableIds.every((id) => selectedIds.has(id));

  if (candidates.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center py-20">
        <div className="flex h-16 w-16 items-center justify-center rounded-2xl bg-success/10">
          <CheckCircle2 className="h-8 w-8 text-success" />
        </div>
        <h3 className="mt-4 text-[16px] font-semibold text-foreground">暂无待审核记忆</h3>
        <p className="mt-1 text-[13px] text-muted-foreground max-w-sm text-center">
          上传或同步文档后，AI 提取的内容会作为候选出现在这里，必须由你查看证据后确认。
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {/* Toolbar */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <button
            onClick={onToggleSelectAll}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-2.5 py-1.5 text-[12px] text-muted-foreground hover:text-foreground transition"
          >
            {allSelected ? (
              <CheckSquare className="h-3.5 w-3.5 text-gold" />
            ) : (
              <Square className="h-3.5 w-3.5" />
            )}
            {allSelected ? "取消全选" : "全选"}
          </button>

          {selectedIds.size > 0 && (
            <button
              onClick={onConfirmBatch}
              disabled={acting}
              className="inline-flex items-center gap-1.5 rounded-lg bg-success/10 border border-success/20 px-3 py-1.5 text-[12px] font-medium text-success hover:bg-success/20 transition disabled:opacity-50"
            >
              <CheckCircle2 className="h-3.5 w-3.5" />
              确认选中 ({selectedIds.size})
            </button>
          )}

          <button
            onClick={onConfirmAll}
            disabled={acting || selectableIds.length === 0}
            className="inline-flex items-center gap-1.5 rounded-lg bg-gold/10 border border-gold/20 px-3 py-1.5 text-[12px] font-medium text-gold hover:bg-gold/20 transition disabled:opacity-50"
          >
            <Zap className="h-3.5 w-3.5" />
            确认全部可确认项 ({selectableIds.length})
          </button>
        </div>

        <div className="flex items-center gap-2">
          <Filter className="h-3.5 w-3.5 text-muted-foreground" />
          <select
            value={typeFilter}
            onChange={(e) => onFilterChange(e.target.value)}
            className="h-8 rounded-lg border border-border bg-card px-2 text-[12px] text-foreground focus:outline-none focus:ring-1 focus:ring-gold/50"
          >
            <option value="">全部类型</option>
            {Object.entries(typeMeta).map(([key, meta]) => (
              <option key={key} value={key}>
                {meta.label}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="rounded-lg border border-gold/20 bg-gold/5 px-4 py-2.5 text-[12px] text-gold">
        <span className="font-medium">AI 只提出候选，不会自动确认</span>
        <span className="ml-1.5 text-gold/70">· 请先核对原文证据和矛盾提示，再决定确认或拒绝</span>
      </div>

      {/* Memory list */}
      <div className="space-y-2">
        {candidates.map((m) => (
          <CandidateCard
            key={m.id}
            memory={m}
            selected={selectedIds.has(m.id)}
            acting={acting}
            onToggleSelect={() => onToggleSelect(m.id)}
            onConfirm={() => onConfirm(m.id)}
            onReject={() => onReject(m.id)}
          />
        ))}
      </div>
    </div>
  );
}

export function CandidateCard({
  memory: m,
  selected,
  acting,
  onToggleSelect,
  onConfirm,
  onReject,
}: {
  memory: Memory;
  selected: boolean;
  acting: boolean;
  onToggleSelect: () => void;
  onConfirm: () => void;
  onReject: () => void;
}) {
  const meta = typeMeta[m.memory_type] || typeMeta.fact;
  const Icon = meta.icon;
  const canConfirm = memoryCanConfirm(m);

  return (
    <div
      className={`group relative overflow-hidden rounded-xl border bg-card shadow-card transition hover:shadow-md ${
        selected ? "border-gold/40 ring-1 ring-gold/20" : "border-border"
      }`}
    >
      <div className={`absolute inset-y-0 left-0 w-[3px] bg-${meta.color}`} />
      <div className="flex items-start gap-3 p-4 pl-5">
        {/* Checkbox */}
        <button
          onClick={onToggleSelect}
          disabled={!canConfirm}
          aria-label={canConfirm ? "选择候选记忆" : "证据已过期，无法选择"}
          className="mt-0.5 shrink-0 disabled:cursor-not-allowed disabled:opacity-40"
        >
          {selected ? (
            <CheckSquare className="h-4 w-4 text-gold" />
          ) : (
            <Square className="h-4 w-4 text-muted-foreground group-hover:text-foreground transition" />
          )}
        </button>

        {/* Content */}
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2 flex-wrap">
            <span
              className={`inline-flex items-center gap-1 rounded-full border border-border bg-surface-2 px-2 py-0.5 text-[10.5px] font-medium text-${meta.color}`}
            >
              <Icon className="h-3 w-3" /> {meta.label}
            </span>
            <span className="text-[10.5px] text-muted-foreground">
              AI 建议置信度 {Math.round(m.confidence * 100)}%
            </span>
            {m.deadline && (
              <span className="inline-flex items-center gap-1 text-[10.5px] text-danger">
                <Clock className="h-3 w-3" /> 截止 {new Date(m.deadline).toLocaleDateString()}
              </span>
            )}
            {m.event_time && (
              <span className="inline-flex items-center gap-1 text-[10.5px] text-muted-foreground">
                <Calendar className="h-3 w-3" /> {new Date(m.event_time).toLocaleDateString()}
              </span>
            )}
          </div>
          <h4 className="mt-1.5 text-[14px] font-semibold leading-snug text-foreground">
            {m.title}
          </h4>
          {m.content && (
            <p className="mt-1 text-[12px] leading-relaxed text-muted-foreground line-clamp-2">
              {m.content}
            </p>
          )}
          <div className="mt-3 space-y-2">
            {m.evidence.map((evidence) => {
              const target = evidenceDocumentTarget(evidence);
              return (
                <div
                  key={`${evidence.document_id}:${evidence.quote_hash}`}
                  className={`rounded-lg border px-3 py-2 ${
                    evidence.is_current
                      ? "border-success/20 bg-success/5"
                      : "border-danger/20 bg-danger/5"
                  }`}
                >
                  <div className="flex items-center justify-between gap-3 text-[10.5px]">
                    <span className={evidence.is_current ? "text-success" : "text-danger"}>
                      {evidence.is_current ? "当前原文证据" : "证据已过期，需重新提取"}
                    </span>
                    {target && (
                      <Link
                        {...documentNavigation(evidence.document_id)}
                        className="inline-flex items-center gap-1 text-gold hover:underline"
                      >
                        {evidence.document_title} · v{evidence.document_version}
                        <ArrowRight className="h-3 w-3" />
                      </Link>
                    )}
                  </div>
                  <blockquote className="mt-1.5 border-l-2 border-border pl-2 text-[11px] italic text-muted-foreground">
                    “{evidence.source_quote}”
                  </blockquote>
                </div>
              );
            })}
            {m.evidence.length === 0 && (
              <div className="rounded-lg border border-danger/20 bg-danger/5 px-3 py-2 text-[11px] text-danger">
                缺少可验证证据，无法确认
              </div>
            )}
          </div>
          {m.conflicts.length > 0 && (
            <div className="mt-3 rounded-lg border border-danger/30 bg-danger/5 p-3">
              <div className="flex items-center gap-1.5 text-[11px] font-medium text-danger">
                <AlertTriangle className="h-3.5 w-3.5" /> 存在矛盾，请对照双方证据判断
              </div>
              <div className="mt-2 space-y-2">
                {m.conflicts.map((conflict) => (
                  <div
                    key={conflict.memory_id}
                    className="rounded-md border border-danger/20 bg-card p-2.5"
                  >
                    <p className="text-[12px] font-medium text-foreground">{conflict.content}</p>
                    {conflict.evidence.map((evidence) => {
                      const target = evidenceDocumentTarget(evidence);
                      return (
                        <div
                          key={`${evidence.document_id}:${evidence.quote_hash}`}
                          className="mt-1.5 text-[10.5px] text-muted-foreground"
                        >
                          <span>“{evidence.source_quote}”</span>
                          {target && (
                            <Link
                              {...documentNavigation(evidence.document_id)}
                              className="ml-2 text-gold hover:underline"
                            >
                              {evidence.document_title} · v{evidence.document_version}
                            </Link>
                          )}
                        </div>
                      );
                    })}
                  </div>
                ))}
              </div>
            </div>
          )}
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            {m.related_person && (
              <span className="inline-flex items-center gap-1 rounded-md border border-border bg-surface-2 px-1.5 py-0.5 text-[10px] text-muted-foreground">
                <User className="h-2.5 w-2.5" /> {m.related_person}
              </span>
            )}
            {m.related_project && (
              <span className="inline-flex items-center gap-1 rounded-md border border-border bg-surface-2 px-1.5 py-0.5 text-[10px] text-muted-foreground">
                <FolderKanban className="h-2.5 w-2.5" /> {m.related_project}
              </span>
            )}
            {m.related_organization && (
              <span className="inline-flex items-center gap-1 rounded-md border border-border bg-surface-2 px-1.5 py-0.5 text-[10px] text-muted-foreground">
                <Building2 className="h-2.5 w-2.5" /> {m.related_organization}
              </span>
            )}
            {m.related_goal && (
              <span className="inline-flex items-center gap-1 rounded-md border border-border bg-surface-2 px-1.5 py-0.5 text-[10px] text-muted-foreground">
                <Target className="h-2.5 w-2.5" /> {m.related_goal}
              </span>
            )}
          </div>
        </div>

        {/* Actions */}
        <div className="shrink-0 flex items-center gap-1.5 opacity-0 group-hover:opacity-100 transition">
          <button
            onClick={onConfirm}
            disabled={acting || !canConfirm}
            title={canConfirm ? "确认这条记忆" : "证据已过期或缺失，不能确认"}
            className="inline-flex items-center gap-1 rounded-lg bg-success/10 border border-success/20 px-2.5 py-1.5 text-[11px] font-medium text-success hover:bg-success/20 transition disabled:opacity-50"
          >
            <CheckCircle2 className="h-3 w-3" /> 确认
          </button>
          <button
            onClick={onReject}
            disabled={acting}
            className="inline-flex items-center gap-1 rounded-lg bg-danger/10 border border-danger/20 px-2.5 py-1.5 text-[11px] font-medium text-danger hover:bg-danger/20 transition disabled:opacity-50"
          >
            <XCircle className="h-3 w-3" /> 拒绝
          </button>
        </div>
      </div>
    </div>
  );
}

/* ─── Timeline View ─── */

function TimelineView({ items }: { items: MemoryTimelineItem[] }) {
  if (items.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center py-20">
        <div className="flex h-16 w-16 items-center justify-center rounded-2xl bg-chart-4/10">
          <Calendar className="h-8 w-8 text-chart-4" />
        </div>
        <h3 className="mt-4 text-[16px] font-semibold text-foreground">暂无时间线数据</h3>
        <p className="mt-1 text-[13px] text-muted-foreground">
          确认候选记忆后，它们会出现在这里按时间排列。
        </p>
      </div>
    );
  }

  // Group by date
  const grouped: Record<string, MemoryTimelineItem[]> = {};
  for (const item of items) {
    const dateKey = item.date ? new Date(item.date).toLocaleDateString("zh-CN") : "未知日期";
    if (!grouped[dateKey]) grouped[dateKey] = [];
    grouped[dateKey].push(item);
  }

  return (
    <div className="max-w-3xl">
      {Object.entries(grouped).map(([dateLabel, groupItems]) => (
        <div key={dateLabel} className="relative mb-8 last:mb-0">
          {/* Date header */}
          <div className="flex items-center gap-3 mb-3">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-gold/10 border border-gold/20">
              <Calendar className="h-3.5 w-3.5 text-gold" />
            </div>
            <h3 className="text-[14px] font-semibold text-foreground">{dateLabel}</h3>
            <div className="h-px flex-1 bg-border" />
          </div>

          {/* Items */}
          <div className="ml-4 pl-6 border-l-2 border-border space-y-2">
            {groupItems.map((item) => {
              const meta = typeMeta[item.memory_type] || typeMeta.fact;
              const Icon = meta.icon;
              return (
                <div key={item.id} className="relative group">
                  <div className="absolute -left-[29px] top-1/2 -translate-y-1/2 h-3 w-3 rounded-full border-2 border-border bg-card" />
                  <div className="rounded-xl border border-border bg-card p-3 shadow-card hover:shadow-md transition">
                    <div className="flex items-center gap-2">
                      <span
                        className={`inline-flex items-center gap-1 rounded-full bg-surface-2 px-2 py-0.5 text-[10px] font-medium text-${meta.color}`}
                      >
                        <Icon className="h-2.5 w-2.5" /> {meta.label}
                      </span>
                      <span className="text-[10px] text-muted-foreground">
                        置信度 {Math.round(item.confidence * 100)}%
                      </span>
                    </div>
                    <p className="mt-1 text-[13px] font-medium text-foreground">{item.title}</p>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
}

/* ─── Graph View ─── */

function GraphView({
  graph,
  riskOverview,
}: {
  graph: MemoryGraph;
  riskOverview: RiskOpportunityOverview | null;
}) {
  const [selectedNode, setSelectedNode] = useState<string | null>(null);

  // Build adjacency map
  const adjacency: Record<string, { target: string; type: string }[]> = {};
  for (const edge of graph.edges) {
    if (!adjacency[edge.source]) adjacency[edge.source] = [];
    if (!adjacency[edge.target]) adjacency[edge.target] = [];
    adjacency[edge.source].push({ target: edge.target, type: edge.relation_type });
    adjacency[edge.target].push({ target: edge.source, type: edge.relation_type });
  }

  if (graph.nodes.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center py-20">
        <div className="flex h-16 w-16 items-center justify-center rounded-2xl bg-chart-3/10">
          <Network className="h-8 w-8 text-chart-3" />
        </div>
        <h3 className="mt-4 text-[16px] font-semibold text-foreground">暂无图谱数据</h3>
        <p className="mt-1 text-[13px] text-muted-foreground">
          确认足够多的记忆后，人物、项目、风险之间的关联网络会自动生成。
        </p>
      </div>
    );
  }

  const selectedNodeData = selectedNode ? graph.nodes.find((n) => n.id === selectedNode) : null;
  const selectedNeighbors = selectedNode
    ? (adjacency[selectedNode] || []).map((a) => ({
        ...a,
        node: graph.nodes.find((n) => n.id === a.target),
      }))
    : [];

  return (
    <div className="grid grid-cols-1 xl:grid-cols-3 gap-6">
      {/* Main graph area - node cards */}
      <div className="xl:col-span-2">
        <h3 className="text-[13px] font-medium text-foreground mb-3">
          记忆节点 ({graph.nodes.length})
        </h3>
        <div className="grid grid-cols-2 gap-2">
          {graph.nodes.map((node) => {
            const meta = typeMeta[node.memory_type] || typeMeta.fact;
            const Icon = meta.icon;
            const isSelected = selectedNode === node.id;
            const neighborCount = (adjacency[node.id] || []).length;
            return (
              <button
                key={node.id}
                onClick={() => setSelectedNode(isSelected ? null : node.id)}
                className={`flex items-start gap-3 rounded-xl border p-3 text-left transition shadow-card hover:shadow-md ${
                  isSelected
                    ? "border-gold/40 bg-gold/5 ring-1 ring-gold/20"
                    : "border-border bg-card"
                }`}
              >
                <div
                  className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-${meta.color}/12`}
                >
                  <Icon className={`h-4 w-4 text-${meta.color}`} />
                </div>
                <div className="min-w-0 flex-1">
                  <div className="text-[12px] font-medium text-foreground truncate">
                    {node.title}
                  </div>
                  <div className="mt-0.5 flex items-center gap-2 text-[10px] text-muted-foreground">
                    <span>{Math.round(node.confidence * 100)}%</span>
                    {neighborCount > 0 && (
                      <span className="flex items-center gap-0.5">
                        <GitBranch className="h-2.5 w-2.5" /> {neighborCount}
                      </span>
                    )}
                  </div>
                </div>
              </button>
            );
          })}
        </div>

        {/* Edges list */}
        <h3 className="text-[13px] font-medium text-foreground mt-6 mb-3">
          关联关系 ({graph.edges.length})
        </h3>
        <div className="space-y-1.5">
          {graph.edges.map((edge, i) => {
            const source = graph.nodes.find((n) => n.id === edge.source);
            const target = graph.nodes.find((n) => n.id === edge.target);
            const color = relationColors[edge.relation_type] || "#94a3b8";
            return (
              <div
                key={i}
                className="flex items-center gap-2 rounded-lg border border-border bg-card px-3 py-2 text-[11px]"
              >
                <span className="font-medium text-foreground truncate max-w-[120px]">
                  {source?.title || edge.source}
                </span>
                <span
                  className="shrink-0 rounded-full px-1.5 py-0.5 text-[9px] font-medium text-white"
                  style={{ backgroundColor: color }}
                >
                  {edge.relation_type}
                </span>
                <ArrowRight className="h-3 w-3 shrink-0 text-muted-foreground" />
                <span className="font-medium text-foreground truncate max-w-[120px]">
                  {target?.title || edge.target}
                </span>
              </div>
            );
          })}
        </div>
      </div>

      {/* Right sidebar - detail panel + risk overview */}
      <div className="space-y-4">
        {/* Selected node detail */}
        {selectedNodeData && (
          <div className="rounded-xl border border-gold/30 bg-gold/5 p-4">
            <div className="flex items-center gap-2 text-[12px] font-medium text-gold mb-2">
              <Target className="h-3.5 w-3.5" />
              选中节点
            </div>
            <h4 className="text-[14px] font-semibold text-foreground">{selectedNodeData.title}</h4>
            <div className="mt-1 flex items-center gap-2 text-[11px] text-muted-foreground">
              <span>{typeMeta[selectedNodeData.memory_type]?.label}</span>
              <span>·</span>
              <span>置信度 {Math.round(selectedNodeData.confidence * 100)}%</span>
            </div>
            {selectedNeighbors.length > 0 && (
              <div className="mt-3 space-y-1.5">
                <div className="text-[10.5px] text-muted-foreground font-medium">关联记忆：</div>
                {selectedNeighbors.map((n, i) => (
                  <div key={i} className="flex items-center gap-1.5 text-[11px]">
                    <span
                      className="shrink-0 rounded-full px-1 py-0.5 text-[8px] text-white font-medium"
                      style={{ backgroundColor: relationColors[n.type] || "#94a3b8" }}
                    >
                      {n.type}
                    </span>
                    <span className="text-foreground truncate">{n.node?.title || n.target}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* Risk overview */}
        {riskOverview && (
          <div className="rounded-xl border border-border bg-card p-4">
            <div className="flex items-center gap-2 text-[12px] font-medium text-foreground mb-3">
              <ShieldAlert className="h-3.5 w-3.5 text-warning" />
              风险与机会概览
            </div>
            <div className="space-y-3">
              {riskOverview.risks.length > 0 && (
                <div>
                  <div className="text-[10.5px] text-danger font-medium mb-1.5">
                    ⚠️ 风险 ({riskOverview.risks.length})
                  </div>
                  <div className="space-y-1">
                    {riskOverview.risks.slice(0, 3).map((r) => (
                      <div key={r.id} className="text-[11px] text-foreground truncate">
                        {r.title}
                      </div>
                    ))}
                  </div>
                </div>
              )}
              {riskOverview.opportunities.length > 0 && (
                <div>
                  <div className="text-[10.5px] text-success font-medium mb-1.5">
                    💡 机会 ({riskOverview.opportunities.length})
                  </div>
                  <div className="space-y-1">
                    {riskOverview.opportunities.slice(0, 3).map((o) => (
                      <div key={o.id} className="text-[11px] text-foreground truncate">
                        {o.title}
                      </div>
                    ))}
                  </div>
                </div>
              )}
              {riskOverview.pending_decisions.length > 0 && (
                <div>
                  <div className="text-[10.5px] text-chart-3 font-medium mb-1.5">
                    🎯 待决策 ({riskOverview.pending_decisions.length})
                  </div>
                  <div className="space-y-1">
                    {riskOverview.pending_decisions.slice(0, 3).map((d) => (
                      <div key={d.id} className="text-[11px] text-foreground truncate">
                        {d.title}
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

/* ─── Shared list item (search results) ─── */

function MemoryListItem({ memory: m }: { memory: Memory }) {
  const meta = typeMeta[m.memory_type] || typeMeta.fact;
  const Icon = meta.icon;
  return (
    <div className="flex items-center gap-3 rounded-xl border border-border bg-card p-3 shadow-card">
      <div
        className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-${meta.color}/12`}
      >
        <Icon className={`h-4 w-4 text-${meta.color}`} />
      </div>
      <div className="min-w-0 flex-1">
        <div className="text-[12px] font-medium text-foreground truncate">{m.title}</div>
        <div className="text-[10.5px] text-muted-foreground truncate">{m.content}</div>
      </div>
      <span
        className={`shrink-0 rounded-full border border-border px-2 py-0.5 text-[10px] ${
          m.status === "confirmed"
            ? "text-success border-success/20"
            : "text-warning border-warning/20"
        }`}
      >
        {m.status === "confirmed" ? "已确认" : "候选"}
      </span>
    </div>
  );
}
