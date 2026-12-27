import { createFileRoute } from "@tanstack/react-router";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { GitBranch, Loader2, Search, X } from "lucide-react";
import { toast } from "sonner";

import { ContinuityThreadPanel } from "@/components/continuity/ContinuityThreadPanel";
import { useManagedDialogFocus } from "@/components/continuity/useManagedDialogFocus";
import { Sidebar } from "@/components/os/Sidebar";
import { TopBar } from "@/components/os/TopBar";
import {
  continuityAPI,
  type ContinuityLinkCandidate,
  type ContinuityLinkCandidateKind,
  type ContinuityThreadDetail,
  type ContinuityThreadSummary,
} from "@/lib/api/client";
import { useAuth } from "@/lib/auth/AuthProvider";
import { createLatestRequestController, formatEvidenceTime } from "@/lib/continuity";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/continuity")({
  validateSearch: parseContinuitySearch,
  component: ContinuityPage,
  head: () => ({
    meta: [
      { title: "连续事项 · MDOS" },
      { name: "description", content: "跨文档、邮件、会议、记忆、行动与决策的人工确认事项。" },
    ],
  }),
});

type ThreadStatus = "candidate" | "confirmed" | "archived";

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

// Route parsing is intentionally colocated so TanStack can infer the search shape.
// eslint-disable-next-line react-refresh/only-export-components
export function parseContinuitySearch(search: Record<string, unknown>): { thread?: string } {
  const thread = typeof search.thread === "string" ? search.thread : "";
  return { thread: UUID_PATTERN.test(thread) ? thread : undefined };
}

type LinkableSourceKind = ContinuityLinkCandidateKind;

export type ContinuityLinkOption = ContinuityLinkCandidate;

function linkOptionKey(option: ContinuityLinkOption) {
  return `${option.source_kind}:${option.source_record_id}:${option.document_id}`;
}

// eslint-disable-next-line react-refresh/only-export-components
export function mergeContinuityThreadPage<T extends { id: string }>(current: T[], incoming: T[]) {
  const merged = new Map(current.map((item) => [item.id, item]));
  incoming.forEach((item) => merged.set(item.id, item));
  return [...merged.values()];
}

export function ContinuityLinkPicker({
  open,
  kind,
  options,
  selectedKey,
  query,
  loading,
  error,
  hasNextPage,
  onKindChange,
  onQueryChange,
  onSearch,
  onLoadMore,
  onSelect,
  onConfirm,
  onClose,
}: {
  open: boolean;
  kind: LinkableSourceKind;
  options: ContinuityLinkOption[];
  selectedKey: string;
  query: string;
  loading: boolean;
  error: string | null;
  hasNextPage: boolean;
  onKindChange: (kind: LinkableSourceKind) => void;
  onQueryChange: (query: string) => void;
  onSearch: () => void;
  onLoadMore: () => void;
  onSelect: (key: string) => void;
  onConfirm: () => void;
  onClose: () => void;
}) {
  const dialogRef = useManagedDialogFocus<HTMLDivElement>(open, onClose, true);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-foreground/20 p-4 backdrop-blur-sm">
      <div
        ref={dialogRef}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-labelledby="continuity-link-title"
        className="w-full max-w-lg rounded-2xl border border-border bg-card p-5 shadow-elevated"
      >
        <div className="flex items-start justify-between gap-3">
          <div>
            <p className="font-mono text-[10px] uppercase tracking-[0.16em] text-[#6657A6]">
              Visible evidence only
            </p>
            <h2
              id="continuity-link-title"
              className="mt-1 font-display text-[26px] text-foreground"
            >
              关联当前可见证据
            </h2>
          </div>
          <button
            type="button"
            aria-label="关闭证据选择器"
            onClick={onClose}
            className="rounded-lg border border-border p-1.5 text-muted-foreground focus-visible:ring-focus"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        <label className="mt-4 block text-[11px] font-medium text-foreground">
          来源类型
          <select
            aria-label="来源类型"
            value={kind}
            onChange={(event) => onKindChange(event.target.value as LinkableSourceKind)}
            className="mt-1 h-10 w-full rounded-lg border border-border bg-background px-3 text-[12px] focus-visible:ring-focus"
          >
            <option value="document">文档</option>
            <option value="email">邮件</option>
            <option value="calendar">日历</option>
            <option value="reminder">提醒事项</option>
          </select>
        </label>
        <form
          className="mt-3 flex gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            onSearch();
          }}
        >
          <label className="min-w-0 flex-1 text-[11px] font-medium text-foreground">
            搜索当前证据
            <input
              type="search"
              value={query}
              maxLength={100}
              onChange={(event) => onQueryChange(event.target.value)}
              placeholder="输入标题、主题或发件人"
              className="mt-1 h-10 w-full rounded-lg border border-border bg-background px-3 text-[12px] focus-visible:ring-focus"
            />
          </label>
          <button
            type="submit"
            disabled={loading}
            className="mt-5 h-10 rounded-lg border border-border px-3 text-[11px] text-foreground focus-visible:ring-focus disabled:opacity-50"
          >
            搜索
          </button>
        </form>
        <label className="mt-3 block text-[11px] font-medium text-foreground">
          当前可访问来源
          <select
            aria-label="当前可访问来源"
            value={selectedKey}
            disabled={loading}
            onChange={(event) => onSelect(event.target.value)}
            className="mt-1 h-10 w-full rounded-lg border border-border bg-background px-3 text-[12px] focus-visible:ring-focus disabled:opacity-50"
          >
            <option value="">{loading ? "正在读取可见来源" : "选择证据"}</option>
            {options.map((option) => (
              <option key={linkOptionKey(option)} value={linkOptionKey(option)}>
                {option.label} · {formatEvidenceTime(option.occurred_at)}
              </option>
            ))}
          </select>
        </label>
        {error && (
          <p
            role="alert"
            className="mt-3 rounded-lg border border-destructive/30 bg-destructive/5 px-3 py-2 text-[11px] text-destructive"
          >
            {error}
          </p>
        )}
        {!loading && options.length === 0 && (
          <p
            role="status"
            className="mt-3 rounded-lg border border-border bg-surface-2 px-3 py-2 text-[11px] text-muted-foreground"
          >
            没有匹配的当前可见证据。
          </p>
        )}
        {hasNextPage && (
          <button
            type="button"
            disabled={loading}
            onClick={onLoadMore}
            className="mt-3 w-full rounded-lg border border-border px-3 py-2 text-[11px] text-muted-foreground focus-visible:ring-focus disabled:opacity-50"
          >
            {loading ? "正在加载" : "加载更多"}
          </button>
        )}
        <div className="mt-5 flex justify-end gap-2">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-border px-3 py-2 text-[11px] text-muted-foreground focus-visible:ring-focus"
          >
            取消
          </button>
          <button
            type="button"
            disabled={!selectedKey || loading}
            onClick={onConfirm}
            className="rounded-lg bg-[#6657A6] px-3 py-2 text-[11px] font-medium text-white focus-visible:ring-focus disabled:opacity-40"
          >
            添加关联
          </button>
        </div>
      </div>
    </div>
  );
}

export function ContinuityWorkspace({
  threads,
  detail,
  selectedId,
  status,
  onStatusChange,
  onSelect,
  onConfirm,
  onReject,
  onLink,
  search,
  onSearchChange,
  onSearchSubmit,
  listHasNextPage,
  onLoadMoreThreads,
  timelineHasNextPage,
  onLoadMoreTimeline,
  busy = false,
}: {
  threads: ContinuityThreadSummary[];
  detail: ContinuityThreadDetail | null;
  selectedId: string | null;
  status: ThreadStatus;
  onStatusChange: (status: ThreadStatus) => void;
  onSelect: (id: string) => void;
  onConfirm: () => void;
  onReject: () => void;
  onLink: () => void;
  search: string;
  onSearchChange: (value: string) => void;
  onSearchSubmit: () => void;
  listHasNextPage: boolean;
  onLoadMoreThreads: () => void;
  timelineHasNextPage: boolean;
  onLoadMoreTimeline: () => void;
  busy?: boolean;
}) {
  return (
    <div className="grid min-h-0 flex-1 grid-cols-1 overflow-y-auto lg:grid-cols-[320px_minmax(0,1fr)] lg:overflow-hidden">
      <aside
        className="min-h-0 border-r border-border bg-card lg:overflow-y-auto"
        aria-label="连续事项列表"
      >
        <div className="sticky top-0 z-10 border-b border-border bg-card/95 p-3 backdrop-blur">
          <div className="grid grid-cols-3 gap-1 rounded-lg bg-surface-2 p-1">
            {(["candidate", "confirmed", "archived"] as ThreadStatus[]).map((value) => (
              <button
                key={value}
                type="button"
                onClick={() => onStatusChange(value)}
                className={cn(
                  "rounded-md px-2 py-1.5 text-[10px] focus-visible:ring-focus",
                  status === value ? "bg-card text-foreground shadow-sm" : "text-muted-foreground",
                )}
              >
                {value === "candidate" ? "待确认" : value === "confirmed" ? "已确认" : "已归档"}
              </button>
            ))}
          </div>
          <form
            className="relative mt-2"
            onSubmit={(event) => {
              event.preventDefault();
              onSearchSubmit();
            }}
          >
            <label className="sr-only" htmlFor="continuity-thread-search">
              搜索连续事项
            </label>
            <Search className="absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
            <input
              id="continuity-thread-search"
              type="search"
              value={search}
              maxLength={100}
              onChange={(event) => onSearchChange(event.target.value)}
              placeholder="搜索连续事项"
              className="h-9 w-full rounded-lg border border-border bg-background pl-8 pr-3 text-[11px] focus-visible:ring-focus"
            />
          </form>
        </div>
        {threads.length === 0 ? (
          <div className="px-6 py-16 text-center">
            <GitBranch className="mx-auto h-7 w-7 text-muted-foreground" />
            <p className="mt-3 text-[11px] leading-5 text-muted-foreground">
              这个状态下没有当前可见事项。
            </p>
          </div>
        ) : (
          <>
            {threads.map((thread) => (
              <button
                key={thread.id}
                type="button"
                onClick={() => onSelect(thread.id)}
                className={cn(
                  "w-full border-b border-border px-4 py-3 text-left focus-visible:ring-focus",
                  selectedId === thread.id
                    ? "border-l-2 border-l-[#6657A6] bg-[#6657A6]/5"
                    : "hover:bg-surface-2/50",
                )}
              >
                <p className="truncate text-[12px] font-medium text-foreground">{thread.title}</p>
                <p className="mt-1 font-mono text-[9px] text-muted-foreground">
                  {formatEvidenceTime(thread.updated_at)}
                </p>
              </button>
            ))}
            {listHasNextPage && (
              <button
                type="button"
                disabled={busy}
                onClick={onLoadMoreThreads}
                className="w-full border-b border-border px-4 py-3 text-[11px] text-muted-foreground focus-visible:ring-focus disabled:opacity-50"
              >
                加载更多事项
              </button>
            )}
          </>
        )}
      </aside>
      <main className="min-h-0 overflow-y-auto bg-background p-4 lg:p-7">
        {detail ? (
          <div className="mx-auto max-w-4xl">
            <ContinuityThreadPanel
              thread={detail}
              onConfirm={onConfirm}
              onReject={onReject}
              onLink={onLink}
              busy={busy}
            />
            {timelineHasNextPage && (
              <button
                type="button"
                disabled={busy}
                onClick={onLoadMoreTimeline}
                className="mt-3 w-full rounded-lg border border-border px-3 py-2 text-[11px] text-muted-foreground focus-visible:ring-focus disabled:opacity-50"
              >
                加载更多时间线
              </button>
            )}
          </div>
        ) : (
          <div className="flex h-full min-h-80 flex-col items-center justify-center text-center">
            <GitBranch className="h-8 w-8 text-muted-foreground" />
            <h2 className="mt-4 font-display text-[28px] text-foreground">选择一个连续事项</h2>
            <p className="mt-1 max-w-md text-[12px] leading-5 text-muted-foreground">
              沿着证据时间线检查来源，再确认、拒绝或手动补充关联。
            </p>
          </div>
        )}
      </main>
    </div>
  );
}

function ContinuityPage() {
  const { user, org, loading: authLoading } = useAuth();
  const search = Route.useSearch();
  const [status, setStatus] = useState<ThreadStatus>("candidate");
  const [threads, setThreads] = useState<ContinuityThreadSummary[]>([]);
  const [detail, setDetail] = useState<ContinuityThreadDetail | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [threadSearch, setThreadSearch] = useState("");
  const [appliedThreadSearch, setAppliedThreadSearch] = useState("");
  const [threadCursor, setThreadCursor] = useState<string | null>(null);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickerKind, setPickerKind] = useState<LinkableSourceKind>("document");
  const [pickerOptions, setPickerOptions] = useState<ContinuityLinkOption[]>([]);
  const [pickerSelection, setPickerSelection] = useState("");
  const [pickerQuery, setPickerQuery] = useState("");
  const [pickerAppliedQuery, setPickerAppliedQuery] = useState("");
  const [pickerCursor, setPickerCursor] = useState<string | null>(null);
  const [pickerError, setPickerError] = useState<string | null>(null);
  const [pickerLoading, setPickerLoading] = useState(false);
  const listRequests = useRef(createLatestRequestController());
  const detailRequests = useRef(createLatestRequestController());
  const mutationRequests = useRef(createLatestRequestController());
  const pickerRequests = useRef(createLatestRequestController());
  const displayedDetailId = useRef<string | null>(null);

  const loadThreads = useCallback(
    async ({
      nextStatus = status,
      query = appliedThreadSearch,
      cursor,
      append = false,
    }: {
      nextStatus?: ThreadStatus;
      query?: string;
      cursor?: string;
      append?: boolean;
    } = {}) => {
      if (!org) return;
      const token = listRequests.current.begin();
      if (!append) setLoading(true);
      try {
        const page = await continuityAPI.listThreads(org.id, nextStatus, {
          search: query.trim() || undefined,
          cursor,
          page_size: 25,
        });
        if (!listRequests.current.isCurrent(token)) return;
        setThreads((current) =>
          append ? mergeContinuityThreadPage(current, page.items) : page.items,
        );
        setThreadCursor(page.next_cursor);
      } catch {
        if (!listRequests.current.isCurrent(token)) return;
        if (!append) {
          setThreads([]);
          setThreadCursor(null);
        }
        toast.error("无法读取连续事项");
      } finally {
        if (listRequests.current.isCurrent(token)) setLoading(false);
      }
    },
    [appliedThreadSearch, org, status],
  );
  useEffect(() => {
    void loadThreads({ nextStatus: status });
  }, [loadThreads, status]);
  const select = useCallback(
    async (id: string, cursor?: string, append = false) => {
      if (!org) return;
      const token = detailRequests.current.begin();
      if (!append) {
        mutationRequests.current.invalidate();
        displayedDetailId.current = null;
        setBusy(false);
        setSelectedId(id);
      }
      try {
        const nextDetail = await continuityAPI.getThread(org.id, id, {
          cursor,
          page_size: 25,
        });
        if (!detailRequests.current.isCurrent(token)) return;
        displayedDetailId.current = nextDetail.id;
        setDetail((current) =>
          append && current?.id === nextDetail.id
            ? {
                ...nextDetail,
                items: mergeContinuityThreadPage(current.items, nextDetail.items),
              }
            : nextDetail,
        );
      } catch {
        if (!detailRequests.current.isCurrent(token)) return;
        if (!append) setDetail(null);
        toast.error("连续事项已不可访问");
      }
    },
    [org],
  );
  useEffect(() => {
    if (!org || !search.thread) return;
    void select(search.thread);
  }, [org, search.thread, select]);
  const review = async (decision: "confirm" | "reject") => {
    if (!org || !detail || displayedDetailId.current !== detail.id) return;
    const targetId = detail.id;
    const token = mutationRequests.current.begin();
    setBusy(true);
    try {
      if (decision === "confirm") await continuityAPI.confirmThread(org.id, targetId);
      else await continuityAPI.rejectThread(org.id, targetId);
      if (!mutationRequests.current.isCurrent(token) || displayedDetailId.current !== targetId)
        return;
      toast.success(decision === "confirm" ? "事项关联已确认" : "候选关联已拒绝");
      displayedDetailId.current = null;
      setDetail(null);
      setSelectedId(null);
      await loadThreads();
    } catch {
      if (!mutationRequests.current.isCurrent(token) || displayedDetailId.current !== targetId)
        return;
      toast.error("无法更新事项状态");
    } finally {
      if (mutationRequests.current.isCurrent(token)) setBusy(false);
    }
  };
  const loadPickerOptions = async ({
    kind,
    query,
    cursor,
    append,
  }: {
    kind: LinkableSourceKind;
    query: string;
    cursor?: string;
    append?: boolean;
  }) => {
    if (!org) return;
    const token = pickerRequests.current.begin();
    setPickerLoading(true);
    setPickerError(null);
    try {
      const page = await continuityAPI.listLinkCandidates(org.id, {
        source_kind: kind,
        search: query.trim() || undefined,
        cursor,
        page_size: 25,
      });
      if (!pickerRequests.current.isCurrent(token)) return;
      setPickerOptions((current) => {
        if (!append) return page.items;
        const merged = new Map(current.map((item) => [linkOptionKey(item), item]));
        page.items.forEach((item) => merged.set(linkOptionKey(item), item));
        return [...merged.values()];
      });
      setPickerCursor(page.next_cursor);
    } catch {
      if (!pickerRequests.current.isCurrent(token)) return;
      if (!append) setPickerOptions([]);
      setPickerError("无法读取候选证据，请重试。");
    } finally {
      if (pickerRequests.current.isCurrent(token)) setPickerLoading(false);
    }
  };
  const openPicker = () => {
    if (!detail || displayedDetailId.current !== detail.id) return;
    setPickerKind("document");
    setPickerSelection("");
    setPickerQuery("");
    setPickerAppliedQuery("");
    setPickerOptions([]);
    setPickerCursor(null);
    setPickerError(null);
    setPickerOpen(true);
    void loadPickerOptions({ kind: "document", query: "" });
  };
  const selectedPickerOption = useMemo(
    () => pickerOptions.find((option) => linkOptionKey(option) === pickerSelection) ?? null,
    [pickerOptions, pickerSelection],
  );
  const manualLink = async () => {
    if (!org || !detail || !selectedPickerOption || displayedDetailId.current !== detail.id) return;
    const targetId = detail.id;
    const token = mutationRequests.current.begin();
    setBusy(true);
    try {
      await continuityAPI.addThreadItem(org.id, targetId, {
        source_kind: selectedPickerOption.source_kind,
        source_record_id: selectedPickerOption.source_record_id,
        document_id: selectedPickerOption.document_id,
        occurred_at: selectedPickerOption.occurred_at,
      });
      if (!mutationRequests.current.isCurrent(token) || displayedDetailId.current !== targetId)
        return;
      toast.success("证据关联已添加");
      setPickerOpen(false);
      await select(targetId);
    } catch {
      if (!mutationRequests.current.isCurrent(token) || displayedDetailId.current !== targetId)
        return;
      toast.error("无法关联：请确认来源仍在当前访问范围内");
    } finally {
      if (mutationRequests.current.isCurrent(token)) setBusy(false);
    }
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
        <header className="shrink-0 border-b border-border bg-card px-4 py-4 lg:px-7">
          <div className="flex items-end justify-between gap-3">
            <div>
              <p className="font-mono text-[10px] uppercase tracking-[0.18em] text-[#6657A6]">
                Evidence continuity
              </p>
              <h1 className="font-display text-[30px] leading-none text-foreground">连续事项</h1>
              <p className="mt-1 text-[11px] text-muted-foreground">
                把跨来源事实连成可复核的判断过程。
              </p>
            </div>
          </div>
        </header>
        {loading ? (
          <div className="flex flex-1 items-center justify-center gap-2 text-[12px] text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin text-[#6657A6] motion-reduce:animate-none" />{" "}
            正在读取当前证据关系
          </div>
        ) : (
          <ContinuityWorkspace
            threads={threads}
            detail={detail}
            selectedId={selectedId}
            status={status}
            onStatusChange={setStatus}
            onSelect={select}
            onConfirm={() => review("confirm")}
            onReject={() => review("reject")}
            onLink={openPicker}
            search={threadSearch}
            onSearchChange={setThreadSearch}
            onSearchSubmit={() => {
              const nextQuery = threadSearch.trim();
              setAppliedThreadSearch(nextQuery);
              setThreadCursor(null);
              if (nextQuery === appliedThreadSearch) {
                void loadThreads({ nextStatus: status, query: nextQuery });
              }
            }}
            listHasNextPage={Boolean(threadCursor)}
            onLoadMoreThreads={() => {
              if (threadCursor)
                void loadThreads({
                  nextStatus: status,
                  query: appliedThreadSearch,
                  cursor: threadCursor,
                  append: true,
                });
            }}
            timelineHasNextPage={Boolean(detail?.next_cursor)}
            onLoadMoreTimeline={() => {
              if (detail?.next_cursor) void select(detail.id, detail.next_cursor, true);
            }}
            busy={busy}
          />
        )}
        <ContinuityLinkPicker
          open={pickerOpen}
          kind={pickerKind}
          options={pickerOptions}
          selectedKey={pickerSelection}
          query={pickerQuery}
          loading={pickerLoading}
          error={pickerError}
          hasNextPage={Boolean(pickerCursor)}
          onKindChange={(kind) => {
            setPickerKind(kind);
            setPickerSelection("");
            setPickerOptions([]);
            setPickerCursor(null);
            setPickerAppliedQuery(pickerQuery);
            void loadPickerOptions({ kind, query: pickerQuery });
          }}
          onQueryChange={setPickerQuery}
          onSearch={() => {
            setPickerSelection("");
            setPickerOptions([]);
            setPickerCursor(null);
            setPickerAppliedQuery(pickerQuery);
            void loadPickerOptions({ kind: pickerKind, query: pickerQuery });
          }}
          onLoadMore={() => {
            if (pickerCursor)
              void loadPickerOptions({
                kind: pickerKind,
                query: pickerAppliedQuery,
                cursor: pickerCursor,
                append: true,
              });
          }}
          onSelect={setPickerSelection}
          onConfirm={manualLink}
          onClose={() => {
            pickerRequests.current.invalidate();
            setPickerOpen(false);
          }}
        />
      </div>
    </div>
  );
}
