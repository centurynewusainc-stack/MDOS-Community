import { createFileRoute } from "@tanstack/react-router";
import { useState, useEffect } from "react";
import { Sidebar } from "@/components/os/Sidebar";
import { TopBar } from "@/components/os/TopBar";
import { useAuth } from "@/lib/auth/AuthProvider";
import { toast } from "sonner";
import {
  Clock,
  FileText,
  Mail,
  MessageSquare,
  Calendar,
  Brain,
  CheckCircle2,
  Scale,
  Filter,
  Loader2,
  AlertTriangle,
  Star,
  TrendingUp,
} from "lucide-react";

export const Route = createFileRoute("/timeline")({
  component: TimelinePage,
  head: () => ({
    meta: [
      { title: "跨来源时间线 · MDOS" },
      {
        name: "description",
        content: "同一事项在文档、邮件、聊天、会议中的连续时间线。",
      },
    ],
  }),
});

const sourceMeta: Record<string, { label: string; color: string; icon: any }> = {
  document: { label: "文档", color: "chart-1", icon: FileText },
  email: { label: "邮件", color: "chart-2", icon: Mail },
  chat: { label: "聊天", color: "chart-3", icon: MessageSquare },
  meeting: { label: "会议", color: "chart-4", icon: Calendar },
  memory: { label: "记忆", color: "gold", icon: Brain },
  action: { label: "行动", color: "chart-5", icon: CheckCircle2 },
  decision: { label: "决策", color: "destructive", icon: Scale },
};

const categoryMeta: Record<string, { label: string; color: string }> = {
  progress: { label: "进展", color: "chart-1" },
  decision: { label: "决策", color: "destructive" },
  risk: { label: "风险", color: "destructive" },
  milestone: { label: "里程碑", color: "gold" },
  communication: { label: "沟通", color: "chart-3" },
};

interface TimelineEvent {
  id: string;
  source_type: string;
  source_id?: string;
  source_title?: string;
  title: string;
  description?: string;
  event_time?: string;
  event_type?: string;
  entity_key?: string;
  entity_type?: string;
  ai_category?: string;
  ai_importance?: number;
  created_at?: string;
}

interface TimelineStats {
  total: number;
  by_source: Record<string, number>;
  by_category: Record<string, number>;
}

function TimelinePage() {
  const { user, org, loading: authLoading } = useAuth();
  const [events, setEvents] = useState<TimelineEvent[]>([]);
  const [stats, setStats] = useState<TimelineStats | null>(null);
  const [loading, setLoading] = useState(true);
  const [sourceFilter, setSourceFilter] = useState<string>("");
  const [selectedEvent, setSelectedEvent] = useState<TimelineEvent | null>(null);

  useEffect(() => {
    if (!org) return;
    loadData();
  }, [org, sourceFilter]);

  async function loadData() {
    if (!org) return;
    setLoading(true);
    try {
      const params = new URLSearchParams({ org_id: org.id });
      if (sourceFilter) params.set("source_type", sourceFilter);

      const [eventsRes, statsRes] = await Promise.allSettled([
        fetch(`/api/v1/timeline?${params}`).then((r) => r.json()),
        fetch(`/api/v1/timeline/stats?org_id=${org.id}`).then((r) => r.json()),
      ]);

      if (eventsRes.status === "fulfilled") setEvents(eventsRes.value.items || []);
      if (statsRes.status === "fulfilled") setStats(statsRes.value);
    } catch (err) {
      console.error("Failed to load timeline:", err);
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

  // Group events by date
  const grouped: Record<string, TimelineEvent[]> = {};
  for (const ev of events) {
    const dateKey = ev.event_time
      ? new Date(ev.event_time).toLocaleDateString("zh-CN")
      : "未知日期";
    if (!grouped[dateKey]) grouped[dateKey] = [];
    grouped[dateKey].push(ev);
  }

  return (
    <div className="flex h-screen w-full overflow-hidden bg-background">
      <Sidebar />
      <div className="flex flex-1 flex-col min-w-0">
        <TopBar />
        <div className="flex flex-1 min-h-0">
          {/* Left: Timeline */}
          <div className="flex flex-col w-[480px] border-r border-border bg-card">
            {/* Header */}
            <div className="shrink-0 border-b border-border px-4 py-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Clock className="h-4 w-4 text-gold" />
                  <span className="text-[14px] font-semibold text-foreground">跨来源时间线</span>
                  <span className="rounded-full bg-surface px-2 py-0.5 text-[10px] text-muted-foreground">
                    {events.length}
                  </span>
                </div>
              </div>

              {/* Source filter */}
              <div className="mt-2 flex gap-1 flex-wrap">
                <button
                  onClick={() => setSourceFilter("")}
                  className={`rounded-full px-2.5 py-0.5 text-[10.5px] transition ${
                    sourceFilter === ""
                      ? "bg-gold/10 text-gold border border-gold/30"
                      : "bg-surface text-muted-foreground border border-border hover:text-foreground"
                  }`}
                >
                  全部
                </button>
                {Object.entries(sourceMeta).map(([key, meta]) => (
                  <button
                    key={key}
                    onClick={() => setSourceFilter(key)}
                    className={`rounded-full px-2.5 py-0.5 text-[10.5px] transition ${
                      sourceFilter === key
                        ? "bg-gold/10 text-gold border border-gold/30"
                        : "bg-surface text-muted-foreground border border-border hover:text-foreground"
                    }`}
                  >
                    {meta.label}
                  </button>
                ))}
              </div>
            </div>

            {/* Stats bar */}
            {stats && (
              <div className="shrink-0 border-b border-border px-4 py-2 flex gap-3">
                <span className="text-[11px] text-muted-foreground">
                  共 <span className="text-foreground font-medium">{stats.total}</span> 条记录
                </span>
                {Object.entries(stats.by_source).map(([src, count]) => {
                  const meta = sourceMeta[src];
                  return meta ? (
                    <span key={src} className="text-[11px] text-muted-foreground">
                      {meta.label} <span className="text-foreground">{count}</span>
                    </span>
                  ) : null;
                })}
              </div>
            )}

            {/* Events grouped by date */}
            <div className="flex-1 overflow-y-auto">
              {Object.keys(grouped).length === 0 ? (
                <div className="flex flex-col items-center justify-center py-16 text-center">
                  <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-surface">
                    <Clock className="h-6 w-6 text-muted-foreground" />
                  </div>
                  <p className="mt-3 text-[13px] text-muted-foreground">暂无时间线事件</p>
                  <p className="mt-1 text-[11px] text-muted-foreground">
                    上传文档、同步邮件、创建会议后自动生成
                  </p>
                </div>
              ) : (
                Object.entries(grouped).map(([date, dateEvents]) => (
                  <div key={date}>
                    <div className="sticky top-0 bg-card border-b border-border px-4 py-1.5 z-10">
                      <span className="text-[11px] font-medium text-muted-foreground">{date}</span>
                    </div>
                    {dateEvents.map((ev) => {
                      const src = sourceMeta[ev.source_type] || sourceMeta.document;
                      const Icon = src.icon;
                      const cat = ev.ai_category ? categoryMeta[ev.ai_category] : null;
                      return (
                        <button
                          key={ev.id}
                          onClick={() => setSelectedEvent(ev)}
                          className={`w-full text-left border-b border-border px-4 py-3 transition hover:bg-surface-2/60 ${
                            selectedEvent?.id === ev.id ? "bg-gold/5 border-l-2 border-l-gold" : ""
                          }`}
                        >
                          <div className="flex items-start gap-2.5">
                            <div
                              className={`mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-${src.color}/10`}
                            >
                              <Icon className={`h-3.5 w-3.5 text-${src.color}`} />
                            </div>
                            <div className="min-w-0 flex-1">
                              <p className="text-[12px] font-medium text-foreground truncate">
                                {ev.title}
                              </p>
                              {ev.description && (
                                <p className="mt-0.5 text-[11px] text-muted-foreground truncate">
                                  {ev.description}
                                </p>
                              )}
                              <div className="mt-1 flex items-center gap-2">
                                <span className="text-[10px] text-muted-foreground">
                                  {ev.event_time
                                    ? new Date(ev.event_time).toLocaleTimeString("zh-CN", {
                                        hour: "2-digit",
                                        minute: "2-digit",
                                      })
                                    : ""}
                                </span>
                                {cat && (
                                  <span
                                    className={`rounded-full px-1.5 py-0.5 text-[9px] font-medium bg-${cat.color}/10 text-${cat.color}`}
                                  >
                                    {cat.label}
                                  </span>
                                )}
                                {ev.ai_importance != null && ev.ai_importance >= 0.7 && (
                                  <Star className="h-3 w-3 text-gold" />
                                )}
                              </div>
                            </div>
                          </div>
                        </button>
                      );
                    })}
                  </div>
                ))
              )}
            </div>
          </div>

          {/* Right: Detail */}
          <div className="flex-1 overflow-y-auto">
            {selectedEvent ? (
              <div className="p-6">
                <div className="max-w-3xl">
                  <div className="flex items-center gap-2 mb-2">
                    {(() => {
                      const src = sourceMeta[selectedEvent.source_type] || sourceMeta.document;
                      const Icon = src.icon;
                      return (
                        <span
                          className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-medium bg-${src.color}/10 text-${src.color}`}
                        >
                          <Icon className="h-3 w-3" />
                          {src.label}
                        </span>
                      );
                    })()}
                    {selectedEvent.ai_category && (
                      <span
                        className={`inline-flex items-center rounded-full px-2 py-0.5 text-[10px] font-medium ${
                          selectedEvent.ai_category === "decision"
                            ? "bg-destructive/10 text-destructive"
                            : selectedEvent.ai_category === "risk"
                              ? "bg-destructive/10 text-destructive"
                              : "bg-chart-1/10 text-chart-1"
                        }`}
                      >
                        {categoryMeta[selectedEvent.ai_category]?.label ||
                          selectedEvent.ai_category}
                      </span>
                    )}
                  </div>

                  <h2 className="text-[20px] font-bold text-foreground">{selectedEvent.title}</h2>

                  <div className="mt-3 flex items-center gap-4 text-[12px] text-muted-foreground">
                    <span className="flex items-center gap-1">
                      <Clock className="h-3 w-3" />
                      {selectedEvent.event_time
                        ? new Date(selectedEvent.event_time).toLocaleString()
                        : "未知时间"}
                    </span>
                    {selectedEvent.ai_importance != null && (
                      <span className="flex items-center gap-1">
                        <TrendingUp className="h-3 w-3" />
                        重要度: {Math.round(selectedEvent.ai_importance * 100)}%
                      </span>
                    )}
                  </div>

                  {selectedEvent.description && (
                    <div className="mt-4 rounded-lg border border-border bg-surface p-4">
                      <p className="text-[13px] text-foreground leading-relaxed">
                        {selectedEvent.description}
                      </p>
                    </div>
                  )}

                  {selectedEvent.source_title && (
                    <div className="mt-4 text-[12px] text-muted-foreground">
                      来源:{" "}
                      <span className="text-foreground font-medium">
                        {selectedEvent.source_title}
                      </span>
                    </div>
                  )}
                </div>
              </div>
            ) : (
              <div className="flex h-full flex-col items-center justify-center text-center">
                <div className="flex h-16 w-16 items-center justify-center rounded-2xl bg-surface">
                  <Clock className="h-8 w-8 text-muted-foreground" />
                </div>
                <h3 className="mt-4 text-[16px] font-semibold text-foreground">选择一条事件</h3>
                <p className="mt-1 text-[13px] text-muted-foreground max-w-sm">
                  从左侧时间线选择事件查看详情、来源和关联关系
                </p>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
