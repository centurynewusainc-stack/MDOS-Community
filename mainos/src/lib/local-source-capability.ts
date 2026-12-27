export type LocalSourceCapability = {
  available: boolean;
  reason: "desktop_profile" | "private_profile" | "development_profile" | "saas_forbidden";
  status:
    | "available"
    | "unavailable_in_saas"
    | "disabled"
    | "safe_traversal_unavailable"
    | "needs_authorized_root"
    | "authorized_root_registry_unavailable"
    | "unknown_deployment_profile";
  agentOnline: boolean;
};

export type CapabilityTone = "neutral" | "success" | "warning" | "danger";

export type AIExecutionMode = "mdos_cloud" | "local" | "disabled";

export type AIExecutionFormDraft = {
  mode: AIExecutionMode;
  localBaseUrl: string;
  localModel: string;
  localKey: string;
  localKeyConfigured: boolean;
};

export type AIExecutionFormState = {
  saved: AIExecutionFormDraft;
  draft: AIExecutionFormDraft;
};

export type AIExecutionFormEvent =
  | { type: "confirm_mode"; nextMode: AIExecutionMode; confirmed: boolean }
  | { type: "save_rejected" }
  | { type: "replace"; value: AIExecutionFormState };

export function aiExecutionFormReducer(
  state: AIExecutionFormState,
  event: AIExecutionFormEvent,
): AIExecutionFormState {
  if (event.type === "replace") return event.value;
  if (event.type === "save_rejected") {
    return { ...state, draft: { ...state.saved } };
  }
  return {
    ...state,
    draft: {
      ...state.draft,
      mode: confirmedAIExecutionMode(state.draft.mode, event.nextMode, event.confirmed),
    },
  };
}

export const AI_EXECUTION_MODES: readonly {
  value: AIExecutionMode;
  label: string;
  detail: string;
}[] = [
  {
    value: "mdos_cloud",
    label: "MDOS 云端 AI",
    detail: "由 MDOS 网关执行；标记为“永不外发”的内容不会发送到云端。",
  },
  {
    value: "local",
    label: "本地模型",
    detail: "通过本机 OpenAI 兼容地址执行，内容不发送到 MDOS 云端。",
  },
  {
    value: "disabled",
    label: "关闭 AI",
    detail: "不执行分类、摘要、问答或其他 AI 请求。",
  },
];

export function confirmedAIExecutionMode(
  currentMode: AIExecutionMode,
  nextMode: AIExecutionMode,
  confirmed: boolean,
): AIExecutionMode {
  return confirmed ? nextMode : currentMode;
}

export function localSourceControls(capability: LocalSourceCapability): {
  showPathInput: false;
  showNativeFolderPicker: boolean;
  showManualSync: boolean;
} {
  return {
    showPathInput: false,
    showNativeFolderPicker:
      capability.reason === "desktop_profile" &&
      (capability.status === "available" || capability.status === "needs_authorized_root"),
    showManualSync: capability.reason !== "saas_forbidden",
  };
}

export function localSourcePresentation(capability: LocalSourceCapability): {
  title: string;
  actionEnabled: boolean;
  detail: string;
} {
  if (capability.status === "unavailable_in_saas") {
    return {
      title: "本地下载版支持电脑文档索引",
      actionEnabled: false,
      detail: "当前 SaaS 不读取电脑路径；请在本地下载版通过 Agent 或 CLI 配置授权目录。",
    };
  }

  if (capability.status === "disabled") {
    return {
      title: "电脑文档索引已关闭",
      actionEnabled: false,
      detail: "当前部署已关闭本地目录连接器；请联系管理员启用。",
    };
  }

  if (capability.status === "safe_traversal_unavailable") {
    return {
      title: "当前系统不支持安全目录扫描",
      actionEnabled: false,
      detail: "运行环境缺少安全遍历能力，MDOS 不会降级读取电脑目录。",
    };
  }

  if (capability.status === "needs_authorized_root") {
    return {
      title: "尚未授权电脑目录",
      actionEnabled: false,
      detail:
        capability.reason === "desktop_profile"
          ? "点击“添加文件夹”，预览内容并确认后才会开始建立索引。"
          : "请在本地 Agent 或 CLI 配置授权目录；网页不提供文件夹选择器。",
    };
  }

  if (capability.status === "authorized_root_registry_unavailable") {
    return {
      title: "文档目录授权记录不可用",
      actionEnabled: false,
      detail: "MDOS 已停止目录访问。请先修复本地状态目录权限，再重新打开文档源。",
    };
  }

  if (capability.status === "unknown_deployment_profile") {
    return {
      title: "无法确认电脑文档索引能力",
      actionEnabled: false,
      detail: "部署类型未知，MDOS 已停止本地目录访问并保持关闭状态。",
    };
  }

  if (!capability.available) {
    return {
      title: "电脑文档索引尚未配置",
      actionEnabled: false,
      detail: "授权目录由本地 Agent 或 CLI 配置，网页不提供文件夹选择器。",
    };
  }

  if (!capability.agentOnline) {
    return {
      title: "本地 Agent 离线",
      actionEnabled: false,
      detail: "目录已授权；启动本地 Agent 后才能扫描或手动同步。",
    };
  }

  return {
    title: "电脑文档索引可用",
    actionEnabled: true,
    detail:
      capability.reason === "desktop_profile"
        ? "选择文件夹后先预览，再由你确认是否建立只读索引。"
        : "授权目录由本地 Agent 或 CLI 配置；网页只显示状态并触发同步。",
  };
}

export function contentPolicyBadge(
  explicitPolicy: "inherit" | "allow_cloud" | "local_only",
  effectivePolicy: "inherit" | "allow_cloud" | "local_only" = explicitPolicy,
): "永不外发" | "继承：永不外发" | null {
  if (explicitPolicy === "local_only") return "永不外发";
  return effectivePolicy === "local_only" ? "继承：永不外发" : null;
}

export function currentSourceFailureCount(
  files: readonly {
    status: string;
    last_error?: unknown | null;
    failure_count: number;
  }[],
): number {
  return files.filter((file) => file.status === "error" || Boolean(file.last_error)).length;
}

export function ingestionJobPresentation(status: string): {
  label: string;
  tone: CapabilityTone;
  active: boolean;
} {
  if (status === "queued") return { label: "等待同步", tone: "neutral", active: true };
  if (status === "running") return { label: "正在同步", tone: "neutral", active: true };
  if (status === "completed") return { label: "同步完成", tone: "success", active: false };
  if (status === "completed_with_errors") {
    return { label: "同步完成，部分失败", tone: "warning", active: false };
  }
  return { label: "同步失败", tone: "danger", active: false };
}

type PollableIngestionJob = { id: string; status: string };

export type IngestionPollingOptions<T extends PollableIngestionJob> = {
  signal?: AbortSignal;
  wait?: (milliseconds: number, signal: AbortSignal) => Promise<void>;
  onUpdate?: (job: T) => void;
  intervalMs?: number;
  maxPolls?: number;
};

function aborted(): DOMException {
  return new DOMException("Ingestion polling was cancelled", "AbortError");
}

export function createLocalSourceRefreshCoordinator() {
  let latestSnapshotGeneration = 0;

  return {
    invalidate() {
      latestSnapshotGeneration += 1;
    },
    async refresh<TFiles, TSnapshot>({
      dialogGeneration,
      currentDialogGeneration,
      signal,
      loadFiles,
      loadSnapshot,
      commitFiles,
      commitSnapshot,
    }: {
      dialogGeneration: number;
      currentDialogGeneration: () => number;
      signal: AbortSignal;
      loadFiles: () => Promise<TFiles>;
      loadSnapshot: () => Promise<TSnapshot>;
      commitFiles: (files: TFiles) => void;
      commitSnapshot: (snapshot: TSnapshot) => void;
    }): Promise<void> {
      if (signal.aborted || currentDialogGeneration() !== dialogGeneration) throw aborted();
      const snapshotGeneration = ++latestSnapshotGeneration;
      const isCurrentDialog = () =>
        !signal.aborted && currentDialogGeneration() === dialogGeneration;

      const filesRequest = loadFiles().then((files) => {
        if (!isCurrentDialog()) throw aborted();
        commitFiles(files);
      });
      const snapshotRequest = loadSnapshot().then((snapshot) => {
        if (!isCurrentDialog()) throw aborted();
        if (snapshotGeneration === latestSnapshotGeneration) commitSnapshot(snapshot);
      });

      await Promise.all([filesRequest, snapshotRequest]);
    },
  };
}

export type LocalSourceRefreshCoordinator = ReturnType<typeof createLocalSourceRefreshCoordinator>;

export function createLocalSourceRefreshHandler<TSourceId, TFiles, TSnapshot>({
  coordinator,
  currentDialogGeneration,
  loadFiles,
  loadSnapshot,
  commitFiles,
  commitSnapshot,
}: {
  coordinator: LocalSourceRefreshCoordinator;
  currentDialogGeneration: () => number;
  loadFiles: (sourceId: TSourceId) => Promise<TFiles>;
  loadSnapshot: (sourceId: TSourceId) => Promise<TSnapshot>;
  commitFiles: (sourceId: TSourceId, files: TFiles) => void;
  commitSnapshot: (snapshot: TSnapshot) => void;
}) {
  return (sourceId: TSourceId, dialogGeneration: number, signal: AbortSignal) =>
    coordinator.refresh({
      dialogGeneration,
      currentDialogGeneration,
      signal,
      loadFiles: () => loadFiles(sourceId),
      loadSnapshot: () => loadSnapshot(sourceId),
      commitFiles: (files) => commitFiles(sourceId, files),
      commitSnapshot,
    });
}

async function abortableWait(milliseconds: number, signal: AbortSignal): Promise<void> {
  if (signal.aborted) throw aborted();
  await new Promise<void>((resolve, reject) => {
    const onAbort = () => {
      clearTimeout(timer);
      reject(aborted());
    };
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", onAbort);
      resolve();
    }, milliseconds);
    signal.addEventListener("abort", onAbort, { once: true });
  });
}

export async function pollIngestionJob<T extends PollableIngestionJob>(
  initialJob: T,
  readJob: (jobId: string) => Promise<T>,
  options: IngestionPollingOptions<T> = {},
): Promise<T> {
  const signal = options.signal ?? new AbortController().signal;
  const wait = options.wait ?? abortableWait;
  let job = initialJob;
  if (signal.aborted) throw aborted();
  options.onUpdate?.(job);
  for (let poll = 0; ingestionJobPresentation(job.status).active; poll += 1) {
    if (poll >= (options.maxPolls ?? 300)) return job;
    await wait(options.intervalMs ?? 1000, signal);
    if (signal.aborted) throw aborted();
    job = await readJob(job.id);
    if (signal.aborted) throw aborted();
    options.onUpdate?.(job);
  }
  return job;
}

export async function pollIngestionJobAndRefresh<T extends PollableIngestionJob>(
  initialJob: T,
  readJob: (jobId: string) => Promise<T>,
  refreshTerminalState: (job: T) => Promise<void>,
  options: IngestionPollingOptions<T> = {},
): Promise<T> {
  const job = await pollIngestionJob(initialJob, readJob, options);
  if (options.signal?.aborted) throw aborted();
  if (!ingestionJobPresentation(job.status).active) {
    await refreshTerminalState(job);
  }
  return job;
}

export async function beginOrRecoverSourceSync<T extends PollableIngestionJob>({
  start,
  latest,
}: {
  start: () => Promise<T>;
  latest: () => Promise<T | null>;
}): Promise<T> {
  try {
    return await start();
  } catch (error) {
    if (
      typeof error !== "object" ||
      error === null ||
      !("status" in error) ||
      error.status !== 409
    ) {
      throw error;
    }
    const persisted = await latest();
    if (persisted === null || !ingestionJobPresentation(persisted.status).active) throw error;
    return persisted;
  }
}

export function createIngestionPollingRegistry() {
  const controllers = new Map<string, AbortController>();
  return {
    run<T>(key: string, task: (signal: AbortSignal) => Promise<T>): Promise<T> {
      controllers.get(key)?.abort();
      const controller = new AbortController();
      controllers.set(key, controller);
      return task(controller.signal).finally(() => {
        if (controllers.get(key) === controller) controllers.delete(key);
      });
    },
    cancel(key: string) {
      controllers.get(key)?.abort();
      controllers.delete(key);
    },
    cancelAll() {
      for (const controller of controllers.values()) controller.abort();
      controllers.clear();
    },
    activeCount() {
      return controllers.size;
    },
  };
}

export function localSourceTrace({
  capability,
  lastHeartbeatAt,
  lastScanAt,
  fileCount,
  failedCount,
  locale = "zh-CN",
  timeZone,
}: {
  capability: LocalSourceCapability;
  lastHeartbeatAt?: string | null;
  lastScanAt?: string | null;
  fileCount: number;
  failedCount: number;
  locale?: string;
  timeZone?: string;
}): { label: string; value: string; tone: CapabilityTone }[] {
  const environmentLabels: Record<LocalSourceCapability["reason"], string> = {
    desktop_profile: "本地下载版",
    private_profile: "私有部署",
    development_profile: "开发环境",
    saas_forbidden: "SaaS",
  };
  const formatTime = (value?: string | null) => {
    if (!value) return "尚无记录";
    const date = new Date(value);
    if (Number.isNaN(date.valueOf())) return "时间无效";
    return new Intl.DateTimeFormat(locale, {
      timeZone,
      year: "numeric",
      month: "numeric",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).format(date);
  };
  const unavailableAgentLabels: Partial<Record<LocalSourceCapability["status"], string>> = {
    disabled: "已关闭",
    safe_traversal_unavailable: "不支持",
    needs_authorized_root: "待授权",
    authorized_root_registry_unavailable: "授权记录异常",
    unknown_deployment_profile: "不可用",
  };
  const agentValue =
    capability.status === "unavailable_in_saas"
      ? "不连接"
      : (unavailableAgentLabels[capability.status] ?? (capability.agentOnline ? "在线" : "离线"));
  const environmentValue =
    capability.status === "unknown_deployment_profile"
      ? "未知部署"
      : environmentLabels[capability.reason];

  return [
    { label: "运行环境", value: environmentValue, tone: "neutral" },
    {
      label: "本地 Agent",
      value: agentValue,
      tone: capability.agentOnline ? "success" : "neutral",
    },
    {
      label: "最近扫描",
      value: formatTime(lastScanAt),
      tone: "neutral",
    },
    {
      label: "文件 / 失败",
      value: capability.status === "unavailable_in_saas" ? "—" : `${fileCount} / ${failedCount}`,
      tone: failedCount > 0 ? "warning" : "success",
    },
  ];
}
