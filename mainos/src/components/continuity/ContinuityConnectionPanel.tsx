import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  CalendarDays,
  CheckCircle2,
  Cloud,
  Loader2,
  Mail,
  RefreshCw,
  ShieldCheck,
  Unplug,
} from "lucide-react";
import { toast } from "sonner";

import {
  continuityAPI,
  sourceAPI,
  type ContinuityAccount,
  type ContinuityChannel,
  type ContinuityCollection,
  type ContinuityDisconnectPreview,
  type ContinuityProvider,
  type ContinuityScopeSnapshot,
  type ContinuityScopeUpdate,
  type ContinuitySyncJob,
  type MicrosoftContinuityChannel,
} from "@/lib/api/client";
import {
  continuityJobBatchPresentation,
  continuityJobPresentation,
  deploymentProfileFromCapabilities,
  legacyContinuityVisible,
  pollContinuityJobBatch,
  resolveInitialSyncSince,
  yesterdayCalendarDate,
  retentionPresentation,
  type ContinuityDeploymentProfile,
  type InitialSyncChoice,
} from "@/lib/continuity";
import { cn } from "@/lib/utils";
import { useManagedDialogFocus } from "./useManagedDialogFocus";

type ProviderChoicesProps = {
  providers: ContinuityProvider[];
  deploymentProfile: ContinuityDeploymentProfile;
  onConnect: (channels: ContinuityChannel[]) => void;
  busy?: boolean;
};

type DisconnectPolicy = "keep_imported" | "delete_imported";

export function microsoftContinuityAccounts(accounts: ContinuityAccount[]): ContinuityAccount[] {
  return accounts.filter((account) => account.provider === "microsoft_graph");
}

export function microsoftContinuityChannels(
  channels: readonly string[],
): MicrosoftContinuityChannel[] {
  return channels.filter(
    (channel): channel is MicrosoftContinuityChannel =>
      channel === "email" || channel === "calendar",
  );
}

export function microsoftScopeCommand(
  scope: ContinuityScopeUpdate,
  persisted: Pick<ContinuityScopeSnapshot, "reminder_collection_ids"> | null,
): ContinuityScopeUpdate {
  return {
    ...scope,
    reminder_collection_ids: persisted?.reminder_collection_ids ?? [],
  };
}

export function ContinuityJobBatchStatus({ jobs }: { jobs: ContinuitySyncJob[] }) {
  const aggregate = continuityJobBatchPresentation(jobs);
  const active = jobs.some((job) => ["queued", "running", "partial"].includes(job.status));

  return (
    <div
      role="status"
      aria-live="polite"
      className="rounded-lg border border-border bg-surface-2/40 p-3"
    >
      <div className="flex items-start gap-2">
        {active ? (
          <Loader2 className="mt-0.5 h-4 w-4 animate-spin text-gold motion-reduce:animate-none" />
        ) : aggregate.complete ? (
          <CheckCircle2 className="mt-0.5 h-4 w-4 text-success" />
        ) : (
          <AlertCircle className="mt-0.5 h-4 w-4 text-danger" />
        )}
        <div>
          <p className="text-[12px] font-medium text-foreground">{aggregate.title}</p>
          <p className="mt-0.5 text-[11px] text-muted-foreground">{aggregate.detail}</p>
        </div>
      </div>
      <ul className="mt-2 grid gap-1 border-t border-border/70 pt-2 sm:grid-cols-2">
        {jobs.map((job, index) => {
          const presentation = continuityJobPresentation(job);
          const channel =
            job.source_kind === "email"
              ? "邮件"
              : job.source_kind === "calendar"
                ? "日历"
                : `同步任务 ${index + 1}`;
          return (
            <li key={job.id} className="text-[11px] text-muted-foreground">
              <span className="font-medium text-foreground">{channel}</span> · {presentation.title}
              <span className="sr-only">。{presentation.detail}</span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

type ContinuityDisconnectDialogProps = {
  account: ContinuityAccount;
  preview: ContinuityDisconnectPreview | null;
  policy: DisconnectPolicy | null;
  busy: boolean;
  previewError?: boolean;
  onPolicyChange: (policy: DisconnectPolicy) => void;
  onCancel: () => void;
  onConfirm: () => void;
};

export function ContinuityDisconnectDialog({
  account,
  preview,
  policy,
  busy,
  previewError = false,
  onPolicyChange,
  onCancel,
  onConfirm,
}: ContinuityDisconnectDialogProps) {
  const dialogRef = useManagedDialogFocus<HTMLElement>(true, onCancel, true);
  const metrics = preview
    ? [
        `${preview.source_documents} 个来源文档`,
        `${preview.candidate_memories} 条候选记忆`,
        `${preview.confirmed_memories} 条已确认记忆`,
        `${preview.actions} 个行动`,
        `${preview.decisions} 条决策`,
        `${preview.continuity_items} 个连续事项条目`,
      ]
    : [];

  return (
    <section
      ref={dialogRef}
      tabIndex={-1}
      role="dialog"
      aria-modal="true"
      aria-labelledby="disconnect-heading"
      className="rounded-xl border border-danger/25 bg-card p-4 shadow-elevated"
    >
      <div className="flex items-start gap-2">
        <AlertCircle className="mt-0.5 h-4 w-4 text-danger" />
        <div className="min-w-0 flex-1">
          <h3 id="disconnect-heading" className="text-[13px] font-semibold text-foreground">
            断开 {account.primary_email || "Microsoft 账号"}
          </h3>
          {preview ? (
            <>
              <p className="mt-1 text-[11px] leading-5 text-muted-foreground">
                本次操作会立即停止新同步并清除本地连接凭据。请选择已导入内容的处理方式。
              </p>
              <div
                aria-label="断开影响统计"
                className="mt-3 grid grid-cols-2 gap-x-3 gap-y-1 rounded-lg border border-border bg-surface-2/40 px-3 py-2 font-mono text-[10px] text-muted-foreground sm:grid-cols-3"
              >
                {metrics.map((metric) => (
                  <span key={metric}>{metric}</span>
                ))}
              </div>
              {preview.active_jobs > 0 && (
                <p className="mt-2 text-[11px] font-medium text-danger">
                  {preview.active_jobs} 个进行中任务会被安全取消。
                </p>
              )}
            </>
          ) : (
            <p className="mt-1 text-[11px] leading-5 text-muted-foreground" role="status">
              {previewError
                ? "无法取得断开影响，当前不会执行断开。请稍后重试。"
                : "正在计算断开影响…"}
            </p>
          )}
        </div>
      </div>
      <fieldset className="mt-3 grid gap-2 sm:grid-cols-2" disabled={!preview || busy}>
        <legend className="sr-only">选择已导入内容的保留方式</legend>
        {(["keep_imported", "delete_imported"] as const).map((optionPolicy) => {
          const option = retentionPresentation(optionPolicy);
          return (
            <label
              key={optionPolicy}
              className={cn(
                "rounded-lg border p-3 text-[11px] transition-colors",
                policy === optionPolicy ? "border-gold/50 bg-gold/5" : "border-border",
                !preview && "opacity-50",
              )}
            >
              <input
                type="radio"
                name="disconnect-policy"
                checked={policy === optionPolicy}
                onChange={() => onPolicyChange(optionPolicy)}
                className="mr-2 accent-[var(--color-gold)]"
              />
              <span className="font-medium text-foreground">{option.title}</span>
              <span className="mt-1 block leading-5 text-muted-foreground">{option.detail}</span>
            </label>
          );
        })}
      </fieldset>
      <div className="mt-3 flex justify-end gap-2">
        <button
          type="button"
          onClick={onCancel}
          className="rounded-lg border border-border px-3 py-1.5 text-[11px] focus-visible:ring-focus"
        >
          取消
        </button>
        <button
          type="button"
          data-disconnect-confirm
          disabled={!preview || !policy || busy}
          onClick={onConfirm}
          className="rounded-lg bg-danger px-3 py-1.5 text-[11px] font-medium text-white focus-visible:ring-focus disabled:opacity-40"
        >
          确认断开
        </button>
      </div>
    </section>
  );
}

export function ContinuityProviderChoices({
  providers,
  deploymentProfile,
  onConnect,
  busy = false,
}: ProviderChoicesProps) {
  const [channels, setChannels] = useState<ContinuityChannel[]>(["email", "calendar"]);
  const microsoft = providers.find((provider) => provider.provider === "microsoft_graph");
  const microsoftAvailable =
    microsoft?.availability === "available" && microsoft.configured === true;

  const toggleChannel = (channel: ContinuityChannel) => {
    setChannels((current) =>
      current.includes(channel)
        ? current.length === 1
          ? current
          : current.filter((item) => item !== channel)
        : [...current, channel],
    );
  };

  return (
    <section aria-labelledby="continuity-provider-heading" className="space-y-3">
      <div>
        <p className="font-mono text-[10px] uppercase tracking-[0.18em] text-gold">
          Read-only inputs
        </p>
        <h3
          id="continuity-provider-heading"
          className="mt-1 text-[16px] font-semibold text-foreground"
        >
          连接连续信息源
        </h3>
        <p className="mt-1 text-[12px] leading-5 text-muted-foreground">
          只读取你明确选择的邮件与日历。MDOS 不会发送邮件，也不会改动外部事件。
        </p>
      </div>

      <div className="grid gap-3 lg:grid-cols-2">
        <div className="rounded-xl border border-border bg-card p-4 shadow-card">
          <div className="flex items-start gap-3">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[#1D2438] text-white">
              <Cloud className="h-4 w-4" aria-hidden="true" />
            </div>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <h4 className="text-[13px] font-semibold text-foreground">
                  Microsoft Outlook / Microsoft 365
                </h4>
                <span
                  className={cn(
                    "rounded-full px-2 py-0.5 text-[10px] font-medium",
                    microsoftAvailable
                      ? "bg-success/10 text-success"
                      : "bg-muted text-muted-foreground",
                  )}
                >
                  {microsoftAvailable ? "可连接" : "当前不可连接"}
                </span>
              </div>
              <div className="mt-3 flex flex-wrap gap-2" aria-label="选择读取渠道">
                {(["email", "calendar"] as ContinuityChannel[]).map((channel) => {
                  const selected = channels.includes(channel);
                  return (
                    <button
                      key={channel}
                      type="button"
                      aria-pressed={selected}
                      onClick={() => toggleChannel(channel)}
                      className={cn(
                        "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] transition focus-visible:ring-focus",
                        selected
                          ? "border-gold/40 bg-gold/10 text-foreground"
                          : "border-border bg-background text-muted-foreground",
                      )}
                    >
                      {channel === "email" ? (
                        <Mail className="h-3 w-3" />
                      ) : (
                        <CalendarDays className="h-3 w-3" />
                      )}
                      {channel === "email" ? "邮件" : "日历"}
                    </button>
                  );
                })}
              </div>
              <button
                type="button"
                data-provider-action="microsoft_graph"
                disabled={!microsoftAvailable || busy}
                onClick={() => onConnect(channels)}
                className="mt-3 inline-flex items-center gap-1.5 rounded-lg bg-primary px-3 py-2 text-[12px] font-medium text-primary-foreground transition hover:opacity-90 focus-visible:ring-focus disabled:cursor-not-allowed disabled:opacity-45"
              >
                {busy && (
                  <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" />
                )}
                使用 Microsoft 登录
              </button>
            </div>
          </div>
        </div>

        <div className="rounded-xl border border-dashed border-border bg-surface-2/30 p-4">
          <div className="flex items-start gap-3">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-muted text-muted-foreground">
              <Cloud className="h-4 w-4" aria-hidden="true" />
            </div>
            <div>
              <h4 className="text-[13px] font-semibold text-foreground">Google Workspace</h4>
              <p className="mt-1 text-[11px] text-muted-foreground">
                后续接入，当前没有可用授权流程。
              </p>
              <button
                type="button"
                data-provider-action="google_workspace"
                disabled
                className="mt-3 rounded-lg border border-border px-3 py-2 text-[12px] text-muted-foreground disabled:cursor-not-allowed"
              >
                后续接入
              </button>
            </div>
          </div>
        </div>
      </div>

      {legacyContinuityVisible(deploymentProfile) && (
        <div className="rounded-lg border border-border bg-surface-2/40 px-3 py-2 text-[11px] text-muted-foreground">
          此部署配置保留 <span className="font-medium text-foreground">IMAP</span> 与{" "}
          <span className="font-medium text-foreground">CalDAV</span> 旧连接记录；Stage E
          不提供新密码连接入口。
        </div>
      )}
    </section>
  );
}

type ScopeEditorProps = {
  account: ContinuityAccount;
  collections: ContinuityCollection[];
  scope: ContinuityScopeSnapshot | null;
  hydrating: boolean;
  onSave: (scope: ContinuityScopeUpdate) => Promise<void>;
  onSync: () => Promise<void>;
  onReauthorize: () => Promise<void>;
  busy?: boolean;
};

export function ContinuityDisconnectLifecycleStatus({
  account,
  busy = false,
  onRetry,
}: {
  account: ContinuityAccount;
  busy?: boolean;
  onRetry: () => void;
}) {
  if (account.status !== "disconnected" || !account.disconnect_policy) return null;
  const cleanup = account.disconnect_cleanup_status;
  const revoke = account.provider_revoke_status;
  const cleanupLabel =
    cleanup === "completed"
      ? "本地保留策略已完成"
      : cleanup === "failed"
        ? "清理未完成"
        : cleanup === "running"
          ? "正在继续清理"
          : "清理等待恢复";
  const revokeLabel =
    revoke === "completed"
      ? "远端授权已撤销"
      : revoke === "needs_user_action"
        ? "需要在 Microsoft 中检查授权"
        : revoke === "unsupported"
          ? "服务不支持远端撤销"
          : revoke === "failed"
            ? "远端撤销未完成"
            : "远端撤销等待处理";
  const retryable =
    account.disconnect_cleanup_retryable ?? (cleanup === "failed" || cleanup === "pending");
  const managementUrl = account.provider_authorization_management_url;
  return (
    <div
      role="status"
      className="rounded-lg border border-warning/30 bg-warning/5 px-3 py-2 text-[11px] text-muted-foreground"
    >
      <strong className="font-medium text-foreground">本地连接已断开</strong>
      <span className="ml-2">
        {cleanupLabel}；{revokeLabel}。
      </span>
      {retryable && (
        <button
          type="button"
          data-retry-disconnect-cleanup
          disabled={busy}
          onClick={onRetry}
          className="ml-2 rounded-md border border-border px-2 py-1 text-foreground focus-visible:ring-focus disabled:opacity-50"
        >
          重试清理
        </button>
      )}
      {managementUrl &&
        (revoke === "unsupported" || revoke === "failed" || revoke === "needs_user_action") && (
          <a
            data-provider-authorization-management
            href={managementUrl}
            target="_blank"
            rel="noreferrer"
            className="ml-2 inline-flex rounded-md border border-border px-2 py-1 text-foreground underline-offset-2 hover:underline focus-visible:ring-focus"
          >
            前往 Microsoft 管理授权
          </a>
        )}
    </div>
  );
}

export function ContinuityScopeEditor({
  account,
  collections,
  scope,
  hydrating,
  onSave,
  onSync,
  onReauthorize,
  busy = false,
}: ScopeEditorProps) {
  const [emailIds, setEmailIds] = useState<string[]>(() => [
    ...(scope?.email_collection_ids ?? []),
  ]);
  const [calendarIds, setCalendarIds] = useState<string[]>(() => [
    ...(scope?.calendar_collection_ids ?? []),
  ]);
  const [syncChoice, setSyncChoice] = useState<InitialSyncChoice>(() =>
    scope?.initial_sync_since ? "custom" : "90",
  );
  const [customDate, setCustomDate] = useState(() => scope?.initial_sync_since?.slice(0, 10) || "");
  const [syncWindowDirty, setSyncWindowDirty] = useState(false);
  const [syncUntil, setSyncUntil] = useState(() => scope?.sync_until?.slice(0, 10) || "");
  const [syncUntilDirty, setSyncUntilDirty] = useState(false);
  const [includeContacts, setIncludeContacts] = useState(
    () => scope?.include_contacts.join(", ") || "",
  );
  const [excludeContacts, setExcludeContacts] = useState(
    () => scope?.exclude_contacts.join(", ") || "",
  );
  const [includeDomains, setIncludeDomains] = useState(
    () => scope?.include_domains.join(", ") || "",
  );
  const [excludeDomains, setExcludeDomains] = useState(
    () => scope?.exclude_domains.join(", ") || "",
  );
  const [analysisEnabled, setAnalysisEnabled] = useState(() => scope?.analysis_enabled ?? false);
  const [autoSync, setAutoSync] = useState(() => scope?.auto_sync ?? false);
  const [syncInterval, setSyncInterval] = useState(() => scope?.sync_interval_minutes ?? 60);

  useEffect(() => {
    if (!scope) return;
    setEmailIds([...scope.email_collection_ids]);
    setCalendarIds([...scope.calendar_collection_ids]);
    setSyncChoice(scope.initial_sync_since ? "custom" : "90");
    setCustomDate(scope.initial_sync_since?.slice(0, 10) || "");
    setSyncWindowDirty(false);
    setSyncUntil(scope.sync_until?.slice(0, 10) || "");
    setSyncUntilDirty(false);
    setIncludeContacts(scope.include_contacts.join(", "));
    setExcludeContacts(scope.exclude_contacts.join(", "));
    setIncludeDomains(scope.include_domains.join(", "));
    setExcludeDomains(scope.exclude_domains.join(", "));
    setAnalysisEnabled(scope.analysis_enabled);
    setAutoSync(scope.auto_sync);
    setSyncInterval(scope.sync_interval_minutes);
  }, [account.id, scope]);

  const splitList = (value: string) =>
    value
      .split(/[\n,]/)
      .map((item) => item.trim())
      .filter(Boolean);

  const toggleCollection = (collection: ContinuityCollection) => {
    const [ids, setIds] =
      collection.channel === "email" ? [emailIds, setEmailIds] : [calendarIds, setCalendarIds];
    setIds(
      ids.includes(collection.id)
        ? ids.filter((id) => id !== collection.id)
        : [...ids, collection.id],
    );
  };

  const handleSave = async () => {
    if (!scope) return;
    try {
      await onSave({
        expected_scope_version: scope.scope_version,
        email_collection_ids: emailIds,
        calendar_collection_ids: calendarIds,
        initial_sync_since:
          scope.initial_sync_since && !syncWindowDirty
            ? scope.initial_sync_since
            : resolveInitialSyncSince(syncChoice, customDate || undefined),
        sync_until:
          scope.sync_until && !syncUntilDirty
            ? scope.sync_until
            : syncUntil
              ? `${syncUntil}T23:59:59.999Z`
              : null,
        include_contacts: splitList(includeContacts),
        exclude_contacts: splitList(excludeContacts),
        include_domains: splitList(includeDomains),
        exclude_domains: splitList(excludeDomains),
        analysis_enabled: analysisEnabled,
        auto_sync: autoSync,
        sync_interval_minutes: syncInterval,
      });
    } catch (error) {
      toast.error(
        error instanceof Error && error.message === "past_date_required"
          ? "自定义日期必须早于今天"
          : "无法保存同步范围",
      );
    }
  };

  const normalized = (values: string[]) => [...values].sort().join("\n");
  const initialValue =
    scope?.initial_sync_since && !syncWindowDirty
      ? scope.initial_sync_since
      : (() => {
          try {
            return resolveInitialSyncSince(syncChoice, customDate || undefined);
          } catch {
            return "";
          }
        })();
  const currentSyncUntil =
    scope?.sync_until && !syncUntilDirty
      ? scope.sync_until
      : syncUntil
        ? `${syncUntil}T23:59:59.999Z`
        : null;
  const dirty = Boolean(
    scope &&
    (normalized(emailIds) !== normalized(scope.email_collection_ids) ||
      normalized(calendarIds) !== normalized(scope.calendar_collection_ids) ||
      initialValue !== (scope.initial_sync_since || "") ||
      currentSyncUntil !== scope.sync_until ||
      normalized(splitList(includeContacts)) !== normalized(scope.include_contacts) ||
      normalized(splitList(excludeContacts)) !== normalized(scope.exclude_contacts) ||
      normalized(splitList(includeDomains)) !== normalized(scope.include_domains) ||
      normalized(splitList(excludeDomains)) !== normalized(scope.exclude_domains) ||
      analysisEnabled !== scope.analysis_enabled ||
      autoSync !== scope.auto_sync ||
      syncInterval !== scope.sync_interval_minutes),
  );

  return (
    <section
      className="rounded-xl border border-border bg-card p-4"
      aria-label={`${account.display_name || account.primary_email || "账号"} 同步范围`}
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-4 w-4 text-success" />
            <h4 className="text-[13px] font-semibold text-foreground">
              {account.display_name || account.primary_email || "Microsoft 账号"}
            </h4>
          </div>
          <p className="mt-1 font-mono text-[10px] text-muted-foreground">
            {account.primary_email || account.provider} · {account.status}
          </p>
        </div>
        {account.status === "error" && (
          <button
            type="button"
            onClick={onReauthorize}
            className="rounded-lg border border-danger/30 px-3 py-1.5 text-[11px] text-danger focus-visible:ring-focus"
          >
            重新授权
          </button>
        )}
      </div>

      {!scope && (
        <p
          role="status"
          className="mt-3 rounded-lg bg-surface-2 px-3 py-2 text-[11px] text-muted-foreground"
        >
          正在读取已保存范围，读取完成前不会启用保存。
        </p>
      )}

      <fieldset className="mt-4">
        <legend className="text-[11px] font-medium text-foreground">读取范围</legend>
        <div className="mt-2 grid gap-2 sm:grid-cols-2">
          {collections.length === 0 ? (
            <p className="col-span-full rounded-lg bg-surface-2/50 px-3 py-2 text-[11px] text-muted-foreground">
              暂无可选文件夹或日历。连接完成后刷新列表。
            </p>
          ) : (
            collections.map((collection) => {
              const selected =
                collection.channel === "email"
                  ? emailIds.includes(collection.id)
                  : calendarIds.includes(collection.id);
              return (
                <label
                  key={`${collection.channel}:${collection.id}`}
                  className="flex items-center gap-2 rounded-lg border border-border px-3 py-2 text-[11px]"
                >
                  <input
                    type="checkbox"
                    data-collection-id={collection.id}
                    checked={selected}
                    onChange={() => toggleCollection(collection)}
                    className="accent-[var(--color-gold)]"
                  />
                  {collection.channel === "email" ? (
                    <Mail className="h-3.5 w-3.5 text-gold" />
                  ) : (
                    <CalendarDays className="h-3.5 w-3.5 text-gold" />
                  )}
                  <span className="truncate">{collection.name}</span>
                </label>
              );
            })
          )}
        </div>
      </fieldset>

      <fieldset className="mt-4">
        <legend className="text-[11px] font-medium text-foreground">首次同步</legend>
        <div className="mt-2 flex flex-wrap gap-2">
          {(
            [
              ["30", "30 天"],
              ["90", "90 天"],
              ["365", "365 天"],
              ["custom", "自定义日期"],
            ] as const
          ).map(([value, label]) => (
            <label
              key={value}
              className={cn(
                "rounded-full border px-2.5 py-1 text-[11px]",
                syncChoice === value ? "border-gold/50 bg-gold/10" : "border-border",
              )}
            >
              <input
                className="sr-only"
                type="radio"
                name={`sync-window-${account.id}`}
                value={value}
                checked={syncChoice === value}
                onChange={() => {
                  setSyncChoice(value);
                  setSyncWindowDirty(true);
                }}
              />
              {label}
            </label>
          ))}
        </div>
        {syncChoice === "custom" && (
          <input
            type="date"
            max={yesterdayCalendarDate()}
            value={customDate}
            onChange={(event) => {
              setCustomDate(event.target.value);
              setSyncWindowDirty(true);
            }}
            aria-label="首次同步开始日期"
            className="mt-2 rounded-lg border border-border bg-background px-3 py-2 text-[12px] focus-visible:ring-focus"
          />
        )}
      </fieldset>

      <label className="mt-3 block text-[11px] text-muted-foreground">
        同步截止日期（可选）
        <input
          type="date"
          value={syncUntil}
          onChange={(event) => {
            setSyncUntil(event.target.value);
            setSyncUntilDirty(true);
          }}
          className="mt-1 block rounded-lg border border-border bg-background px-3 py-2 text-[12px] text-foreground focus-visible:ring-focus"
        />
      </label>

      <div className="mt-4 grid gap-3 sm:grid-cols-2">
        <label className="text-[11px] text-muted-foreground">
          包含联系人
          <textarea
            aria-label="包含联系人"
            value={includeContacts}
            onChange={(event) => setIncludeContacts(event.target.value)}
            placeholder="alice@example.com, example.com"
            className="mt-1 min-h-16 w-full rounded-lg border border-border bg-background px-3 py-2 text-[12px] text-foreground focus-visible:ring-focus"
          />
        </label>
        <label className="text-[11px] text-muted-foreground">
          排除联系人
          <textarea
            aria-label="排除联系人"
            value={excludeContacts}
            onChange={(event) => setExcludeContacts(event.target.value)}
            placeholder="news@example.com"
            className="mt-1 min-h-16 w-full rounded-lg border border-border bg-background px-3 py-2 text-[12px] text-foreground focus-visible:ring-focus"
          />
        </label>
        <label className="text-[11px] text-muted-foreground">
          包含域名
          <textarea
            aria-label="包含域名"
            value={includeDomains}
            onChange={(event) => setIncludeDomains(event.target.value)}
            placeholder="trusted.example"
            className="mt-1 min-h-16 w-full rounded-lg border border-border bg-background px-3 py-2 text-[12px] text-foreground focus-visible:ring-focus"
          />
        </label>
        <label className="text-[11px] text-muted-foreground">
          排除域名
          <textarea
            aria-label="排除域名"
            value={excludeDomains}
            onChange={(event) => setExcludeDomains(event.target.value)}
            placeholder="bulk.example"
            className="mt-1 min-h-16 w-full rounded-lg border border-border bg-background px-3 py-2 text-[12px] text-foreground focus-visible:ring-focus"
          />
        </label>
      </div>

      <div className="mt-4 grid gap-2 sm:grid-cols-2">
        <label className="flex items-center justify-between rounded-lg border border-border px-3 py-2.5 text-[12px]">
          <span>
            <strong className="font-medium text-foreground">自动分析候选</strong>
            <small className="mt-0.5 block text-[10px] text-muted-foreground">
              只生成草稿，不自动确认
            </small>
          </span>
          <input
            aria-label="自动分析候选"
            type="checkbox"
            role="switch"
            checked={analysisEnabled}
            onChange={(event) => setAnalysisEnabled(event.target.checked)}
            className="h-4 w-4 accent-[#6657A6]"
          />
        </label>
        <label className="flex items-center justify-between rounded-lg border border-border px-3 py-2.5 text-[12px]">
          <span>
            <strong className="font-medium text-foreground">自动同步</strong>
            <small className="mt-0.5 block text-[10px] text-muted-foreground">
              调度器开放后按小时检查
            </small>
          </span>
          <input
            aria-label="自动同步"
            type="checkbox"
            role="switch"
            checked={autoSync}
            onChange={(event) => setAutoSync(event.target.checked)}
            className="h-4 w-4 accent-[var(--color-gold)]"
          />
        </label>
      </div>

      <label className="mt-3 block text-[11px] text-muted-foreground">
        同步间隔
        <select
          aria-label="同步间隔"
          value={syncInterval}
          onChange={(event) => setSyncInterval(Number(event.target.value))}
          className="ml-2 rounded-lg border border-border bg-background px-2 py-1.5 text-[11px] text-foreground"
        >
          <option value={15}>15 分钟</option>
          <option value={60}>1 小时</option>
          <option value={240}>4 小时</option>
          <option value={1440}>每天</option>
        </select>
      </label>

      <div className="mt-4 flex flex-wrap justify-end gap-2">
        {account.status !== "connected" && (
          <p className="mr-auto self-center text-[11px] text-danger">
            重新授权后才能同步或修改读取范围。
          </p>
        )}
        <button
          type="button"
          data-manual-sync
          disabled={busy || hydrating || account.status !== "connected"}
          onClick={onSync}
          className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-2 text-[12px] text-foreground focus-visible:ring-focus disabled:opacity-50"
        >
          <RefreshCw className="h-3.5 w-3.5" /> 立即同步
        </button>
        <button
          type="button"
          data-scope-save
          disabled={busy || hydrating || !dirty || account.status !== "connected"}
          onClick={handleSave}
          className="rounded-lg bg-primary px-3 py-2 text-[12px] font-medium text-primary-foreground focus-visible:ring-focus disabled:opacity-50"
        >
          保存读取范围
        </button>
      </div>
    </section>
  );
}

export function ContinuityConnectionPanel({ orgId }: { orgId: string }) {
  const [providers, setProviders] = useState<ContinuityProvider[]>([]);
  const [accounts, setAccounts] = useState<ContinuityAccount[]>([]);
  const [collections, setCollections] = useState<Record<string, ContinuityCollection[]>>({});
  const [scopes, setScopes] = useState<Record<string, ContinuityScopeSnapshot | null>>({});
  const [profile, setProfile] = useState<ContinuityDeploymentProfile>("saas");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [jobs, setJobs] = useState<ContinuitySyncJob[]>([]);
  const [disconnecting, setDisconnecting] = useState<ContinuityAccount | null>(null);
  const [disconnectPolicy, setDisconnectPolicy] = useState<DisconnectPolicy | null>(null);
  const [disconnectPreview, setDisconnectPreview] = useState<ContinuityDisconnectPreview | null>(
    null,
  );
  const [disconnectPreviewError, setDisconnectPreviewError] = useState(false);

  const refresh = useCallback(async () => {
    setLoading(true);
    const [providerResult, accountResult, capabilityResult] = await Promise.allSettled([
      continuityAPI.listProviders(orgId),
      continuityAPI.listAccounts(orgId),
      sourceAPI.capabilities(orgId),
    ]);
    setProviders(providerResult.status === "fulfilled" ? providerResult.value : []);
    const nextAccounts =
      accountResult.status === "fulfilled" ? microsoftContinuityAccounts(accountResult.value) : [];
    setAccounts(nextAccounts);
    if (capabilityResult.status === "fulfilled") {
      setProfile(deploymentProfileFromCapabilities(capabilityResult.value));
    }
    const nextAccountData = await Promise.all(
      nextAccounts.map(async (account) => {
        const [collectionResult, scopeResult] = await Promise.allSettled([
          continuityAPI.listCollections(orgId, account.id),
          continuityAPI.getScope(orgId, account.id),
        ]);
        return {
          accountId: account.id,
          collections: collectionResult.status === "fulfilled" ? collectionResult.value : [],
          scope: scopeResult.status === "fulfilled" ? scopeResult.value : null,
        };
      }),
    );
    setCollections(
      Object.fromEntries(nextAccountData.map((entry) => [entry.accountId, entry.collections])),
    );
    setScopes(Object.fromEntries(nextAccountData.map((entry) => [entry.accountId, entry.scope])));
    setLoading(false);
  }, [orgId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const jobBatchKey = jobs.map((job) => job.id).join("|");
  const hasActiveJobs = jobs.some((job) => ["queued", "running", "partial"].includes(job.status));
  useEffect(() => {
    if (!jobBatchKey || !hasActiveJobs) return;
    const controller = new AbortController();
    void pollContinuityJobBatch(jobs, {
      load: (jobId) => continuityAPI.getSyncJob(orgId, jobId),
      onUpdate: setJobs,
      signal: controller.signal,
    });
    return () => {
      controller.abort();
    };
    // Status changes are owned by the poller. A changed id set starts a new batch and aborts
    // late responses from the previous batch before they can replace the current result.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobBatchKey, orgId]);

  const microsoftReady = useMemo(
    () =>
      providers.some(
        (provider) =>
          provider.provider === "microsoft_graph" &&
          provider.availability === "available" &&
          provider.configured === true,
      ),
    [providers],
  );

  const authorize = async (channels: ContinuityChannel[]) => {
    if (!microsoftReady) return;
    setBusy(true);
    try {
      const result = await continuityAPI.authorizeMicrosoft(orgId, channels);
      window.location.assign(result.authorization_url);
    } catch {
      toast.error("无法开始 Microsoft 授权");
      setBusy(false);
    }
  };

  const saveScope = async (account: ContinuityAccount, scope: ContinuityScopeUpdate) => {
    setBusy(true);
    try {
      const command = microsoftScopeCommand(scope, scopes[account.id] ?? null);
      const preview = await continuityAPI.updateScope(orgId, account.id, command);
      if (preview.reauthorization_required) {
        toast.error("当前授权不包含所选渠道，请重新授权");
        return;
      }
      if (preview.checkpoint_reset_required) {
        const confirmed = window.confirm(
          `调整范围会重建 ${preview.affected_checkpoint_ids.length} 个同步检查点。确认继续？`,
        );
        if (!confirmed) return;
        await continuityAPI.updateScope(orgId, account.id, {
          ...command,
          confirm_rebuild: true,
        });
      }
      toast.success("读取范围已保存");
      await refresh();
    } catch (error) {
      toast.error(
        error instanceof Error && error.message === "continuity_scope_changed"
          ? "读取范围已在其他页面更新，请检查最新设置"
          : "无法保存读取范围",
      );
    } finally {
      setBusy(false);
    }
  };

  const sync = async (account: ContinuityAccount) => {
    setBusy(true);
    try {
      const result = await continuityAPI.syncAccount(orgId, account.id);
      const jobIds = [...new Set(result.job_ids.length > 0 ? result.job_ids : [result.job_id])];
      setJobs(jobIds.map((id) => ({ id, status: "queued" })));
      toast.success("同步任务已进入队列");
    } catch {
      toast.error("无法创建同步任务");
    } finally {
      setBusy(false);
    }
  };

  const previewDisconnect = async (account: ContinuityAccount) => {
    setDisconnecting(account);
    setDisconnectPolicy(null);
    setDisconnectPreview(null);
    setDisconnectPreviewError(false);
    try {
      setDisconnectPreview(await continuityAPI.disconnectPreview(orgId, account.id));
    } catch {
      setDisconnectPreviewError(true);
    }
  };

  const confirmDisconnect = async () => {
    if (!disconnecting || !disconnectPreview || !disconnectPolicy) return;
    setBusy(true);
    try {
      const result = await continuityAPI.disconnect(orgId, disconnecting.id, disconnectPolicy);
      setDisconnecting(null);
      if (result.cleanup_status === "failed") {
        toast.warning("连接已断开，但部分本地清理尚未完成");
      } else {
        toast.success("连接已断开");
      }
      await refresh();
    } catch {
      toast.error("无法断开连接");
    } finally {
      setBusy(false);
    }
  };

  const retryDisconnectCleanup = async (account: ContinuityAccount) => {
    if (!account.disconnect_policy) return;
    setBusy(true);
    try {
      const result = await continuityAPI.disconnect(orgId, account.id, account.disconnect_policy);
      if (result.cleanup_status === "completed") {
        toast.success("本地清理已完成");
      } else {
        toast.warning("本地连接已断开，清理仍未完成");
      }
      await refresh();
    } catch {
      toast.error("无法继续清理");
    } finally {
      setBusy(false);
    }
  };

  if (loading) {
    return (
      <div className="flex items-center gap-2 rounded-xl border border-border p-5 text-[12px] text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin text-gold motion-reduce:animate-none" />{" "}
        正在确认可用信息源
      </div>
    );
  }

  return (
    <div className="space-y-5">
      <ContinuityProviderChoices
        providers={providers}
        deploymentProfile={profile}
        onConnect={authorize}
        busy={busy}
      />

      {accounts.length > 0 && (
        <section className="space-y-3" aria-labelledby="connected-accounts-heading">
          <div className="flex items-center justify-between">
            <div>
              <p className="font-mono text-[10px] uppercase tracking-[0.18em] text-muted-foreground">
                Your sources
              </p>
              <h3
                id="connected-accounts-heading"
                className="mt-1 text-[15px] font-semibold text-foreground"
              >
                已连接账号
              </h3>
            </div>
          </div>
          {accounts.map((account) => (
            <div key={account.id} className="space-y-2">
              <ContinuityScopeEditor
                account={account}
                collections={collections[account.id] || []}
                scope={scopes[account.id] || null}
                hydrating={loading}
                onSave={(scope) => saveScope(account, scope)}
                onSync={() => sync(account)}
                onReauthorize={() => authorize(microsoftContinuityChannels(account.channels))}
                busy={busy}
              />
              <ContinuityDisconnectLifecycleStatus
                account={account}
                busy={busy}
                onRetry={() => retryDisconnectCleanup(account)}
              />
              <div className="flex justify-end">
                {account.status !== "disconnected" && (
                  <button
                    type="button"
                    onClick={() => previewDisconnect(account)}
                    className="inline-flex items-center gap-1.5 text-[11px] text-muted-foreground hover:text-danger focus-visible:ring-focus"
                  >
                    <Unplug className="h-3.5 w-3.5" /> 预览断开影响
                  </button>
                )}
              </div>
            </div>
          ))}
        </section>
      )}

      {jobs.length > 0 && <ContinuityJobBatchStatus jobs={jobs} />}

      {disconnecting && (
        <ContinuityDisconnectDialog
          account={disconnecting}
          preview={disconnectPreview}
          previewError={disconnectPreviewError}
          policy={disconnectPolicy}
          busy={busy}
          onPolicyChange={setDisconnectPolicy}
          onCancel={() => setDisconnecting(null)}
          onConfirm={confirmDisconnect}
        />
      )}
    </div>
  );
}
