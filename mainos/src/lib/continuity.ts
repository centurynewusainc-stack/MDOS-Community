import type {
  ConnectorCapabilities,
  ContinuityAnalysisResult,
  ContinuitySyncJob,
  EvidenceStatus,
} from "./api/client";

export type PresentationTone = "neutral" | "gold" | "violet" | "green" | "red";

export interface JobPresentation {
  tone: PresentationTone;
  title: string;
  detail: string;
  action?: "reauthorize" | "retry";
}

export interface ContinuityOAuthCallbackNotice {
  kind: "success" | "error";
  message: string;
  cleanedSearch: string;
}

const CONTINUITY_CALLBACK_ERRORS: Record<string, string> = {
  authentication_required: "登录状态已失效。请重新登录后再连接 Microsoft。",
  consent_denied: "Microsoft 授权未完成。你可以返回设置后重新授权。",
  consent_scope_missing: "Microsoft 未授予所选读取范围。请返回设置后重新授权。",
  membership_required: "当前账号已不属于这个组织，无法完成连接。",
  oauth_state_invalid: "授权链接已失效。请返回设置后重新发起连接。",
  permission_denied: "当前账号没有完成此连接的权限。",
  provider_not_configured: "Microsoft 连接尚未配置，请联系管理员。",
  provider_request_failed: "Microsoft 连接未完成。请返回设置检查连接后重试。",
  provider_timeout: "Microsoft 响应超时。请返回设置后重试。",
  provider_unavailable: "Microsoft 暂时不可用。请稍后返回设置重试。",
  disconnect_cleanup_incomplete: "上一次断开清理尚未完成，请先在设置中处理。",
};

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

export function continuityOAuthCallbackNotice(
  search: string,
): ContinuityOAuthCallbackNotice | null {
  const parameters = new URLSearchParams(search);
  const errors = parameters.getAll("continuity_error");
  const connectedValues = parameters.getAll("continuity_connected");
  if (errors.length === 0 && connectedValues.length === 0) return null;

  parameters.delete("continuity_error");
  parameters.delete("continuity_connected");
  const remainder = parameters.toString();
  const cleanedSearch = remainder ? `?${remainder}` : "";
  const isSingleError = errors.length === 1 && connectedValues.length === 0;
  if (isSingleError && errors[0] && CONTINUITY_CALLBACK_ERRORS[errors[0]]) {
    return {
      kind: "error",
      message: CONTINUITY_CALLBACK_ERRORS[errors[0]],
      cleanedSearch,
    };
  }
  const isSingleValidConnection =
    errors.length === 0 && connectedValues.length === 1 && UUID_PATTERN.test(connectedValues[0]);
  if (isSingleValidConnection) {
    return {
      kind: "success",
      message: "Microsoft Outlook / Microsoft 365 已连接。请在设置中确认读取范围后再开始同步。",
      cleanedSearch,
    };
  }
  return {
    kind: "error",
    message: "Microsoft 连接未完成。请返回设置检查连接后重试。",
    cleanedSearch,
  };
}

export function applyContinuityOAuthCallbackFeedback({
  search,
  pathname,
  hash,
  historyState,
  replaceState,
  notify,
}: {
  search: string;
  pathname: string;
  hash: string;
  historyState: unknown;
  replaceState: (state: unknown, title: string, url: string) => void;
  notify: (kind: "success" | "error", message: string) => void;
}): boolean {
  const notice = continuityOAuthCallbackNotice(search);
  if (!notice) return false;
  notify(notice.kind, notice.message);
  replaceState(historyState, "", `${pathname}${notice.cleanedSearch}${hash}`);
  return true;
}

export function continuityJobPresentation(
  job: Pick<ContinuitySyncJob, "status" | "error_code">,
): JobPresentation {
  if (job.error_code === "reauthorization_required") {
    return {
      tone: "red",
      title: "需要重新授权",
      detail: "Microsoft 授权已失效。重新授权后才会继续读取。",
      action: "reauthorize",
    };
  }
  if (job.error_code === "rate_limited" || job.error_code === "provider_rate_limited") {
    return {
      tone: "neutral",
      title: "服务限流，稍后继续",
      detail: "任务和进度已保存，系统会按服务端要求恢复同步。",
    };
  }
  if (job.status === "queued") {
    return {
      tone: "neutral",
      title: "等待同步",
      detail: "任务已进入队列，可以离开此页面。",
    };
  }
  if (job.status === "running") {
    return { tone: "gold", title: "正在同步", detail: "正在读取授权范围内的新变化。" };
  }
  if (job.status === "succeeded") {
    return { tone: "green", title: "同步完成", detail: "当前范围的变化已成为可追溯证据。" };
  }
  if (job.status === "partial") {
    return { tone: "violet", title: "部分完成", detail: "可用内容已保存，失败项目会单独重试。" };
  }
  if (job.status === "cancelled") {
    return { tone: "neutral", title: "同步已停止", detail: "此任务不会继续读取来源。" };
  }
  return {
    tone: "red",
    title: "同步未完成",
    detail: "任务已安全停止，可以检查连接后重试。",
    action: "retry",
  };
}

const ACTIVE_CONTINUITY_JOB_STATUSES = new Set<ContinuitySyncJob["status"]>([
  "queued",
  "running",
  "partial",
]);

export interface ContinuityJobBatchPresentation extends JobPresentation {
  complete: boolean;
}

export function continuityJobBatchPresentation(
  jobs: Array<Pick<ContinuitySyncJob, "status" | "error_code">>,
): ContinuityJobBatchPresentation {
  if (jobs.length === 0) {
    return {
      tone: "neutral",
      title: "尚未同步",
      detail: "创建同步任务后会在这里显示每个渠道的进度。",
      complete: false,
    };
  }

  const succeeded = jobs.filter((job) => job.status === "succeeded").length;
  const active = jobs.filter((job) => ACTIVE_CONTINUITY_JOB_STATUSES.has(job.status)).length;
  const rateLimited = jobs.some(
    (job) => job.error_code === "rate_limited" || job.error_code === "provider_rate_limited",
  );
  if (succeeded === jobs.length) {
    return {
      tone: "green",
      title: "全部同步完成",
      detail: `${succeeded}/${jobs.length} 个渠道已经完成。`,
      complete: true,
    };
  }
  if (active > 0) {
    return {
      tone: rateLimited ? "violet" : "gold",
      title: "同步仍在进行",
      detail: `${succeeded}/${jobs.length} 个渠道已经完成${rateLimited ? "，部分渠道受到限流" : ""}。`,
      complete: false,
    };
  }

  const failed = jobs.length - succeeded;
  const reauthorizationRequired = jobs.some((job) => job.error_code === "reauthorization_required");
  return {
    tone: "red",
    title: "同步结束，部分渠道未完成",
    detail: `${succeeded} 个成功，${failed} 个失败或已停止。`,
    action: reauthorizationRequired ? "reauthorize" : "retry",
    complete: false,
  };
}

type ContinuityJobBatchPollOptions = {
  load: (jobId: string) => Promise<ContinuitySyncJob>;
  onUpdate?: (jobs: ContinuitySyncJob[]) => void;
  wait?: (milliseconds: number, signal?: AbortSignal) => Promise<void>;
  signal?: AbortSignal;
  initialDelayMs?: number;
  pollDelayMs?: number;
  maxRounds?: number;
};

function cancellableDelay(milliseconds: number, signal?: AbortSignal): Promise<void> {
  if (signal?.aborted || milliseconds <= 0) return Promise.resolve();
  return new Promise((resolve) => {
    const finish = () => {
      clearTimeout(timer);
      signal?.removeEventListener("abort", finish);
      resolve();
    };
    const timer = setTimeout(finish, milliseconds);
    signal?.addEventListener("abort", finish, { once: true });
    if (signal?.aborted) finish();
  });
}

export async function pollContinuityJobBatch(
  initialJobs: ContinuitySyncJob[],
  options: ContinuityJobBatchPollOptions,
): Promise<ContinuitySyncJob[]> {
  const wait = options.wait ?? cancellableDelay;
  const signal = options.signal;
  const maxRounds = Math.max(1, options.maxRounds ?? 300);
  const uniqueJobs = new Map<string, ContinuitySyncJob>();
  for (const job of initialJobs) uniqueJobs.set(job.id, { ...job });
  let jobs = [...uniqueJobs.values()];

  await wait(options.initialDelayMs ?? 250, signal);
  for (let round = 0; round < maxRounds; round += 1) {
    if (signal?.aborted) return jobs;
    const activeJobs = jobs.filter((job) => ACTIVE_CONTINUITY_JOB_STATUSES.has(job.status));
    if (activeJobs.length === 0) return jobs;

    const loadedJobs = await Promise.all(
      activeJobs.map(async (job) => {
        try {
          return await options.load(job.id);
        } catch {
          return { ...job, status: "failed", error_code: "job_status_unavailable" } as const;
        }
      }),
    );
    if (signal?.aborted) return jobs;

    const loadedById = new Map(loadedJobs.map((job) => [job.id, job]));
    jobs = jobs.map((job) => loadedById.get(job.id) ?? job);
    options.onUpdate?.(jobs.map((job) => ({ ...job })));
    if (!jobs.some((job) => ACTIVE_CONTINUITY_JOB_STATUSES.has(job.status))) return jobs;
    await wait(options.pollDelayMs ?? 1200, signal);
  }

  if (signal?.aborted) return jobs;
  jobs = jobs.map((job) =>
    ACTIVE_CONTINUITY_JOB_STATUSES.has(job.status)
      ? { ...job, status: "failed", error_code: "job_status_timeout" }
      : job,
  );
  options.onUpdate?.(jobs.map((job) => ({ ...job })));
  return jobs;
}

export function evidencePresentation(status: EvidenceStatus | "source_deleted") {
  if (status === "available") {
    return { available: true, label: "当前证据", detail: "已按当前访问权限核对。" };
  }
  return {
    available: false,
    label: "证据不可用",
    detail: "来源已删除、撤权或超出当前访问范围。历史正文不会显示。",
  };
}

export interface AnalysisPresentation {
  tone: PresentationTone;
  title: string;
  detail: string;
  candidateReady: boolean;
}

export function continuityAnalysisPresentation(
  result: ContinuityAnalysisResult,
): AnalysisPresentation {
  if (result.status === "completed" && result.continuity_thread_id) {
    return {
      tone: "green",
      title: "候选已生成",
      detail: `${result.memory_ids.length} 条记忆候选，并形成连续事项候选。`,
      candidateReady: true,
    };
  }
  if (result.status === "completed") {
    return {
      tone: "violet",
      title: "分析完成",
      detail: `${result.memory_ids.length} 条记忆候选，当前没有形成连续事项候选。`,
      candidateReady: false,
    };
  }
  if (result.status === "ai_disabled") {
    return {
      tone: "neutral",
      title: "AI 已关闭",
      detail: "当前账号保留只读索引，不会生成 AI 候选。",
      candidateReady: false,
    };
  }
  if (result.status === "content_policy_blocked") {
    return {
      tone: "gold",
      title: "内容策略阻止分析",
      detail: "当前证据不允许发送到所选 AI；来源内容仍保持只读。",
      candidateReady: false,
    };
  }
  if (result.status === "stale" || result.error_code === "analysis_source_changed") {
    return {
      tone: "gold",
      title: "来源已经变化",
      detail: "分析期间证据版本发生变化，请重新打开当前来源后再分析。",
      candidateReady: false,
    };
  }
  return {
    tone: "red",
    title: "分析未完成",
    detail:
      result.error_code === "analysis_provider_failed"
        ? "AI 服务暂时不可用，没有生成候选。"
        : "分析安全停止，没有生成候选。",
    candidateReady: false,
  };
}

export function createLatestRequestController() {
  let sequence = 0;
  return {
    begin() {
      sequence += 1;
      return sequence;
    },
    isCurrent(token: number) {
      return token === sequence;
    },
    invalidate() {
      sequence += 1;
    },
    async run<T>(load: () => Promise<T>, apply: (value: T) => void): Promise<boolean> {
      const token = ++sequence;
      try {
        const value = await load();
        if (token !== sequence) return false;
        apply(value);
        return true;
      } catch (error) {
        if (token !== sequence) return false;
        throw error;
      }
    },
  };
}

export async function collectCalendarRange<T extends { id: string }>(
  fetchPage: (cursor?: string) => Promise<{
    items: T[];
    next_cursor: string | null;
    page_size: number;
  }>,
  maxPages = 100,
): Promise<{ items: T[]; incomplete: boolean }> {
  const items = new Map<string, T>();
  const seenCursors = new Set<string>();
  let cursor: string | undefined;
  for (let pageNumber = 0; pageNumber < maxPages; pageNumber += 1) {
    const page = await fetchPage(cursor);
    for (const item of page.items) items.set(item.id, item);
    if (!page.next_cursor) return { items: [...items.values()], incomplete: false };
    if (seenCursors.has(page.next_cursor)) return { items: [...items.values()], incomplete: true };
    seenCursors.add(page.next_cursor);
    cursor = page.next_cursor;
  }
  return { items: [...items.values()], incomplete: true };
}

export function exclusiveEndDate(value: string): string | undefined {
  if (!value) return undefined;
  const result = new Date(`${value}T00:00:00.000Z`);
  if (Number.isNaN(result.getTime())) return undefined;
  result.setUTCDate(result.getUTCDate() + 1);
  return result.toISOString();
}

export function retentionPresentation(policy: "keep_imported" | "delete_imported") {
  if (policy === "keep_imported") {
    return {
      title: "保留已导入证据",
      detail: "停止同步并清除连接凭据；当前本地来源快照和证据继续保留。",
      destructive: false,
    };
  }
  return {
    title: "移除已导入来源",
    detail: "停止同步并清除凭据；来源文档会被软删除，仅保留标记为证据不可用的已确认记忆。",
    destructive: true,
  };
}

export type InitialSyncChoice = "30" | "90" | "365" | "custom";

function localCalendarDate(value: Date): string {
  const year = value.getFullYear();
  const month = String(value.getMonth() + 1).padStart(2, "0");
  const day = String(value.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

export function yesterdayCalendarDate(now = new Date()): string {
  const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
  return localCalendarDate(yesterday);
}

export function resolveInitialSyncSince(
  choice: InitialSyncChoice,
  customDate?: string,
  now = new Date(),
): string {
  if (choice === "custom") {
    if (!customDate) throw new Error("custom_date_required");
    if (!/^\d{4}-\d{2}-\d{2}$/.test(customDate)) throw new Error("valid_date_required");
    const result = new Date(`${customDate}T00:00:00.000Z`);
    if (Number.isNaN(result.getTime()) || result.toISOString().slice(0, 10) !== customDate)
      throw new Error("valid_date_required");
    if (customDate >= localCalendarDate(now)) throw new Error("past_date_required");
    return result.toISOString();
  }
  const result = new Date(now);
  result.setUTCDate(result.getUTCDate() - Number(choice));
  return result.toISOString();
}

export type ContinuityDeploymentProfile =
  "saas" | "desktop" | "private" | "development" | "local_legacy";

export function deploymentProfileFromCapabilities(
  capabilities: ConnectorCapabilities | null,
): ContinuityDeploymentProfile {
  const reason = capabilities?.local_directory?.reason;
  if (reason === "private_profile") return "private";
  if (reason === "development_profile") return "development";
  if (reason === "desktop_profile") return "desktop";
  return "saas";
}

export function legacyContinuityVisible(profile: ContinuityDeploymentProfile): boolean {
  return profile === "private" || profile === "development" || profile === "local_legacy";
}

export function awaitingLabel(awaiting: string | null | undefined): string {
  if (awaiting === "self") return "等待我回复";
  if (awaiting === "other") return "等待对方回复";
  if (awaiting === "none") return "无需回复";
  return "等待状态不确定";
}

export function formatEvidenceTime(value: string | null | undefined): string {
  if (!value) return "时间未知";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "时间未知";
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}
