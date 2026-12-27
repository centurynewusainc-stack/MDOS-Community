import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  AlertCircle,
  CalendarDays,
  Check,
  ChevronRight,
  Clock3,
  Inbox,
  ListChecks,
  Loader2,
  Pause,
  Play,
  RefreshCw,
  ShieldCheck,
  Unplug,
} from "lucide-react";
import { toast } from "sonner";

import {
  continuityAPI,
  localContinuityAPI,
  sourceAPI,
  type ContinuityAccount,
  type ContinuityCollection,
  type ContinuityDisconnectPreview,
  type ContinuityScopeSnapshot,
  type ContinuitySyncJob,
  type LocalChannelAccountStatus,
  type LocalChannelStatus,
  type LocalContinuityChannel,
  type LocalContinuityPreview,
  type LocalContinuityStatus,
  type LocalSourceKind,
} from "@/lib/api/client";
import {
  LOCAL_MAC_SOURCES,
  buildLocalScopeUpdate,
  localInitialSyncSince,
  localJobAggregateForSource,
  localPersistedRangeState,
  localPollRetryDelay,
  mergeLocalSyncJobs,
  resolveLocalInitialSyncSince,
  localSourceFlow,
  localSourceJobSummary,
  shouldShowLocalMacSources,
  type LocalCollectionSelection,
  type LocalDeploymentProfile,
  type LocalInitialSyncChoice,
  type LocalTrackedSyncJob,
  replaceLocalTriggerBatch,
} from "@/lib/local-continuity";
import { cn } from "@/lib/utils";

const EMPTY_SELECTION: LocalCollectionSelection = { email: [], calendar: [], reminder: [] };

const sourceIcons = {
  email: Inbox,
  calendar: CalendarDays,
  reminder: ListChecks,
} satisfies Record<LocalContinuityChannel, typeof Inbox>;

const permissionLabels = {
  authorized: "已授权",
  denied: "未授权",
  not_determined: "待授权",
} as const;

const jobLabels: Record<ContinuitySyncJob["status"], string> = {
  queued: "等待同步",
  running: "正在同步",
  succeeded: "同步完成",
  partial: "部分完成",
  failed: "同步失败",
  cancelled: "同步已停止",
};

function formatLocalTime(value: string | null): string {
  if (!value) return "尚无记录";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return "尚无记录";
  return new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(parsed);
}

function profileFromConnectorCapabilities(
  capabilities: Awaited<ReturnType<typeof sourceAPI.capabilities>> | null,
): LocalDeploymentProfile | null {
  const reason = capabilities?.local_directory?.reason;
  if (reason === "desktop_profile") return "desktop";
  if (reason === "development_profile") return "development";
  if (reason === "private_profile") return "private";
  if (reason === "saas_forbidden") return "saas";
  return null;
}

export function LocalMacSourceBoundary({
  enabled,
  profile,
  children = null,
}: {
  enabled: boolean;
  profile: LocalDeploymentProfile | null;
  children?: ReactNode;
}) {
  return shouldShowLocalMacSources(enabled, profile) ? <>{children}</> : null;
}

type ExperienceProps = {
  status: LocalContinuityStatus | null;
  account: ContinuityAccount | null;
  collections: ContinuityCollection[];
  scope: ContinuityScopeSnapshot | null;
  preview: LocalContinuityPreview | null;
  jobs: ContinuitySyncJob[];
  channelAccountStatus?: LocalChannelAccountStatus | null;
  permissionActions?: Partial<Record<LocalSourceKind, "open_mail_and_retry">>;
  busy: boolean;
  permissionBusySource?: LocalSourceKind | null;
  loading?: boolean;
  error?: string | null;
  initialChoice: LocalInitialSyncChoice;
  customDate: string;
  initialSyncSince?: string | null;
  selected: LocalCollectionSelection;
  onRefreshPermissions: () => void;
  onRequestPermission?: (sourceKind: LocalSourceKind) => void;
  onConnect: () => void;
  onInitialChoiceChange: (choice: LocalInitialSyncChoice) => void;
  onCustomDateChange: (value: string) => void;
  onToggleCollection: (channel: LocalContinuityChannel, id: string) => void;
  onPreview: () => void;
  onConfirmSync: () => void;
  onRescanChannel?: (sourceKind: LocalSourceKind) => void;
  onToggleChannel?: (sourceKind: LocalSourceKind, enabled: boolean) => void;
  onDisconnect: (policy: "keep_imported" | "delete_imported") => void;
  onRetryCleanup?: () => void;
  pollWarning?: string | null;
  onManualRefresh?: () => void;
};

export function LocalMacSourceExperience({
  status,
  account,
  collections,
  scope,
  preview,
  jobs,
  channelAccountStatus = null,
  permissionActions = {},
  busy,
  permissionBusySource = null,
  loading = false,
  error = null,
  initialChoice,
  customDate,
  initialSyncSince = null,
  selected,
  onRefreshPermissions,
  onRequestPermission = () => {},
  onConnect,
  onInitialChoiceChange,
  onCustomDateChange,
  onToggleCollection,
  onPreview,
  onConfirmSync,
  onRescanChannel = () => {},
  onToggleChannel = () => {},
  onDisconnect,
  onRetryCleanup = () => {},
  pollWarning = null,
  onManualRefresh = () => {},
}: ExperienceProps) {
  const selectedCount = Object.values(selected).reduce((total, ids) => total + ids.length, 0);
  const allPermissionsReady =
    status?.bridge_available === true &&
    LOCAL_MAC_SOURCES.every((definition) =>
      status.sources.some(
        (source) =>
          source.source_kind === definition.kind &&
          source.available &&
          source.permission === "authorized",
      ),
    );

  return (
    <section aria-labelledby="local-mac-source-heading" className="space-y-4">
      <div className="flex flex-col gap-3 border-b border-border pb-4 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <p className="font-mono text-[10px] uppercase tracking-[0.18em] text-gold">
            On-device evidence
          </p>
          <h3
            id="local-mac-source-heading"
            className="mt-1 text-[16px] font-semibold text-foreground"
          >
            这台 Mac 的连续信息源
          </h3>
          <p className="mt-1 max-w-2xl text-[12px] leading-5 text-muted-foreground">
            只读取你明确选择的邮箱、日历和提醒列表。不会发送邮件、修改事件或完成提醒事项。
          </p>
        </div>
        {!account && (
          <button
            type="button"
            disabled={busy || !allPermissionsReady}
            onClick={onConnect}
            className="inline-flex shrink-0 items-center justify-center gap-2 rounded-lg bg-primary px-3 py-2 text-[12px] font-medium text-primary-foreground focus-visible:ring-focus disabled:cursor-not-allowed disabled:opacity-45"
          >
            {busy ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" />
            ) : (
              <ShieldCheck className="h-3.5 w-3.5" />
            )}
            连接这台 Mac
          </button>
        )}
      </div>

      {status?.bridge_available === false && (
        <div
          role="alert"
          className="flex gap-2 rounded-lg border border-danger/25 bg-danger/5 p-3 text-[11px] text-danger"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          本机桥接器当前不可用。请先启动签名的 MDOS 本地应用，再重新检查。
        </div>
      )}

      {loading && (
        <div
          role="status"
          className="flex items-center gap-2 rounded-lg border border-border p-3 text-[11px] text-muted-foreground"
        >
          <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" />
          正在读取本机来源状态
        </div>
      )}
      {error && (
        <div
          role="alert"
          className="rounded-lg border border-danger/25 bg-danger/5 p-3 text-[11px] text-danger"
        >
          {error}
        </div>
      )}
      {pollWarning && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-gold/30 bg-gold/5 p-3 text-[11px] text-foreground"
        >
          <span>{pollWarning}</span>
          <button
            type="button"
            onClick={onManualRefresh}
            className="rounded-lg border border-border bg-background px-3 py-2 font-medium focus-visible:ring-focus"
          >
            手动刷新状态
          </button>
        </div>
      )}

      {account && channelAccountStatus?.status === "disconnected" && (
        <div
          role="status"
          className="rounded-lg border border-border bg-surface-2/45 p-3 text-[11px] text-muted-foreground"
        >
          <p className="font-medium text-foreground">本地连接已断开</p>
          {channelAccountStatus.cleanup_status === "failed" ? (
            <p className="mt-1 text-danger">
              清理未完成 · {channelAccountStatus.cleanup_error_code ?? "cleanup_failed"}
            </p>
          ) : channelAccountStatus.cleanup_status === "pending" ||
            channelAccountStatus.cleanup_status === "running" ? (
            <p className="mt-1">清理仍在进行，完成前不会重新连接。</p>
          ) : (
            <p className="mt-1">已导入内容按断开时选择的策略处理。</p>
          )}
          {channelAccountStatus.cleanup_retryable && (
            <button
              type="button"
              data-retry-local-cleanup
              disabled={busy}
              onClick={onRetryCleanup}
              className="mt-2 rounded-lg border border-border bg-background px-3 py-2 text-[11px] font-medium text-foreground focus-visible:ring-focus disabled:opacity-50"
            >
              重试清理
            </button>
          )}
        </div>
      )}

      {!account && status?.bridge_available === true && !allPermissionsReady && (
        <div className="flex flex-col gap-2 rounded-lg border border-border bg-surface-2/45 p-3 text-[11px] text-muted-foreground sm:flex-row sm:items-center sm:justify-between">
          <p>
            请先在“系统设置 → 隐私与安全性”中允许日历、提醒事项和 Apple Mail 自动化。MDOS
            只检查真实权限状态，不会假装已经授权。
          </p>
          <button
            type="button"
            disabled={busy}
            onClick={onRefreshPermissions}
            className="shrink-0 rounded-lg border border-border bg-background px-3 py-2 text-[11px] font-medium text-foreground focus-visible:ring-focus disabled:opacity-50"
          >
            重新检查权限
          </button>
        </div>
      )}

      <div className="grid gap-3 xl:grid-cols-3">
        {LOCAL_MAC_SOURCES.map((definition) => {
          const Icon = sourceIcons[definition.channel];
          const permission = status?.sources.find(
            (source) => source.source_kind === definition.kind,
          );
          const persistedChannel = channelAccountStatus?.channels.find(
            (channel) => channel.source_kind === definition.kind,
          );
          const sourceCollections = collections.filter(
            (collection) => collection.channel === definition.channel,
          );
          const sourcePreview = preview?.collections.filter(
            (collection) => collection.channel === definition.channel,
          );
          const aggregate = localJobAggregateForSource(jobs, definition.kind);
          const job = aggregate ?? persistedChannel?.latest_job;
          const jobSummary = localSourceJobSummary(persistedChannel, aggregate);
          const flow = localSourceFlow({
            permission: permission?.permission ?? null,
            selectedCollectionCount: selected[definition.channel].length,
            previewed: Boolean(sourcePreview?.length),
            jobStatus: job?.status ?? null,
          });

          return (
            <article
              key={definition.kind}
              data-local-source-card={definition.kind}
              className="flex min-w-0 flex-col rounded-xl border border-border bg-card p-4 shadow-card"
            >
              <div className="flex items-start gap-3">
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-surface-2 text-foreground">
                  <Icon className="h-4 w-4" aria-hidden="true" />
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h4 className="text-[13px] font-semibold text-foreground">
                      {definition.label}
                    </h4>
                    <span
                      className={cn(
                        "rounded-full px-2 py-0.5 text-[10px] font-medium",
                        permission?.permission === "authorized"
                          ? "bg-success/10 text-success"
                          : permission?.permission === "denied"
                            ? "bg-danger/10 text-danger"
                            : "bg-muted text-muted-foreground",
                      )}
                    >
                      {permission ? permissionLabels[permission.permission] : "正在检查"}
                    </span>
                  </div>
                  <p className="mt-1 text-[11px] leading-5 text-muted-foreground">
                    {definition.description}
                  </p>
                </div>
              </div>

              <ol
                aria-label={`${definition.label}连接进度`}
                className="mt-4 grid grid-cols-4 gap-1"
              >
                {flow.map((step, index) => (
                  <li key={step.id} className="min-w-0">
                    <div
                      className="flex items-center"
                      aria-current={step.state === "active" ? "step" : undefined}
                    >
                      <span
                        className={cn(
                          "flex h-5 w-5 shrink-0 items-center justify-center rounded-full border text-[9px]",
                          step.state === "complete" &&
                            "border-success/40 bg-success/10 text-success",
                          step.state === "active" && "border-gold/50 bg-gold/10 text-foreground",
                          step.state === "blocked" && "border-danger/40 bg-danger/10 text-danger",
                          step.state === "waiting" && "border-border text-muted-foreground",
                        )}
                      >
                        {step.state === "complete" ? <Check className="h-3 w-3" /> : index + 1}
                      </span>
                      {index < flow.length - 1 && (
                        <span className="mx-1 h-px min-w-0 flex-1 bg-border" />
                      )}
                    </div>
                    <span className="mt-1 block truncate text-[9px] text-muted-foreground">
                      {step.label}
                    </span>
                  </li>
                ))}
              </ol>

              {permission?.permission === "authorized" && (
                <p className="mt-3 rounded-lg bg-surface-2/60 px-2.5 py-2 text-[10px] leading-4 text-muted-foreground">
                  系统授予完整访问，MDOS 本阶段只读取。
                </p>
              )}
              {permission?.permission === "denied" && (
                <p className="mt-3 rounded-lg bg-danger/5 px-2.5 py-2 text-[10px] leading-4 text-danger">
                  请在“系统设置 → 隐私与安全性”中允许访问，然后返回重新检查。
                </p>
              )}
              {permission?.permission !== "authorized" && (
                <div className="mt-3 space-y-2">
                  <button
                    type="button"
                    data-permission-request={definition.kind}
                    disabled={
                      busy || permissionBusySource !== null || status?.bridge_available !== true
                    }
                    onClick={() => onRequestPermission(definition.kind)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-2 text-[11px] font-medium text-foreground focus-visible:ring-focus disabled:opacity-50"
                  >
                    {permissionBusySource === definition.kind && (
                      <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" />
                    )}
                    {definition.kind === "apple_mail"
                      ? "检查 Apple Mail 权限"
                      : definition.kind === "macos_calendar"
                        ? "请求日历权限"
                        : "请求提醒事项权限"}
                  </button>
                  {permissionActions[definition.kind] === "open_mail_and_retry" && (
                    <p className="rounded-lg bg-gold/10 px-2.5 py-2 text-[10px] leading-4 text-foreground">
                      请先打开 Apple Mail，然后重新检查。系统可能在 Mail 读取时显示自动化确认。
                    </p>
                  )}
                </div>
              )}

              {account && channelAccountStatus?.status !== "disconnected" && (
                <div className="mt-4 flex flex-1 flex-col border-t border-border pt-3">
                  <fieldset>
                    <legend className="text-[10px] font-medium text-foreground">读取范围</legend>
                    <p className="mt-1 text-[10px] text-muted-foreground">
                      时间范围：
                      {initialChoice === "custom"
                        ? customDate || "待选择日期"
                        : `最近 ${initialChoice} 天`}
                    </p>
                    {initialSyncSince && (
                      <p className="mt-1 break-all font-mono text-[9px] text-muted-foreground">
                        实际读取起点：{initialSyncSince}
                      </p>
                    )}
                    <div className="mt-2 max-h-28 space-y-1 overflow-auto pr-1">
                      {sourceCollections.length === 0 ? (
                        <p className="text-[10px] text-muted-foreground">没有可选集合。</p>
                      ) : (
                        sourceCollections.map((collection) => (
                          <label
                            key={collection.id}
                            className="flex cursor-pointer items-center gap-2 rounded-md px-1.5 py-1 text-[11px] text-foreground hover:bg-surface-2 focus-within:ring-focus"
                          >
                            <input
                              type="checkbox"
                              checked={selected[definition.channel].includes(collection.id)}
                              onChange={() => onToggleCollection(definition.channel, collection.id)}
                              className="h-3.5 w-3.5 rounded border-border accent-primary"
                            />
                            <span className="truncate">{collection.name}</span>
                          </label>
                        ))
                      )}
                    </div>
                  </fieldset>

                  <dl className="mt-3 grid grid-cols-2 gap-2 rounded-lg bg-surface-2/45 p-2.5 text-[10px]">
                    <div>
                      <dt className="text-muted-foreground">状态</dt>
                      <dd className="mt-0.5 font-medium text-foreground">
                        {jobSummary.status ? jobLabels[jobSummary.status] : "暂无任务历史"}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-muted-foreground">最近同步</dt>
                      <dd className="mt-0.5 font-medium text-foreground">
                        {jobSummary.lastSyncedAt
                          ? formatLocalTime(jobSummary.lastSyncedAt)
                          : "暂无或未知"}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-muted-foreground">记录总数</dt>
                      <dd className="mt-0.5 font-medium text-foreground">
                        {jobSummary.recordCount ?? "暂无或未知"}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-muted-foreground">失败</dt>
                      <dd
                        className={cn(
                          "mt-0.5 font-medium",
                          jobSummary.failedCount ? "text-danger" : "text-foreground",
                        )}
                      >
                        {jobSummary.failedCount ?? "暂无或未知"}
                      </dd>
                    </div>
                  </dl>
                  {aggregate && (
                    <p className="mt-2 break-all font-mono text-[9px] text-muted-foreground">
                      任务：{aggregate.jobIds.join(" · ")}
                      {aggregate.hasActive ? " · 仍有任务进行中" : ""}
                    </p>
                  )}

                  {sourcePreview && sourcePreview.length > 0 && (
                    <p className="mt-2 text-[10px] text-muted-foreground">
                      预览：
                      {sourcePreview
                        .filter((item) => selected[definition.channel].includes(item.id))
                        .reduce((total, item) => total + (item.estimated_count ?? 0), 0)}{" "}
                      条可估算；无法估算的集合会在确认后分批读取。
                    </p>
                  )}

                  <div className="mt-auto flex flex-wrap gap-1.5 pt-3">
                    <button
                      type="button"
                      disabled={
                        busy ||
                        persistedChannel?.sync_enabled === null ||
                        persistedChannel === undefined
                      }
                      onClick={() =>
                        onToggleChannel(definition.kind, !persistedChannel?.sync_enabled)
                      }
                      className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-1.5 text-[10px] text-foreground focus-visible:ring-focus disabled:opacity-50"
                    >
                      {persistedChannel?.sync_enabled ? (
                        <Pause className="h-3 w-3" />
                      ) : (
                        <Play className="h-3 w-3" />
                      )}
                      {persistedChannel?.sync_enabled ? "暂停自动同步" : "恢复自动同步"}
                    </button>
                    <button
                      type="button"
                      data-channel-rescan={definition.kind}
                      disabled={
                        busy ||
                        persistedChannel === undefined ||
                        persistedChannel.source_ids.length === 0 ||
                        persistedChannel.sync_enabled !== true
                      }
                      onClick={() => onRescanChannel(definition.kind)}
                      className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-1.5 text-[10px] text-foreground focus-visible:ring-focus disabled:opacity-50"
                    >
                      <RefreshCw className="h-3 w-3" /> 立即扫描
                    </button>
                    <a
                      href="#local-mac-scope"
                      className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-1.5 text-[10px] text-foreground focus-visible:ring-focus"
                    >
                      调整范围 <ChevronRight className="h-3 w-3" />
                    </a>
                  </div>
                </div>
              )}
            </article>
          );
        })}
      </div>

      {account && channelAccountStatus?.status !== "disconnected" && (
        <div
          id="local-mac-scope"
          className="rounded-xl border border-border bg-card p-4 shadow-card"
        >
          <div className="flex items-start gap-3">
            <Clock3 className="mt-0.5 h-4 w-4 text-gold" />
            <div>
              <h4 className="text-[13px] font-semibold text-foreground">首次读取时间范围</h4>
              <p className="mt-1 text-[11px] text-muted-foreground">
                默认最近 90 天。范围外内容不会进入 SQL、索引或 AI 上下文。
              </p>
            </div>
          </div>
          <div className="mt-3 flex flex-wrap gap-2" role="group" aria-label="首次读取时间范围">
            {(["30", "90", "365", "custom"] as LocalInitialSyncChoice[]).map((choice) => (
              <button
                key={choice}
                type="button"
                aria-pressed={initialChoice === choice}
                onClick={() => onInitialChoiceChange(choice)}
                className={cn(
                  "rounded-full border px-3 py-1.5 text-[11px] focus-visible:ring-focus",
                  initialChoice === choice
                    ? "border-gold/50 bg-gold/10 text-foreground"
                    : "border-border text-muted-foreground",
                )}
              >
                {choice === "custom" ? "自定义" : `${choice} 天`}
              </button>
            ))}
            {initialChoice === "custom" && (
              <label>
                <span className="sr-only">自定义起始日期</span>
                <input
                  type="date"
                  value={customDate}
                  onChange={(event) => onCustomDateChange(event.target.value)}
                  className="ml-2 h-8 rounded-lg border border-border bg-background px-2 text-[11px] focus-visible:ring-focus"
                />
              </label>
            )}
          </div>
          <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-border pt-4">
            <button
              type="button"
              disabled={busy || selectedCount === 0}
              onClick={onPreview}
              className="rounded-lg border border-border px-3 py-2 text-[11px] font-medium text-foreground focus-visible:ring-focus disabled:opacity-45"
            >
              预览读取范围
            </button>
            <button
              type="button"
              disabled={busy || !preview || selectedCount === 0}
              onClick={onConfirmSync}
              className="rounded-lg bg-primary px-3 py-2 text-[11px] font-medium text-primary-foreground focus-visible:ring-focus disabled:opacity-45"
            >
              确认并开始首次同步
            </button>
            <span className="text-[10px] text-muted-foreground">
              预览不会写入来源内容；确认后才创建同步任务。
            </span>
          </div>
          <div className="mt-4 flex flex-wrap gap-2 border-t border-border pt-4">
            <button
              type="button"
              disabled={busy}
              onClick={() => onDisconnect("keep_imported")}
              className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-2 text-[11px] text-foreground focus-visible:ring-focus disabled:opacity-50"
            >
              <Unplug className="h-3.5 w-3.5" /> 保留已导入证据并断开
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => onDisconnect("delete_imported")}
              className="inline-flex items-center gap-1.5 rounded-lg border border-danger/30 px-3 py-2 text-[11px] text-danger focus-visible:ring-focus disabled:opacity-50"
            >
              删除派生内容后断开
            </button>
          </div>
        </div>
      )}
    </section>
  );
}

export function LocalMacSourcePanel({ orgId, enabled }: { orgId: string; enabled: boolean }) {
  const [profile, setProfile] = useState<LocalDeploymentProfile | null>(null);
  const [status, setStatus] = useState<LocalContinuityStatus | null>(null);
  const [account, setAccount] = useState<ContinuityAccount | null>(null);
  const [collections, setCollections] = useState<ContinuityCollection[]>([]);
  const [scope, setScope] = useState<ContinuityScopeSnapshot | null>(null);
  const [preview, setPreview] = useState<LocalContinuityPreview | null>(null);
  const [jobs, setJobs] = useState<LocalTrackedSyncJob[]>([]);
  const [channelAccountStatus, setChannelAccountStatus] =
    useState<LocalChannelAccountStatus | null>(null);
  const [permissionActions, setPermissionActions] = useState<
    Partial<Record<LocalSourceKind, "open_mail_and_retry">>
  >({});
  const [busy, setBusy] = useState(false);
  const [permissionBusySource, setPermissionBusySource] = useState<LocalSourceKind | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pollError, setPollError] = useState<string | null>(null);
  const [pollWarning, setPollWarning] = useState<string | null>(null);
  const [pollGeneration, setPollGeneration] = useState(0);
  const [pendingFinalRefresh, setPendingFinalRefresh] = useState<{
    accountId: string;
    generation: number;
  } | null>(null);
  const finalRefreshGeneration = useRef(0);
  const pollFailures = useRef(new Map<string, number>());
  const suppressedJobs = useRef(new Set<string>());
  const [initialChoice, setInitialChoice] = useState<LocalInitialSyncChoice>("90");
  const [customDate, setCustomDate] = useState("");
  const [persistedInitialSyncSince, setPersistedInitialSyncSince] = useState<string | null>(null);
  const [rangeDirty, setRangeDirty] = useState(false);
  const [selected, setSelected] = useState<LocalCollectionSelection>(EMPTY_SELECTION);

  const visible = shouldShowLocalMacSources(enabled, profile);

  const hydrateAccount = useCallback(
    async (nextAccount: ContinuityAccount | null) => {
      setAccount(nextAccount);
      setCollections([]);
      setScope(null);
      setChannelAccountStatus(null);
      setSelected(EMPTY_SELECTION);
      setPersistedInitialSyncSince(null);
      setRangeDirty(false);
      if (!nextAccount) {
        return;
      }
      const nextChannelStatus = await localContinuityAPI.channels(orgId, nextAccount.id);
      setChannelAccountStatus(nextChannelStatus);
      if (nextChannelStatus.status === "disconnected") return;
      const [nextCollections, nextScope] = await Promise.all([
        continuityAPI.listCollections(orgId, nextAccount.id),
        continuityAPI.getScope(orgId, nextAccount.id),
      ]);
      setCollections(nextCollections);
      setScope(nextScope);
      setPersistedInitialSyncSince(nextScope.initial_sync_since);
      const persistedRange = localPersistedRangeState(nextScope.initial_sync_since);
      setInitialChoice(persistedRange.choice);
      setCustomDate(persistedRange.customDate);
      setRangeDirty(false);
      setSelected({
        email: nextScope.email_collection_ids,
        calendar: nextScope.calendar_collection_ids,
        reminder: nextScope.reminder_collection_ids,
      });
    },
    [orgId],
  );

  const refresh = useCallback(async () => {
    setLoading(true);
    setError(null);
    setPollError(null);
    const [capabilityResult, statusResult, accountsResult] = await Promise.allSettled([
      sourceAPI.capabilities(orgId),
      enabled ? localContinuityAPI.status(orgId) : Promise.resolve(null),
      enabled ? continuityAPI.listAccounts(orgId) : Promise.resolve([]),
    ]);
    const nextProfile = profileFromConnectorCapabilities(
      capabilityResult.status === "fulfilled" ? capabilityResult.value : null,
    );
    setProfile(nextProfile);
    if (!shouldShowLocalMacSources(enabled, nextProfile)) {
      setLoading(false);
      return;
    }
    if (statusResult.status === "rejected" || accountsResult.status === "rejected") {
      setError("无法读取本机来源状态，请检查本地服务后重试。");
    }
    setStatus(statusResult.status === "fulfilled" ? statusResult.value : null);
    const nextAccount =
      accountsResult.status === "fulfilled"
        ? (accountsResult.value.find((candidate) => candidate.provider === "macos_local") ?? null)
        : null;
    try {
      await hydrateAccount(nextAccount);
    } catch {
      setError("无法读取本机来源范围或清理状态。");
    } finally {
      setLoading(false);
    }
  }, [enabled, hydrateAccount, orgId]);

  useEffect(() => {
    void refresh().catch(() => toast.error("无法读取本机连续信息源状态"));
  }, [refresh]);

  useEffect(() => {
    setJobs([]);
    setPollError(null);
    setPollWarning(null);
    setPendingFinalRefresh(null);
    pollFailures.current.clear();
    suppressedJobs.current.clear();
  }, [account?.id, account?.status]);

  const activeJobKey =
    jobs
      .filter(
        (job) =>
          !suppressedJobs.current.has(job.id) &&
          (job.status === "queued" || job.status === "running" || job.status === "partial"),
      )
      .map((job) => job.id)
      .join("|") + `:${pollGeneration}`;
  useEffect(() => {
    if (activeJobKey.startsWith(":")) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let retryAttempt = 0;
    const poll = async () => {
      if (!active) return;
      const activeJobs = jobs.filter(
        (job) =>
          !suppressedJobs.current.has(job.id) &&
          ["queued", "running", "partial"].includes(job.status),
      );
      const settled = await Promise.allSettled(
        activeJobs.map((job) => continuityAPI.getSyncJob(orgId, job.id)),
      );
      if (!active) return;
      const successful = settled.flatMap((result) =>
        result.status === "fulfilled" ? [result.value] : [],
      );
      const nextJobs = mergeLocalSyncJobs(jobs, successful);
      settled.forEach((result, index) => {
        const tracked = activeJobs[index];
        if (!tracked) return;
        if (result.status === "fulfilled") {
          pollFailures.current.delete(tracked.id);
          return;
        }
        const failures = (pollFailures.current.get(tracked.id) ?? 0) + 1;
        pollFailures.current.set(tracked.id, failures);
        if (failures >= 5) suppressedJobs.current.add(tracked.id);
      });
      const hadFailure = settled.some((result) => result.status === "rejected");
      retryAttempt = hadFailure ? retryAttempt + 1 : 0;
      if (hadFailure) setPollError("部分同步任务状态暂不可用，将自动重试。");
      if (suppressedJobs.current.size > 0) {
        setPollError(null);
        setPollWarning("部分任务状态暂不可观测，已停止自动轮询，请手动刷新。");
      }
      const remainsActive = nextJobs.some(
        (job) =>
          !suppressedJobs.current.has(job.id) &&
          ["queued", "running", "partial"].includes(job.status),
      );
      if (!remainsActive && account && active) {
        finalRefreshGeneration.current += 1;
        setPendingFinalRefresh({
          accountId: account.id,
          generation: finalRefreshGeneration.current,
        });
      }
      setJobs((current) => mergeLocalSyncJobs(current, successful) as LocalTrackedSyncJob[]);
      if (remainsActive && account) {
        try {
          const persisted = await localContinuityAPI.channels(orgId, account.id);
          if (active) {
            setChannelAccountStatus(persisted);
            if (!hadFailure) setPollError(null);
          }
        } catch {
          if (active) setPollError("同步仍在进行，但暂时无法刷新来源统计。");
        }
      } else if (remainsActive && !hadFailure) {
        setPollError(null);
      }
      if (remainsActive && active) {
        timer = setTimeout(() => void poll(), localPollRetryDelay(retryAttempt));
      }
    };
    void poll();
    return () => {
      active = false;
      if (timer) clearTimeout(timer);
    };
    // The id set owns one polling lifecycle. Status updates happen inside that lifecycle.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [account, activeJobKey, orgId]);

  useEffect(() => {
    if (!pendingFinalRefresh || account?.id !== pendingFinalRefresh.accountId) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let attempt = 0;
    const retry = async () => {
      if (!active) return;
      try {
        const persisted = await localContinuityAPI.channels(orgId, pendingFinalRefresh.accountId);
        if (!active) return;
        setChannelAccountStatus(persisted);
        setPollError(null);
        setPendingFinalRefresh(null);
      } catch {
        if (!active) return;
        attempt += 1;
        if (attempt >= 5) {
          setPendingFinalRefresh(null);
          setPollError(null);
          setPollWarning("最终同步统计暂不可观测，请手动刷新状态。");
          return;
        }
        if (active) timer = setTimeout(() => void retry(), localPollRetryDelay(attempt));
      }
    };
    void retry();
    return () => {
      active = false;
      if (timer) clearTimeout(timer);
    };
  }, [account?.id, orgId, pendingFinalRefresh]);

  const startAt = useMemo(() => {
    try {
      return resolveLocalInitialSyncSince({
        persisted: persistedInitialSyncSince,
        dirty: rangeDirty,
        choice: initialChoice,
        customDate,
      });
    } catch {
      return null;
    }
  }, [customDate, initialChoice, persistedInitialSyncSince, rangeDirty]);

  if (!visible) return null;

  const requestPermission = async (sourceKind: LocalSourceKind) => {
    setPermissionBusySource(sourceKind);
    try {
      const result = await localContinuityAPI.requestPermission(orgId, sourceKind);
      setPermissionActions((current) => ({
        ...current,
        [sourceKind]: result.action_required ?? undefined,
      }));
      const nextStatus = await localContinuityAPI.status(orgId);
      setStatus(nextStatus);
      const actual = nextStatus.sources.find((source) => source.source_kind === sourceKind);
      if (actual?.permission === "authorized" && actual.available) {
        toast.success("系统只读权限已确认");
      } else if (result.action_required === "open_mail_and_retry") {
        toast.info("请先打开 Apple Mail，然后重新检查权限");
      } else {
        toast.info("请完成 macOS 系统授权后重新检查");
      }
    } catch {
      toast.error("无法检查或请求该来源的系统权限");
    } finally {
      setPermissionBusySource(null);
    }
  };

  const connect = async () => {
    setBusy(true);
    try {
      await localContinuityAPI.connect(orgId);
      await refresh();
      toast.success("这台 Mac 已连接，请选择读取范围");
    } catch (error) {
      toast.error(
        error instanceof Error && error.message === "permission_required"
          ? "请先在系统设置中允许三类只读来源"
          : "无法连接这台 Mac",
      );
    } finally {
      setBusy(false);
    }
  };

  const toggleCollection = (channel: LocalContinuityChannel, id: string) => {
    setPreview(null);
    setSelected((current) => ({
      ...current,
      [channel]: current[channel].includes(id)
        ? current[channel].filter((value) => value !== id)
        : [...current[channel], id],
    }));
  };

  const loadPreview = async () => {
    if (!account || !startAt) {
      toast.error("请选择有效的过去日期");
      return;
    }
    setBusy(true);
    try {
      setPreview(await localContinuityAPI.preview(orgId, account.id, startAt));
    } catch {
      toast.error("无法预览当前读取范围");
    } finally {
      setBusy(false);
    }
  };

  const saveScope = async (autoSync: boolean) => {
    if (!account || !scope || !startAt) throw new Error("local_scope_not_ready");
    const command = buildLocalScopeUpdate({
      scopeVersion: scope.scope_version,
      selected,
      initialSyncSince: startAt,
      autoSync,
    });
    let result = await continuityAPI.updateScope(orgId, account.id, command);
    if (result.checkpoint_reset_required) {
      const accepted = window.confirm(
        `调整范围会重建 ${result.affected_checkpoint_ids.length} 个同步检查点。确认继续？`,
      );
      if (!accepted) throw new Error("scope_rebuild_cancelled");
      result = await continuityAPI.updateScope(orgId, account.id, {
        ...command,
        confirm_rebuild: true,
      });
    }
    setScope({ ...scope, ...command, scope_version: result.scope_version });
    setPersistedInitialSyncSince(startAt);
    setRangeDirty(false);
  };

  const confirmAndSync = async () => {
    if (!account || !preview) return;
    setBusy(true);
    try {
      await saveScope(true);
      const result = await continuityAPI.syncAccount(orgId, account.id);
      const ids = [...new Set(result.job_ids.length ? result.job_ids : [result.job_id])];
      const batchId = `initial:${result.job_id}`;
      setJobs((current) =>
        replaceLocalTriggerBatch(
          current,
          ids.map((id) => ({ id, status: "queued", local_batch_id: batchId })),
          ["email", "calendar", "reminder"],
        ),
      );
      toast.success("首次同步已进入队列");
    } catch (error) {
      if (!(error instanceof Error && error.message === "scope_rebuild_cancelled"))
        toast.error("无法开始首次同步");
    } finally {
      setBusy(false);
    }
  };

  const rescanChannel = async (sourceKind: LocalSourceKind) => {
    if (!account) return;
    setBusy(true);
    try {
      const result = await localContinuityAPI.rescanChannel(orgId, account.id, sourceKind);
      const channel = LOCAL_MAC_SOURCES.find((source) => source.kind === sourceKind)?.channel;
      if (!channel) throw new Error("unknown_local_source");
      const batchId = `${sourceKind}:${result.job_ids.join(",")}`;
      setJobs((current) =>
        replaceLocalTriggerBatch(
          current,
          result.job_ids.map((id) => ({
            id,
            status: "queued",
            source_kind: channel,
            local_batch_id: batchId,
          })),
          [channel],
        ),
      );
      setChannelAccountStatus((current) =>
        current
          ? {
              ...current,
              channels: current.channels.map((item) =>
                item.source_kind === sourceKind ? result : item,
              ),
            }
          : current,
      );
      toast.success("该来源扫描已进入队列");
    } catch {
      toast.error("无法创建该来源扫描任务");
    } finally {
      setBusy(false);
    }
  };

  const toggleChannel = async (sourceKind: LocalSourceKind, syncEnabled: boolean) => {
    if (!account) return;
    setBusy(true);
    try {
      const updated = await localContinuityAPI.setChannelEnabled(
        orgId,
        account.id,
        sourceKind,
        syncEnabled,
      );
      setChannelAccountStatus((current) =>
        current
          ? {
              ...current,
              channels: current.channels.map((item) =>
                item.source_kind === sourceKind ? updated : item,
              ),
            }
          : current,
      );
      toast.success(syncEnabled ? "该来源自动同步已恢复" : "该来源自动同步已暂停");
    } catch {
      toast.error("无法更新该来源自动同步状态");
    } finally {
      setBusy(false);
    }
  };

  const disconnect = async (policy: "keep_imported" | "delete_imported") => {
    if (!account) return;
    setBusy(true);
    try {
      const impact: ContinuityDisconnectPreview = await continuityAPI.disconnectPreview(
        orgId,
        account.id,
      );
      const accepted = window.confirm(
        policy === "keep_imported"
          ? `断开后保留 ${impact.source_documents} 个来源文档及历史证据。确认断开？`
          : `将删除 ${impact.source_documents} 个来源文档的派生内容。此操作需要后台清理，确认继续？`,
      );
      if (!accepted) return;
      const result = await continuityAPI.disconnect(orgId, account.id, policy);
      setPreview(null);
      setJobs([]);
      await refresh();
      if (result.cleanup_status === "completed") toast.success("本机来源已断开并完成清理");
      else if (result.cleanup_status === "failed")
        toast.error("本机来源已断开，但清理失败，可重试");
      else toast.info("本机来源已断开，后台清理仍在进行");
    } catch {
      toast.error("无法断开本机来源");
    } finally {
      setBusy(false);
    }
  };

  const retryCleanup = async () => {
    if (!account?.disconnect_policy) return;
    setBusy(true);
    try {
      const result = await continuityAPI.disconnect(orgId, account.id, account.disconnect_policy);
      await refresh();
      if (result.cleanup_status === "completed") toast.success("清理已完成");
      else if (result.cleanup_status === "failed") toast.error("清理仍未完成，请稍后重试");
      else toast.info("清理任务已重新提交");
    } catch {
      toast.error("无法重试清理");
    } finally {
      setBusy(false);
    }
  };

  const manualRefreshJobs = () => {
    pollFailures.current.clear();
    suppressedJobs.current.clear();
    setPollWarning(null);
    setPollError(null);
    setPollGeneration((current) => current + 1);
    void refresh();
  };

  return (
    <LocalMacSourceExperience
      status={status}
      account={account}
      collections={collections}
      scope={scope}
      preview={preview}
      jobs={jobs}
      channelAccountStatus={channelAccountStatus}
      permissionActions={permissionActions}
      busy={busy}
      permissionBusySource={permissionBusySource}
      loading={loading}
      error={error ?? pollError}
      pollWarning={pollWarning}
      initialChoice={initialChoice}
      customDate={customDate}
      initialSyncSince={startAt}
      selected={selected}
      onRefreshPermissions={() => void refresh()}
      onRequestPermission={(sourceKind) => void requestPermission(sourceKind)}
      onConnect={connect}
      onInitialChoiceChange={(choice) => {
        setInitialChoice(choice);
        setRangeDirty(true);
        setPreview(null);
      }}
      onCustomDateChange={(value) => {
        setCustomDate(value);
        setRangeDirty(true);
        setPreview(null);
      }}
      onToggleCollection={toggleCollection}
      onPreview={loadPreview}
      onConfirmSync={confirmAndSync}
      onRescanChannel={(sourceKind) => void rescanChannel(sourceKind)}
      onToggleChannel={(sourceKind, syncEnabled) => void toggleChannel(sourceKind, syncEnabled)}
      onDisconnect={disconnect}
      onRetryCleanup={() => void retryCleanup()}
      onManualRefresh={manualRefreshJobs}
    />
  );
}
