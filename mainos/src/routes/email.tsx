import { createFileRoute } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Brain,
  CalendarClock,
  CheckCircle2,
  ExternalLink,
  FileText,
  Inbox,
  Loader2,
  Mail,
  Paperclip,
  Search,
  ShieldAlert,
  Sparkles,
  XCircle,
} from "lucide-react";
import { toast } from "sonner";

import { Sidebar } from "@/components/os/Sidebar";
import { TopBar } from "@/components/os/TopBar";
import {
  APIError,
  continuityAPI,
  emailAPI,
  type AwaitingParty,
  type ContinuityAccount,
  type ContinuityAnalysisResult,
  type EmailMessageDetail,
  type EmailMessageSummary,
  type EmailThreadDetail,
} from "@/lib/api/client";
import { useAuth } from "@/lib/auth/AuthProvider";
import {
  awaitingLabel,
  continuityAnalysisPresentation,
  createLatestRequestController,
  evidencePresentation,
  exclusiveEndDate,
  formatEvidenceTime,
} from "@/lib/continuity";
import { cn } from "@/lib/utils";

export const Route = createFileRoute("/email")({
  component: EmailPage,
  head: () => ({
    meta: [
      { title: "邮件证据 · MDOS" },
      { name: "description", content: "只读邮件证据、完整会话与连续事项候选。" },
    ],
  }),
});

function SafeEmailMarkdown({ content }: { content: string }) {
  return (
    <div className="prose-doc text-[13px] leading-7">
      <ReactMarkdown remarkPlugins={[remarkGfm]} skipHtml>
        {content}
      </ReactMarkdown>
    </div>
  );
}

function EvidenceUnavailableCard() {
  const state = evidencePresentation("evidence_unavailable");
  return (
    <div className="rounded-xl border border-border bg-surface-2/45 p-5 text-center">
      <ShieldAlert className="mx-auto h-5 w-5 text-muted-foreground" />
      <p className="mt-2 text-[13px] font-medium text-foreground">{state.label}</p>
      <p className="mx-auto mt-1 max-w-sm text-[11px] leading-5 text-muted-foreground">
        {state.detail}
      </p>
    </div>
  );
}

export function EmailFilterControls({
  accounts,
  query,
  accountId,
  folder,
  category,
  dateFrom,
  dateTo,
  awaiting,
  onQueryChange,
  onAccountChange,
  onFolderChange,
  onCategoryChange,
  onDateFromChange,
  onDateToChange,
  onAwaitingChange,
  onSubmit,
}: {
  accounts: ContinuityAccount[];
  query: string;
  accountId: string;
  folder: string;
  category: string;
  dateFrom: string;
  dateTo: string;
  awaiting: AwaitingParty | "";
  onQueryChange: (value: string) => void;
  onAccountChange: (value: string) => void;
  onFolderChange: (value: string) => void;
  onCategoryChange: (value: string) => void;
  onDateFromChange: (value: string) => void;
  onDateToChange: (value: string) => void;
  onAwaitingChange: (value: AwaitingParty | "") => void;
  onSubmit: () => void;
}) {
  const controlClass =
    "h-9 min-w-0 rounded-lg border border-border bg-background px-2 text-[11px] focus-visible:ring-focus";
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit();
      }}
      className="grid flex-1 gap-2 sm:grid-cols-2 lg:max-w-5xl lg:grid-cols-4 xl:grid-cols-8"
    >
      <label className="relative sm:col-span-2" aria-label="搜索邮件">
        <span className="sr-only">搜索邮件</span>
        <Search className="absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
        <input
          aria-label="搜索邮件"
          value={query}
          onChange={(event) => onQueryChange(event.target.value)}
          placeholder="主题、发件人、正文"
          className={`${controlClass} w-full pl-8 pr-3`}
        />
      </label>
      <select
        aria-label="账号"
        value={accountId}
        onChange={(event) => onAccountChange(event.target.value)}
        className={controlClass}
      >
        <option value="">全部账号</option>
        {accounts
          .filter((account) => account.channels.includes("email"))
          .map((account) => (
            <option key={account.id} value={account.id}>
              {account.primary_email || account.display_name}
            </option>
          ))}
      </select>
      <input
        aria-label="文件夹"
        value={folder}
        onChange={(event) => onFolderChange(event.target.value)}
        placeholder="文件夹"
        className={controlClass}
      />
      <input
        aria-label="分类"
        value={category}
        onChange={(event) => onCategoryChange(event.target.value)}
        placeholder="分类"
        className={controlClass}
      />
      <input
        aria-label="开始日期"
        type="date"
        value={dateFrom}
        onChange={(event) => onDateFromChange(event.target.value)}
        className={controlClass}
      />
      <input
        aria-label="结束日期"
        type="date"
        value={dateTo}
        onChange={(event) => onDateToChange(event.target.value)}
        className={controlClass}
      />
      <select
        aria-label="等待状态"
        value={awaiting}
        onChange={(event) => onAwaitingChange(event.target.value as AwaitingParty | "")}
        className={controlClass}
      >
        <option value="">全部等待状态</option>
        <option value="self">等待我回复</option>
        <option value="other">等待对方回复</option>
        <option value="none">无需回复</option>
        <option value="uncertain">待判断</option>
      </select>
      <button
        type="submit"
        className="h-9 rounded-lg bg-primary px-3 text-[11px] font-medium text-primary-foreground focus-visible:ring-focus"
      >
        应用筛选
      </button>
    </form>
  );
}

export function EmailEvidenceWorkbench({
  messages,
  detail,
  thread,
  selectedId,
  loadingDetail = false,
  hasNextPage,
  analysis = null,
  onSelect,
  onNextPage,
  onPreviousPage,
  onAnalyze,
  onConfirmCandidate,
  onRejectCandidate,
}: {
  messages: EmailMessageSummary[];
  detail: EmailMessageDetail | null;
  thread: EmailThreadDetail | null;
  selectedId: string | null;
  loadingDetail?: boolean;
  hasNextPage: boolean;
  analysis?: ContinuityAnalysisResult | null;
  onSelect: (id: string) => void;
  onNextPage: () => void;
  onPreviousPage?: () => void;
  onAnalyze: () => void;
  onConfirmCandidate?: () => void;
  onRejectCandidate?: () => void;
}) {
  const unavailable = detail?.evidence_status === "evidence_unavailable";
  const analysisState = analysis ? continuityAnalysisPresentation(analysis) : null;
  return (
    <div className="grid min-h-0 flex-1 grid-cols-1 overflow-y-auto xl:grid-cols-[340px_minmax(420px,1fr)_300px] xl:overflow-hidden">
      <section
        aria-label="邮件结果"
        className="min-h-0 border-r border-border bg-card xl:overflow-y-auto"
      >
        <div className="sticky top-0 z-10 flex items-center justify-between border-b border-border bg-card/95 px-4 py-3 backdrop-blur">
          <div className="flex items-center gap-2">
            <Inbox className="h-4 w-4 text-gold" />
            <span className="text-[12px] font-semibold text-foreground">服务端结果</span>
            <span className="font-mono text-[10px] text-muted-foreground">{messages.length}</span>
          </div>
          <div className="flex gap-1">
            {onPreviousPage && (
              <button
                type="button"
                aria-label="上一页邮件"
                onClick={onPreviousPage}
                className="rounded-md border border-border p-1.5 text-muted-foreground focus-visible:ring-focus"
              >
                <ArrowLeft className="h-3.5 w-3.5" />
              </button>
            )}
            <button
              type="button"
              aria-label="下一页邮件"
              disabled={!hasNextPage}
              onClick={onNextPage}
              className="rounded-md border border-border p-1.5 text-muted-foreground focus-visible:ring-focus disabled:opacity-35"
            >
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
        {messages.length === 0 ? (
          <div className="px-6 py-16 text-center">
            <Mail className="mx-auto h-7 w-7 text-muted-foreground" />
            <p className="mt-3 text-[12px] text-muted-foreground">当前筛选范围内没有邮件。</p>
          </div>
        ) : (
          messages.map((message) => (
            <button
              key={message.id}
              type="button"
              onClick={() => onSelect(message.id)}
              className={cn(
                "w-full border-b border-border px-4 py-3 text-left transition focus-visible:ring-focus",
                selectedId === message.id
                  ? "border-l-2 border-l-gold bg-gold/5"
                  : "hover:bg-surface-2/60",
              )}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="truncate text-[11px] font-medium text-foreground">
                  {message.from_address || "未知发件人"}
                </span>
                <time className="shrink-0 font-mono text-[9px] text-muted-foreground">
                  {formatEvidenceTime(message.received_at || message.sent_at)}
                </time>
              </div>
              <p className="mt-1 truncate text-[13px] font-medium text-foreground">
                {message.subject || "无主题"}
              </p>
              <div className="mt-2 flex flex-wrap items-center gap-1.5">
                <span className="rounded-full bg-[#6657A6]/10 px-2 py-0.5 text-[9px] text-[#6657A6]">
                  {awaitingLabel(message.awaiting_party)}
                </span>
                {message.category && (
                  <span className="rounded-full bg-muted px-2 py-0.5 text-[9px] text-muted-foreground">
                    {message.category}
                  </span>
                )}
                {message.evidence_status === "evidence_unavailable" && (
                  <span className="text-[9px] text-danger">证据不可用</span>
                )}
              </div>
            </button>
          ))
        )}
      </section>

      <article
        aria-label="邮件来源详情"
        className="min-h-0 border-r border-border bg-background p-5 xl:overflow-y-auto lg:p-7"
      >
        {loadingDetail ? (
          <div className="flex h-full items-center justify-center gap-2 text-[12px] text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin text-gold motion-reduce:animate-none" />{" "}
            正在读取完整证据
          </div>
        ) : !detail ? (
          <div className="flex h-full min-h-72 flex-col items-center justify-center text-center">
            <FileText className="h-8 w-8 text-muted-foreground" />
            <h2 className="mt-4 font-display text-[26px] text-foreground">选择一封邮件</h2>
            <p className="mt-1 max-w-sm text-[12px] leading-5 text-muted-foreground">
              列表只用于定位；选择后才会按当前权限读取完整正文。
            </p>
          </div>
        ) : unavailable ? (
          <EvidenceUnavailableCard />
        ) : (
          <div className="mx-auto max-w-3xl">
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded-full bg-gold/10 px-2 py-0.5 text-[10px] font-medium text-gold">
                当前来源证据
              </span>
              <span className="font-mono text-[10px] text-muted-foreground">
                {formatEvidenceTime(detail.received_at || detail.sent_at)}
              </span>
            </div>
            <h1 className="mt-3 font-display text-[34px] leading-[1.08] text-foreground">
              {detail.subject || "无主题"}
            </h1>
            <dl className="mt-5 grid gap-2 rounded-xl border border-border bg-card p-4 text-[11px] sm:grid-cols-2">
              <div>
                <dt className="text-muted-foreground">发件人</dt>
                <dd className="mt-0.5 font-medium text-foreground">
                  {detail.from_address || "未知"}
                </dd>
              </div>
              <div>
                <dt className="text-muted-foreground">等待状态</dt>
                <dd className="mt-0.5 font-medium text-[#6657A6]">
                  {awaitingLabel(detail.awaiting_party)}
                </dd>
              </div>
              <div>
                <dt className="text-muted-foreground">收件人</dt>
                <dd className="mt-0.5 break-all text-foreground">
                  {detail.to_addresses.join(", ") || "无"}
                </dd>
              </div>
              <div>
                <dt className="text-muted-foreground">抄送</dt>
                <dd className="mt-0.5 break-all text-foreground">
                  {detail.cc_addresses.join(", ") || "无"}
                </dd>
              </div>
            </dl>
            {detail.web_url && (
              <a
                href={detail.web_url}
                target="_blank"
                rel="noreferrer"
                className="mt-3 inline-flex items-center gap-1 text-[11px] text-gold underline underline-offset-4 focus-visible:ring-focus"
              >
                <ExternalLink className="h-3 w-3" /> 在 Outlook 中查看来源
              </a>
            )}
            <div className="mt-6 rounded-xl border border-border bg-card p-5">
              <SafeEmailMarkdown content={detail.markdown} />
            </div>
            <section className="mt-6" aria-labelledby="attachments-heading">
              <div className="flex items-center gap-2">
                <Paperclip className="h-4 w-4 text-gold" />
                <h2 id="attachments-heading" className="text-[13px] font-semibold text-foreground">
                  附件证据
                </h2>
              </div>
              {detail.attachments.length === 0 ? (
                <p className="mt-2 text-[11px] text-muted-foreground">无附件</p>
              ) : (
                <div className="mt-2 grid gap-2 sm:grid-cols-2">
                  {detail.attachments.map((attachment) => (
                    <div
                      key={attachment.id}
                      className="rounded-lg border border-border bg-card px-3 py-2"
                    >
                      <p className="truncate text-[11px] font-medium text-foreground">
                        {attachment.evidence_status === "available"
                          ? attachment.name || "未命名附件"
                          : "证据不可用"}
                      </p>
                      <p className="mt-1 font-mono text-[9px] text-muted-foreground">
                        {attachment.status} ·{" "}
                        {attachment.size_bytes
                          ? `${Math.ceil(attachment.size_bytes / 1024)} KB`
                          : "大小未知"}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </section>
            {thread && (
              <section className="mt-6" aria-labelledby="email-thread-heading">
                <div className="flex items-center gap-2">
                  <CalendarClock className="h-4 w-4 text-[#6657A6]" />
                  <h2
                    id="email-thread-heading"
                    className="text-[13px] font-semibold text-foreground"
                  >
                    完整会话
                  </h2>
                  <span className="rounded-full bg-[#6657A6]/10 px-2 py-0.5 text-[9px] text-[#6657A6]">
                    {awaitingLabel(thread.awaiting_party)}
                  </span>
                </div>
                <ol className="mt-3 space-y-2">
                  {thread.messages.map((message) =>
                    message.evidence_status === "available" ? (
                      <li key={message.id} className="rounded-lg border border-border bg-card p-3">
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-[11px] font-medium text-foreground">
                            {message.from_address || "未知发件人"}
                          </span>
                          <time className="font-mono text-[9px] text-muted-foreground">
                            {formatEvidenceTime(message.sent_at)}
                          </time>
                        </div>
                        {message.markdown && (
                          <div className="mt-2 border-l-2 border-[#6657A6]/25 pl-3">
                            <SafeEmailMarkdown content={message.markdown} />
                          </div>
                        )}
                      </li>
                    ) : (
                      <li key={message.id}>
                        <EvidenceUnavailableCard />
                      </li>
                    ),
                  )}
                </ol>
              </section>
            )}
          </div>
        )}
      </article>

      <aside aria-label="候选分析与连续事项" className="min-h-0 bg-card p-4 xl:overflow-y-auto">
        <p className="font-mono text-[10px] uppercase tracking-[0.16em] text-[#6657A6]">
          Candidate only
        </p>
        <h2 className="mt-1 text-[14px] font-semibold text-foreground">证据到判断</h2>
        <p className="mt-1 text-[11px] leading-5 text-muted-foreground">
          AI 只生成带来源的候选，你保留确认权。
        </p>
        <button
          type="button"
          disabled={!detail || unavailable}
          onClick={onAnalyze}
          className="mt-4 inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-[#6657A6] px-3 py-2 text-[12px] font-medium text-white focus-visible:ring-focus disabled:opacity-40"
        >
          <Sparkles className="h-3.5 w-3.5" /> 生成候选分析
        </button>
        {analysisState ? (
          <div
            role="status"
            className={cn(
              "mt-4 rounded-xl border p-3",
              analysisState.candidateReady
                ? "border-success/25 bg-success/5"
                : "border-border bg-surface-2/45",
            )}
          >
            <div className="flex items-center gap-2">
              <Brain className="h-4 w-4 text-[#6657A6]" aria-hidden="true" />
              <p className="text-[12px] font-medium text-foreground">{analysisState.title}</p>
            </div>
            <p className="mt-2 text-[11px] text-muted-foreground">{analysisState.detail}</p>
            {analysisState.candidateReady && analysis?.continuity_thread_id && (
              <a
                href={`/continuity?thread=${analysis.continuity_thread_id}`}
                className="mt-2 inline-flex text-[11px] text-[#6657A6] underline underline-offset-4"
              >
                查看连续事项
              </a>
            )}
            {analysisState.candidateReady &&
              analysis?.continuity_thread_id &&
              onConfirmCandidate &&
              onRejectCandidate && (
                <div className="mt-3 grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={onRejectCandidate}
                    className="inline-flex items-center justify-center gap-1 rounded-lg border border-border px-2 py-1.5 text-[10px] text-muted-foreground"
                  >
                    <XCircle className="h-3 w-3" /> 拒绝
                  </button>
                  <button
                    type="button"
                    onClick={onConfirmCandidate}
                    className="inline-flex items-center justify-center gap-1 rounded-lg bg-success px-2 py-1.5 text-[10px] font-medium text-white"
                  >
                    <CheckCircle2 className="h-3 w-3" /> 确认
                  </button>
                </div>
              )}
          </div>
        ) : (
          <div className="mt-4 rounded-xl border border-dashed border-border p-3 text-[11px] leading-5 text-muted-foreground">
            没有自动结论。需要分析时由你明确触发。
          </div>
        )}
        <div className="mt-4 rounded-lg border border-gold/20 bg-gold/5 p-3">
          <div className="flex gap-2">
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 text-gold" />
            <p className="text-[10px] leading-5 text-muted-foreground">
              页面没有外部写入能力；候选确认只修改 MDOS 内的证据关系。
            </p>
          </div>
        </div>
      </aside>
    </div>
  );
}

function EmailPage() {
  const { user, org, loading: authLoading } = useAuth();
  const [accounts, setAccounts] = useState<ContinuityAccount[]>([]);
  const [messages, setMessages] = useState<EmailMessageSummary[]>([]);
  const [detail, setDetail] = useState<EmailMessageDetail | null>(null);
  const [thread, setThread] = useState<EmailThreadDetail | null>(null);
  const [analysis, setAnalysis] = useState<ContinuityAnalysisResult | null>(null);
  const [analysisSourceId, setAnalysisSourceId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [query, setQuery] = useState("");
  const [accountId, setAccountId] = useState("");
  const [folder, setFolder] = useState("");
  const [category, setCategory] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [awaiting, setAwaiting] = useState<AwaitingParty | "">("");
  const [cursor, setCursor] = useState<string | undefined>();
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [cursorHistory, setCursorHistory] = useState<(string | undefined)[]>([]);
  const listRequests = useRef(createLatestRequestController());
  const detailRequests = useRef(createLatestRequestController());
  const analysisRequests = useRef(createLatestRequestController());
  const mutationRequests = useRef(createLatestRequestController());
  const displayedDetailId = useRef<string | null>(null);

  const loadMessages = async (targetCursor = cursor) => {
    if (!org) return;
    const token = listRequests.current.begin();
    setLoading(true);
    try {
      const page = await emailAPI.listMessages(org.id, {
        search: query.trim() || undefined,
        account_id: accountId || undefined,
        folder: folder.trim() || undefined,
        category: category.trim() || undefined,
        date_from: dateFrom || undefined,
        date_to: exclusiveEndDate(dateTo),
        awaiting: awaiting || undefined,
        cursor: targetCursor,
        page_size: 50,
      });
      if (!listRequests.current.isCurrent(token)) return;
      setMessages(page.items);
      setNextCursor(page.next_cursor);
    } catch {
      if (!listRequests.current.isCurrent(token)) return;
      setMessages([]);
      toast.error("无法读取邮件证据");
    } finally {
      if (listRequests.current.isCurrent(token)) setLoading(false);
    }
  };
  useEffect(() => {
    if (!org) return;
    const token = listRequests.current.begin();
    void continuityAPI
      .listAccounts(org.id)
      .then(setAccounts)
      .catch(() => setAccounts([]));
    setLoading(true);
    void emailAPI
      .listMessages(org.id, { page_size: 50 })
      .then((page) => {
        if (!listRequests.current.isCurrent(token)) return;
        setMessages(page.items);
        setNextCursor(page.next_cursor);
      })
      .catch(() => {
        if (!listRequests.current.isCurrent(token)) return;
        setMessages([]);
        toast.error("无法读取邮件证据");
      })
      .finally(() => {
        if (listRequests.current.isCurrent(token)) setLoading(false);
      });
  }, [org]);

  const selectMessage = async (id: string) => {
    if (!org) return;
    const token = detailRequests.current.begin();
    analysisRequests.current.invalidate();
    mutationRequests.current.invalidate();
    displayedDetailId.current = null;
    setSelectedId(id);
    setDetail(null);
    setThread(null);
    setAnalysis(null);
    setAnalysisSourceId(null);
    setLoadingDetail(true);
    try {
      const message = await emailAPI.getMessage(org.id, id);
      if (!detailRequests.current.isCurrent(token)) return;
      displayedDetailId.current = message.id;
      setDetail(message);
      if (message.conversation_id) {
        const nextThread = await emailAPI.getThread(
          org.id,
          message.email_source_id,
          message.conversation_id,
        );
        if (!detailRequests.current.isCurrent(token) || displayedDetailId.current !== id) return;
        setThread(nextThread);
      }
    } catch {
      if (!detailRequests.current.isCurrent(token)) return;
      toast.error("无法读取这封邮件的当前证据");
    } finally {
      if (detailRequests.current.isCurrent(token)) setLoadingDetail(false);
    }
  };
  const analyze = async () => {
    if (!org || !detail || displayedDetailId.current !== detail.id) return;
    const targetId = detail.id;
    const token = analysisRequests.current.begin();
    try {
      const result = await emailAPI.analyzeMessage(org.id, targetId);
      if (!analysisRequests.current.isCurrent(token) || displayedDetailId.current !== targetId)
        return;
      setAnalysis(result);
      setAnalysisSourceId(targetId);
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
      setAnalysisSourceId(targetId);
    }
  };
  const reviewCandidate = async (decision: "confirm" | "reject") => {
    if (
      !org ||
      !detail ||
      !analysis?.continuity_thread_id ||
      analysisSourceId !== detail.id ||
      displayedDetailId.current !== detail.id
    )
      return;
    const targetDetailId = detail.id;
    const targetThreadId = analysis.continuity_thread_id;
    const token = mutationRequests.current.begin();
    try {
      if (decision === "confirm") await continuityAPI.confirmThread(org.id, targetThreadId);
      else await continuityAPI.rejectThread(org.id, targetThreadId);
      if (
        !mutationRequests.current.isCurrent(token) ||
        displayedDetailId.current !== targetDetailId
      )
        return;
      toast.success(decision === "confirm" ? "候选关联已确认" : "候选关联已拒绝");
    } catch {
      if (
        !mutationRequests.current.isCurrent(token) ||
        displayedDetailId.current !== targetDetailId
      )
        return;
      toast.error("无法更新候选关联");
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
        <header className="shrink-0 border-b border-border bg-card px-4 py-3 lg:px-6">
          <div className="flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
            <div>
              <p className="font-mono text-[10px] uppercase tracking-[0.18em] text-gold">
                Continuity evidence
              </p>
              <h1 className="font-display text-[27px] leading-none text-foreground">
                邮件证据工作台
              </h1>
            </div>
            <EmailFilterControls
              accounts={accounts}
              query={query}
              accountId={accountId}
              folder={folder}
              category={category}
              dateFrom={dateFrom}
              dateTo={dateTo}
              awaiting={awaiting}
              onQueryChange={setQuery}
              onAccountChange={setAccountId}
              onFolderChange={setFolder}
              onCategoryChange={setCategory}
              onDateFromChange={setDateFrom}
              onDateToChange={setDateTo}
              onAwaitingChange={setAwaiting}
              onSubmit={() => {
                setCursor(undefined);
                setCursorHistory([]);
                void loadMessages(undefined);
              }}
            />
          </div>
        </header>
        {loading ? (
          <div className="flex flex-1 items-center justify-center gap-2 text-[12px] text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin text-gold motion-reduce:animate-none" />{" "}
            正在读取服务端结果
          </div>
        ) : (
          <EmailEvidenceWorkbench
            messages={messages}
            detail={detail}
            thread={thread}
            selectedId={selectedId}
            loadingDetail={loadingDetail}
            hasNextPage={Boolean(nextCursor)}
            analysis={analysis}
            onSelect={selectMessage}
            onNextPage={() => {
              if (!nextCursor) return;
              setCursorHistory((history) => [...history, cursor]);
              setCursor(nextCursor);
              void loadMessages(nextCursor);
            }}
            onPreviousPage={
              cursorHistory.length
                ? () => {
                    const previous = cursorHistory.at(-1);
                    setCursorHistory((history) => history.slice(0, -1));
                    setCursor(previous);
                    void loadMessages(previous);
                  }
                : undefined
            }
            onAnalyze={analyze}
            onConfirmCandidate={() => reviewCandidate("confirm")}
            onRejectCandidate={() => reviewCandidate("reject")}
          />
        )}
      </div>
    </div>
  );
}
