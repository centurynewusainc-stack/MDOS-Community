import { createFileRoute } from "@tanstack/react-router";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Brain,
  CalendarDays,
  ChevronLeft,
  ChevronRight,
  Clock,
  ExternalLink,
  FileText,
  GitBranch,
  Loader2,
  MapPin,
  Repeat2,
  Sparkles,
  Users,
  X,
} from "lucide-react";
import { toast } from "sonner";

import { Sidebar } from "@/components/os/Sidebar";
import { TopBar } from "@/components/os/TopBar";
import { useManagedDialogFocus } from "@/components/continuity/useManagedDialogFocus";
import {
  APIError,
  calendarAPI,
  continuityAPI,
  type CalendarEventDetail,
  type CalendarEventSummary,
  type ContinuityAccount,
  type ContinuityAnalysisResult,
  type ContinuityCollection,
} from "@/lib/api/client";
import { useAuth } from "@/lib/auth/AuthProvider";
import {
  collectCalendarRange,
  continuityAnalysisPresentation,
  createLatestRequestController,
  evidencePresentation,
  formatEvidenceTime,
} from "@/lib/continuity";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/calendar")({
  component: CalendarPage,
  head: () => ({
    meta: [
      { title: "日历证据 · MDOS" },
      { name: "description", content: "只读会议证据、会前资料与连续事项。" },
    ],
  }),
});

type ViewMode = "month" | "week";

// Route-local testable selector; TanStack route modules intentionally export helpers.
// eslint-disable-next-line react-refresh/only-export-components
export function calendarCollectionsForAccount(
  collections: ContinuityCollection[],
  accountId: string,
): ContinuityCollection[] {
  return accountId
    ? collections.filter((collection) => collection.account_id === accountId)
    : collections;
}

// eslint-disable-next-line react-refresh/only-export-components
export function applyCalendarAccountChange(
  value: string,
  onAccountChange: (value: string) => void,
  onCalendarChange: (value: string) => void,
): void {
  onAccountChange(value);
  onCalendarChange("");
}

function cancellationLabel(state: CalendarEventSummary["cancellation_state"]) {
  if (state === "cancelled") return "已取消";
  if (state === "deleted") return "来源已删除";
  return "已安排";
}

export function CalendarEventDrawer({
  detail,
  analysis = null,
  onClose,
  onAnalyze,
}: {
  detail: CalendarEventDetail;
  analysis?: ContinuityAnalysisResult | null;
  onClose: () => void;
  onAnalyze: () => void;
}) {
  const unavailable = detail.evidence_status === "evidence_unavailable";
  const evidence = evidencePresentation(detail.evidence_status);
  const analysisState = analysis ? continuityAnalysisPresentation(analysis) : null;
  const drawerRef = useManagedDialogFocus<HTMLElement>(true, onClose, false);
  return (
    <aside
      ref={drawerRef}
      tabIndex={-1}
      role="dialog"
      aria-modal="false"
      aria-labelledby={`event-${detail.id}`}
      className="h-full overflow-y-auto border-l border-border bg-card p-5 shadow-elevated"
    >
      <div className="flex items-start justify-between gap-3">
        <div>
          <span
            className={cn(
              "rounded-full px-2 py-0.5 text-[10px] font-medium",
              detail.cancellation_state === "scheduled"
                ? "bg-success/10 text-success"
                : "bg-danger/10 text-danger",
            )}
          >
            {cancellationLabel(detail.cancellation_state)}
          </span>
          <h2
            id={`event-${detail.id}`}
            className="mt-3 font-display text-[28px] leading-tight text-foreground"
          >
            {unavailable ? "不可用的日历证据" : detail.title || "未命名事件"}
          </h2>
        </div>
        <button
          type="button"
          aria-label="关闭事件详情"
          onClick={onClose}
          className="rounded-lg border border-border p-1.5 text-muted-foreground focus-visible:ring-focus"
        >
          <X className="h-4 w-4" />
        </button>
      </div>
      {!unavailable && (
        <div className="mt-4 space-y-2 rounded-xl border border-border bg-background p-3 text-[11px]">
          <p className="flex items-center gap-2">
            <Clock className="h-3.5 w-3.5 text-gold" />
            <span>
              {formatEvidenceTime(detail.start_time)} — {formatEvidenceTime(detail.end_time)}
            </span>
          </p>
          {detail.location && (
            <p className="flex items-center gap-2">
              <MapPin className="h-3.5 w-3.5 text-gold" />
              <span>{detail.location}</span>
            </p>
          )}
          {detail.source && (
            <p className="flex items-center gap-2">
              <CalendarDays className="h-3.5 w-3.5 text-gold" />
              <span>{detail.source.calendar_name}</span>
            </p>
          )}
          {detail.recurrence?.is_instance && (
            <p className="flex items-center gap-2">
              <Repeat2 className="h-3.5 w-3.5 text-[#6657A6]" />
              <span>重复会议实例</span>
            </p>
          )}
        </div>
      )}
      {unavailable ? (
        <div className="mt-4 rounded-xl border border-border bg-surface-2/45 p-4 text-center">
          <p className="text-[13px] font-medium text-foreground">{evidence.label}</p>
          <p className="mt-1 text-[11px] leading-5 text-muted-foreground">{evidence.detail}</p>
        </div>
      ) : (
        <>
          {detail.description && (
            <section className="mt-5">
              <h3 className="text-[11px] font-semibold text-foreground">会议说明</h3>
              <p className="mt-2 whitespace-pre-wrap text-[12px] leading-6 text-muted-foreground">
                {detail.description}
              </p>
            </section>
          )}
          <section className="mt-5" aria-labelledby="participants-heading">
            <div className="flex items-center gap-2">
              <Users className="h-4 w-4 text-[#6657A6]" />
              <h3 id="participants-heading" className="text-[11px] font-semibold text-foreground">
                组织者与参与人
              </h3>
            </div>
            <div className="mt-2 space-y-1.5">
              {detail.organizer && (
                <div className="rounded-lg border border-border px-3 py-2 text-[11px]">
                  <span className="font-medium text-foreground">
                    {detail.organizer.name || detail.organizer.email || "组织者"}
                  </span>
                  <span className="ml-2 text-muted-foreground">组织者</span>
                </div>
              )}
              {detail.attendees.map((person, index) => (
                <div
                  key={`${person.email}-${index}`}
                  className="rounded-lg border border-border px-3 py-2 text-[11px]"
                >
                  <span className="font-medium text-foreground">
                    {person.name || person.email || "参与人"}
                  </span>
                  <span className="ml-2 text-muted-foreground">
                    {person.response_status || "状态未知"}
                  </span>
                </div>
              ))}
            </div>
          </section>
          {detail.source?.web_url && (
            <a
              href={detail.source.web_url}
              target="_blank"
              rel="noreferrer"
              className="mt-4 inline-flex items-center gap-1 text-[11px] text-gold underline underline-offset-4 focus-visible:ring-focus"
            >
              <ExternalLink className="h-3 w-3" /> 在 Outlook 中查看来源
            </a>
          )}
          <section className="mt-5 grid gap-3">
            <div className="rounded-xl border border-border p-3">
              <div className="flex items-center gap-2">
                <Brain className="h-4 w-4 text-success" />
                <h3 className="text-[11px] font-semibold text-foreground">相关记忆</h3>
              </div>
              {detail.related_memories.length ? (
                <ul className="mt-2 space-y-1">
                  {detail.related_memories.map((memory) => (
                    <li key={memory.id} className="text-[11px] text-foreground">
                      {memory.title}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="mt-2 text-[10px] text-muted-foreground">暂无当前可见记忆</p>
              )}
            </div>
            <div className="rounded-xl border border-border p-3">
              <div className="flex items-center gap-2">
                <GitBranch className="h-4 w-4 text-[#6657A6]" />
                <h3 className="text-[11px] font-semibold text-foreground">连续事项</h3>
              </div>
              {detail.continuity_items.length ? (
                <ul className="mt-2 space-y-1">
                  {detail.continuity_items.map((item) => (
                    <li key={item.id}>
                      <a
                        href={`/continuity?thread=${item.thread_id}`}
                        className="text-[11px] text-[#6657A6] underline underline-offset-4"
                      >
                        {item.thread_title}
                      </a>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="mt-2 text-[10px] text-muted-foreground">暂无已关联事项</p>
              )}
            </div>
            <div className="rounded-xl border border-gold/25 bg-gold/5 p-3">
              <div className="flex items-center gap-2">
                <FileText className="h-4 w-4 text-gold" />
                <h3 className="text-[11px] font-semibold text-foreground">会前资料候选</h3>
              </div>
              {detail.pre_meeting_candidates.length ? (
                <ul className="mt-2 space-y-1">
                  {detail.pre_meeting_candidates.map((candidate) => (
                    <li key={candidate.document_id} className="text-[11px] text-foreground">
                      {candidate.evidence_status === "available"
                        ? candidate.title || "未命名文档"
                        : "证据不可用"}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="mt-2 text-[10px] text-muted-foreground">暂无会前资料候选</p>
              )}
            </div>
          </section>
          <button
            type="button"
            onClick={onAnalyze}
            className="mt-5 inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-[#6657A6] px-3 py-2 text-[12px] font-medium text-white focus-visible:ring-focus"
          >
            <Sparkles className="h-3.5 w-3.5" /> 生成候选分析
          </button>
          {analysisState && (
            <div
              role="status"
              className={cn(
                "mt-3 rounded-xl border p-3 text-[11px]",
                analysisState.candidateReady
                  ? "border-success/25 bg-success/5"
                  : "border-border bg-surface-2/45",
              )}
            >
              <p className="font-medium text-foreground">{analysisState.title}</p>
              <p className="mt-1 leading-5 text-muted-foreground">{analysisState.detail}</p>
              {analysisState.candidateReady && analysis?.continuity_thread_id && (
                <a
                  href={`/continuity?thread=${analysis.continuity_thread_id}`}
                  className="mt-2 inline-flex text-[#6657A6] underline underline-offset-4"
                >
                  查看并确认连续事项候选
                </a>
              )}
            </div>
          )}
        </>
      )}
    </aside>
  );
}

function eventForDay(event: CalendarEventSummary, day: Date) {
  if (!event.start_time) return false;
  const start = new Date(event.start_time);
  return (
    start.getFullYear() === day.getFullYear() &&
    start.getMonth() === day.getMonth() &&
    start.getDate() === day.getDate()
  );
}

function CalendarCanvas({
  days,
  events,
  viewMode,
  onSelect,
}: {
  days: Date[];
  events: CalendarEventSummary[];
  viewMode: ViewMode;
  onSelect: (id: string) => void;
}) {
  if (viewMode === "month")
    return (
      <div className="grid min-w-[720px] grid-cols-7 gap-px overflow-hidden rounded-xl border border-border bg-border">
        {["日", "一", "二", "三", "四", "五", "六"].map((label) => (
          <div
            key={label}
            className="bg-card p-2 text-center text-[10px] font-medium text-muted-foreground"
          >
            {label}
          </div>
        ))}
        {days.map((day) => (
          <div key={day.toISOString()} className="min-h-28 bg-card p-2">
            <time className="font-mono text-[10px] text-muted-foreground">{day.getDate()}</time>
            <div className="mt-2 space-y-1">
              {events
                .filter((event) => eventForDay(event, day))
                .slice(0, 4)
                .map((event) => (
                  <button
                    key={event.id}
                    type="button"
                    onClick={() => onSelect(event.id)}
                    className={cn(
                      "block w-full truncate rounded-md border-l-2 px-2 py-1 text-left text-[10px] focus-visible:ring-focus",
                      event.cancellation_state === "scheduled"
                        ? "border-l-gold bg-gold/8 text-foreground"
                        : "border-l-danger bg-danger/5 text-muted-foreground",
                    )}
                  >
                    {event.title || "未命名事件"}
                  </button>
                ))}
            </div>
          </div>
        ))}
      </div>
    );
  return (
    <div className="grid min-w-[720px] grid-cols-7 gap-px overflow-hidden rounded-xl border border-border bg-border">
      {days.map((day) => (
        <section key={day.toISOString()} className="min-h-[520px] bg-card">
          <header className="border-b border-border p-3 text-center">
            <p className="text-[10px] text-muted-foreground">
              {day.toLocaleDateString("zh-CN", { weekday: "short" })}
            </p>
            <p className="mt-1 font-display text-[22px] text-foreground">{day.getDate()}</p>
          </header>
          <div className="space-y-2 p-2">
            {events
              .filter((event) => eventForDay(event, day))
              .map((event) => (
                <button
                  key={event.id}
                  type="button"
                  onClick={() => onSelect(event.id)}
                  className={cn(
                    "w-full rounded-lg border p-2 text-left focus-visible:ring-focus",
                    event.cancellation_state === "scheduled"
                      ? "border-gold/25 bg-gold/5"
                      : "border-danger/20 bg-danger/5",
                  )}
                >
                  <span className="block truncate text-[11px] font-medium text-foreground">
                    {event.title || "未命名事件"}
                  </span>
                  <span className="mt-1 block font-mono text-[9px] text-muted-foreground">
                    {new Date(event.start_time || "").toLocaleTimeString("zh-CN", {
                      hour: "2-digit",
                      minute: "2-digit",
                    })}
                  </span>
                </button>
              ))}
          </div>
        </section>
      ))}
    </div>
  );
}

function getRange(current: Date, mode: ViewMode) {
  const from = new Date(current);
  const to = new Date(current);
  if (mode === "week") {
    from.setDate(from.getDate() - from.getDay());
    to.setDate(from.getDate() + 6);
  } else {
    from.setDate(1);
    to.setMonth(to.getMonth() + 1, 0);
  }
  from.setHours(0, 0, 0, 0);
  to.setHours(23, 59, 59, 999);
  return { from, to };
}
function calendarDays(current: Date, mode: ViewMode) {
  const { from, to } = getRange(current, mode);
  if (mode === "week")
    return Array.from({ length: 7 }, (_, index) => {
      const day = new Date(from);
      day.setDate(day.getDate() + index);
      return day;
    });
  const start = new Date(from);
  start.setDate(start.getDate() - start.getDay());
  const end = new Date(to);
  end.setDate(end.getDate() + (6 - end.getDay()));
  const days: Date[] = [];
  for (let day = new Date(start); day <= end; day.setDate(day.getDate() + 1))
    days.push(new Date(day));
  return days;
}

export function CalendarFilterControls({
  accounts,
  collections,
  accountId,
  calendarId,
  viewMode,
  onAccountChange,
  onCalendarChange,
  onViewModeChange,
  onNavigate,
  onToday,
}: {
  accounts: ContinuityAccount[];
  collections: ContinuityCollection[];
  accountId: string;
  calendarId: string;
  viewMode: ViewMode;
  onAccountChange: (value: string) => void;
  onCalendarChange: (value: string) => void;
  onViewModeChange: (value: ViewMode) => void;
  onNavigate: (delta: number) => void;
  onToday: () => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <select
        aria-label="账号筛选"
        value={accountId}
        onChange={(event) =>
          applyCalendarAccountChange(event.target.value, onAccountChange, onCalendarChange)
        }
        className="h-9 rounded-lg border border-border bg-background px-2 text-[11px]"
      >
        <option value="">全部账号</option>
        {accounts
          .filter((account) => account.channels.includes("calendar"))
          .map((account) => (
            <option key={account.id} value={account.id}>
              {account.primary_email || account.display_name}
            </option>
          ))}
      </select>
      <select
        aria-label="日历筛选"
        value={calendarId}
        onChange={(event) => onCalendarChange(event.target.value)}
        className="h-9 rounded-lg border border-border bg-background px-2 text-[11px]"
      >
        <option value="">全部日历</option>
        {calendarCollectionsForAccount(collections, accountId)
          .filter((collection) => Boolean(collection.local_source_id))
          .map((collection) => (
            <option key={collection.id} value={collection.local_source_id || ""}>
              {collection.name}
            </option>
          ))}
      </select>
      <div className="flex rounded-lg border border-border">
        {(["week", "month"] as ViewMode[]).map((mode) => (
          <button
            key={mode}
            type="button"
            onClick={() => onViewModeChange(mode)}
            className={cn(
              "px-3 py-2 text-[11px] focus-visible:ring-focus",
              viewMode === mode && "bg-gold/10 text-gold",
            )}
          >
            {mode === "week" ? "周" : "月"}
          </button>
        ))}
      </div>
      <button
        type="button"
        aria-label="上一时段"
        onClick={() => onNavigate(-1)}
        className="rounded-lg border border-border p-2 text-muted-foreground focus-visible:ring-focus"
      >
        <ChevronLeft className="h-4 w-4" />
      </button>
      <button
        type="button"
        onClick={onToday}
        className="rounded-lg border border-border px-3 py-2 text-[11px] focus-visible:ring-focus"
      >
        今天
      </button>
      <button
        type="button"
        aria-label="下一时段"
        onClick={() => onNavigate(1)}
        className="rounded-lg border border-border p-2 text-muted-foreground focus-visible:ring-focus"
      >
        <ChevronRight className="h-4 w-4" />
      </button>
    </div>
  );
}

function CalendarPage() {
  const { user, org, loading: authLoading } = useAuth();
  const [events, setEvents] = useState<CalendarEventSummary[]>([]);
  const [accounts, setAccounts] = useState<ContinuityAccount[]>([]);
  const [collections, setCollections] = useState<ContinuityCollection[]>([]);
  const [accountId, setAccountId] = useState("");
  const [calendarId, setCalendarId] = useState("");
  const [viewMode, setViewMode] = useState<ViewMode>("week");
  const [currentDate, setCurrentDate] = useState(new Date());
  const [detail, setDetail] = useState<CalendarEventDetail | null>(null);
  const [analysis, setAnalysis] = useState<ContinuityAnalysisResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [incomplete, setIncomplete] = useState(false);
  const listRequests = useRef(createLatestRequestController());
  const detailRequests = useRef(createLatestRequestController());
  const analysisRequests = useRef(createLatestRequestController());
  const displayedDetailId = useRef<string | null>(null);
  const days = useMemo(() => calendarDays(currentDate, viewMode), [currentDate, viewMode]);

  const loadEvents = useCallback(async () => {
    if (!org) return;
    const token = listRequests.current.begin();
    setLoading(true);
    const { from, to } = getRange(currentDate, viewMode);
    try {
      const result = await collectCalendarRange((cursor) =>
        calendarAPI.listEvents(org.id, {
          account_id: accountId || undefined,
          calendar_id: calendarId || undefined,
          from_time: from.toISOString(),
          to_time: to.toISOString(),
          cursor,
          page_size: 100,
        }),
      );
      if (!listRequests.current.isCurrent(token)) return;
      setEvents(result.items);
      setIncomplete(result.incomplete);
    } catch {
      if (!listRequests.current.isCurrent(token)) return;
      setEvents([]);
      toast.error("无法读取日历证据");
    } finally {
      if (listRequests.current.isCurrent(token)) setLoading(false);
    }
  }, [accountId, calendarId, currentDate, org, viewMode]);
  useEffect(() => {
    if (!org) return;
    void continuityAPI
      .listAccounts(org.id)
      .then(async (rows) => {
        setAccounts(rows);
        const groups = await Promise.all(
          rows
            .filter((account) => account.channels.includes("calendar"))
            .map((account) => continuityAPI.listCollections(org.id, account.id).catch(() => [])),
        );
        setCollections(groups.flat().filter((item) => item.channel === "calendar"));
      })
      .catch(() => setAccounts([]));
  }, [org]);
  useEffect(() => {
    void loadEvents();
  }, [loadEvents]);
  const selectEvent = async (id: string) => {
    if (!org) return;
    const token = detailRequests.current.begin();
    analysisRequests.current.invalidate();
    displayedDetailId.current = null;
    setDetail(null);
    setAnalysis(null);
    setLoadingDetail(true);
    try {
      const nextDetail = await calendarAPI.getEvent(org.id, id);
      if (!detailRequests.current.isCurrent(token)) return;
      displayedDetailId.current = nextDetail.id;
      setDetail(nextDetail);
    } catch {
      if (!detailRequests.current.isCurrent(token)) return;
      toast.error("无法读取事件当前证据");
    } finally {
      if (detailRequests.current.isCurrent(token)) setLoadingDetail(false);
    }
  };
  const analyzeDetail = async () => {
    if (!org || !detail) return;
    const targetId = detail.id;
    const token = analysisRequests.current.begin();
    try {
      const result = await calendarAPI.analyzeEvent(org.id, targetId);
      if (!analysisRequests.current.isCurrent(token) || displayedDetailId.current !== targetId)
        return;
      setAnalysis(result);
      const presentation = continuityAnalysisPresentation(result);
      if (presentation.candidateReady) toast.success(presentation.title);
    } catch (error) {
      if (!analysisRequests.current.isCurrent(token) || displayedDetailId.current !== targetId)
        return;
      const stale = error instanceof APIError && error.status === 409;
      setAnalysis({
        status: stale ? "stale" : "failed",
        memory_ids: [],
        continuity_thread_id: null,
        error_code: stale ? error.message : "analysis_failed",
      });
    }
  };
  const navigate = (delta: number) => {
    const next = new Date(currentDate);
    if (viewMode === "week") next.setDate(next.getDate() + delta * 7);
    else next.setMonth(next.getMonth() + delta);
    setCurrentDate(next);
  };
  if (authLoading || !user || !org)
    return (
      <div className="flex h-screen items-center justify-center bg-background">
        <Loader2 className="h-5 w-5 animate-spin text-gold motion-reduce:animate-none" />
      </div>
    );
  return (
    <div className="flex h-screen w-full overflow-hidden bg-background">
      <Sidebar />
      <div className="flex min-w-0 flex-1 flex-col">
        <TopBar />
        <header className="shrink-0 border-b border-border bg-card px-4 py-3 lg:px-6">
          <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
            <div>
              <p className="font-mono text-[10px] uppercase tracking-[0.18em] text-gold">
                Meeting evidence
              </p>
              <h1 className="font-display text-[27px] leading-none text-foreground">日历证据</h1>
            </div>
            <CalendarFilterControls
              accounts={accounts}
              collections={collections}
              accountId={accountId}
              calendarId={calendarId}
              viewMode={viewMode}
              onAccountChange={setAccountId}
              onCalendarChange={setCalendarId}
              onViewModeChange={setViewMode}
              onNavigate={navigate}
              onToday={() => setCurrentDate(new Date())}
            />
          </div>
        </header>
        <div className="relative flex min-h-0 flex-1">
          <main className="min-w-0 flex-1 overflow-auto p-4 lg:p-6">
            {incomplete && (
              <div
                role="status"
                className="mb-3 rounded-lg border border-gold/25 bg-gold/5 px-3 py-2 text-[11px] text-muted-foreground"
              >
                当前范围事件数量超过安全分页上限，结果可能不完整。请缩小时间范围。
              </div>
            )}
            {events.some((event) => !event.start_time) && (
              <section
                aria-label="不可用日历证据"
                className="mb-3 rounded-xl border border-border bg-card p-3"
              >
                <p className="text-[11px] font-medium text-foreground">不可用日历证据</p>
                <div className="mt-2 flex flex-wrap gap-2">
                  {events
                    .filter((event) => !event.start_time)
                    .map((event) => (
                      <button
                        key={event.id}
                        type="button"
                        onClick={() => selectEvent(event.id)}
                        className="rounded-lg border border-border bg-surface-2 px-3 py-2 text-[10px] text-muted-foreground focus-visible:ring-focus"
                      >
                        {cancellationLabel(event.cancellation_state)} · 证据不可用
                      </button>
                    ))}
                </div>
              </section>
            )}
            {loading ? (
              <div className="flex h-full items-center justify-center gap-2 text-[12px] text-muted-foreground">
                <Loader2 className="h-4 w-4 animate-spin text-gold motion-reduce:animate-none" />{" "}
                正在读取当前时间范围
              </div>
            ) : (
              <CalendarCanvas
                days={days}
                events={events}
                viewMode={viewMode}
                onSelect={selectEvent}
              />
            )}
          </main>
          {loadingDetail && (
            <div className="absolute inset-y-0 right-0 z-20 flex w-full max-w-md items-center justify-center border-l border-border bg-card">
              <Loader2 className="h-5 w-5 animate-spin text-gold motion-reduce:animate-none" />
            </div>
          )}
          {detail && !loadingDetail && (
            <div className="absolute inset-y-0 right-0 z-20 w-full max-w-md xl:relative xl:z-auto">
              <CalendarEventDrawer
                detail={detail}
                analysis={analysis}
                onClose={() => {
                  detailRequests.current.invalidate();
                  analysisRequests.current.invalidate();
                  displayedDetailId.current = null;
                  setDetail(null);
                  setAnalysis(null);
                }}
                onAnalyze={analyzeDetail}
              />
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
