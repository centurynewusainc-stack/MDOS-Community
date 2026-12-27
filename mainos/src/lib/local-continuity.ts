import type {
  ContinuityScopeUpdate,
  ContinuitySyncJob,
  LocalChannelStatus,
  LocalContinuityChannel,
  LocalPermissionState,
  LocalSourceKind,
} from "./api/client";

export type LocalDeploymentProfile = "saas" | "desktop" | "development" | "private";
export type LocalInitialSyncChoice = "30" | "90" | "365" | "custom";
export type LocalFlowState = "waiting" | "active" | "complete" | "blocked";

export interface LocalMacSourceDefinition {
  kind: LocalSourceKind;
  channel: LocalContinuityChannel;
  label: string;
  description: string;
}

export const LOCAL_MAC_SOURCES: readonly LocalMacSourceDefinition[] = [
  {
    kind: "apple_mail",
    channel: "email",
    label: "Apple Mail",
    description: "读取已配置邮箱中你选择的邮箱与文件夹。",
  },
  {
    kind: "macos_calendar",
    channel: "calendar",
    label: "macOS 日历",
    description: "读取你选择的日历和限定时间内的事件。",
  },
  {
    kind: "macos_reminder",
    channel: "reminder",
    label: "macOS 提醒事项",
    description: "读取你选择的列表；完成状态只作为来源事实。",
  },
] as const;

export function shouldShowLocalMacSources(
  enabled: boolean,
  profile: LocalDeploymentProfile | null,
): boolean {
  return enabled && (profile === "desktop" || profile === "development");
}

function calendarDate(value: Date): string {
  return value.toISOString().slice(0, 10);
}

export function localInitialSyncSince(
  choice: LocalInitialSyncChoice,
  customDate: string,
  now = new Date(),
): string {
  if (choice === "custom") {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(customDate)) throw new Error("custom_date_required");
    const parsed = new Date(`${customDate}T00:00:00.000Z`);
    if (Number.isNaN(parsed.getTime()) || calendarDate(parsed) !== customDate)
      throw new Error("valid_date_required");
    if (customDate >= calendarDate(now)) throw new Error("past_date_required");
    return parsed.toISOString();
  }
  const result = new Date(now);
  result.setUTCDate(result.getUTCDate() - Number(choice));
  return result.toISOString();
}

export function resolveLocalInitialSyncSince({
  persisted,
  dirty,
  choice,
  customDate,
  now = new Date(),
}: {
  persisted: string | null;
  dirty: boolean;
  choice: LocalInitialSyncChoice;
  customDate: string;
  now?: Date;
}): string {
  if (!dirty && persisted) return persisted;
  return localInitialSyncSince(choice, customDate, now);
}

export function localPersistedRangeState(
  persisted: string | null,
  now = new Date(),
): { choice: LocalInitialSyncChoice; customDate: string } {
  if (!persisted || Number.isNaN(new Date(persisted).getTime())) {
    return { choice: "90", customDate: "" };
  }
  const persistedDate = persisted.slice(0, 10);
  for (const days of [30, 90, 365] as const) {
    const candidate = new Date(now);
    candidate.setUTCDate(candidate.getUTCDate() - days);
    if (candidate.toISOString().slice(0, 10) === persistedDate) {
      return { choice: String(days) as LocalInitialSyncChoice, customDate: "" };
    }
  }
  return { choice: "custom", customDate: persistedDate };
}

export function mergeLocalSyncJobs(
  current: ContinuitySyncJob[],
  incoming: ContinuitySyncJob[],
): ContinuitySyncJob[] {
  const byId = new Map<string, ContinuitySyncJob>();
  for (const job of [...current, ...incoming]) {
    byId.set(job.id, { ...byId.get(job.id), ...job });
  }
  return [...byId.values()];
}

const localJobStatusPrecedence: Record<ContinuitySyncJob["status"], number> = {
  failed: 6,
  partial: 5,
  running: 4,
  queued: 3,
  cancelled: 2,
  succeeded: 1,
};

export interface LocalJobAggregate {
  status: ContinuitySyncJob["status"];
  failedCount: number | null;
  startedAt: string | null;
  completedAt: string | null;
  jobIds: string[];
  hasActive: boolean;
}

export interface LocalTrackedSyncJob extends ContinuitySyncJob {
  local_batch_id: string;
}

export function replaceLocalTriggerBatch(
  current: LocalTrackedSyncJob[],
  incoming: LocalTrackedSyncJob[],
  channels: LocalContinuityChannel[],
): LocalTrackedSyncJob[] {
  const retained = current.filter(
    (job) =>
      !channels.includes(job.source_kind as LocalContinuityChannel) ||
      ["queued", "running", "partial"].includes(job.status),
  );
  return mergeLocalSyncJobs(retained, incoming) as LocalTrackedSyncJob[];
}

export function localJobAggregateForSource(
  jobs: ContinuitySyncJob[],
  sourceKind: LocalSourceKind,
): LocalJobAggregate | undefined {
  const channel = LOCAL_MAC_SOURCES.find((source) => source.kind === sourceKind)?.channel;
  const matching = jobs.filter((job) => job.source_kind === channel);
  if (matching.length === 0) return undefined;
  const status = matching.reduce(
    (highest, job) =>
      localJobStatusPrecedence[job.status] > localJobStatusPrecedence[highest]
        ? job.status
        : highest,
    matching[0]!.status,
  );
  const failureCounts = matching.flatMap((job) =>
    job.failed_count === undefined ? [] : [job.failed_count],
  );
  const latest = (values: (string | null | undefined)[]) =>
    values
      .filter((value): value is string => Boolean(value))
      .sort()
      .at(-1) ?? null;
  return {
    status,
    failedCount:
      failureCounts.length > 0 ? failureCounts.reduce((total, count) => total + count, 0) : null,
    startedAt: latest(matching.map((job) => job.started_at)),
    completedAt: latest(matching.map((job) => job.completed_at)),
    jobIds: matching.map((job) => job.id),
    hasActive: matching.some((job) => ["queued", "running", "partial"].includes(job.status)),
  };
}

export function localPollRetryDelay(attempt: number): number {
  return Math.min(1500 * 2 ** Math.max(0, attempt), 15000);
}

export function localJobForSource(
  jobs: ContinuitySyncJob[],
  sourceKind: LocalSourceKind,
): ContinuitySyncJob | undefined {
  const channel = LOCAL_MAC_SOURCES.find((source) => source.kind === sourceKind)?.channel;
  for (let index = jobs.length - 1; index >= 0; index -= 1) {
    if (jobs[index]?.source_kind === channel) return jobs[index];
  }
  return undefined;
}

export interface LocalFlowStep {
  id: "permission" | "scope" | "preview" | "sync";
  label: string;
  state: LocalFlowState;
}

export function localSourceFlow({
  permission,
  selectedCollectionCount,
  previewed,
  jobStatus,
}: {
  permission: LocalPermissionState | null;
  selectedCollectionCount: number;
  previewed: boolean;
  jobStatus: ContinuitySyncJob["status"] | null;
}): LocalFlowStep[] {
  const permissionComplete = permission === "authorized";
  const scopeComplete = selectedCollectionCount > 0;
  const previewComplete = previewed && scopeComplete;
  const syncState: LocalFlowState =
    jobStatus === "queued" || jobStatus === "running"
      ? "active"
      : jobStatus === "succeeded" || jobStatus === "partial"
        ? "complete"
        : jobStatus === "failed" || jobStatus === "cancelled"
          ? "blocked"
          : previewComplete
            ? "active"
            : "waiting";
  return [
    {
      id: "permission",
      label: "权限",
      state: permissionComplete ? "complete" : permission === "denied" ? "blocked" : "active",
    },
    {
      id: "scope",
      label: "范围",
      state: scopeComplete ? "complete" : permissionComplete ? "active" : "waiting",
    },
    {
      id: "preview",
      label: "预览",
      state: previewComplete ? "complete" : scopeComplete ? "active" : "waiting",
    },
    { id: "sync", label: "同步", state: syncState },
  ];
}

export type LocalCollectionSelection = Record<LocalContinuityChannel, string[]>;

export function buildLocalScopeUpdate({
  scopeVersion,
  selected,
  initialSyncSince,
  autoSync,
}: {
  scopeVersion: string;
  selected: LocalCollectionSelection;
  initialSyncSince: string;
  autoSync: boolean;
}): ContinuityScopeUpdate {
  return {
    expected_scope_version: scopeVersion,
    email_collection_ids: selected.email,
    calendar_collection_ids: selected.calendar,
    reminder_collection_ids: selected.reminder,
    initial_sync_since: initialSyncSince,
    analysis_enabled: false,
    auto_sync: autoSync,
    sync_interval_minutes: 60,
  };
}

export interface LocalSourceJobSummary {
  status: ContinuitySyncJob["status"] | null;
  recordCount: number | null;
  failedCount: number | null;
  lastSyncedAt: string | null;
}

export function localSourceJobSummary(
  channelStatus: LocalChannelStatus | undefined,
  aggregate?: LocalJobAggregate,
): LocalSourceJobSummary {
  if (aggregate) {
    return {
      status: aggregate.status,
      recordCount: channelStatus?.record_count ?? null,
      failedCount: aggregate.failedCount,
      lastSyncedAt:
        aggregate.completedAt ?? aggregate.startedAt ?? channelStatus?.last_sync_at ?? null,
    };
  }
  if (!channelStatus) {
    return { status: null, recordCount: null, failedCount: null, lastSyncedAt: null };
  }
  return {
    status: channelStatus.latest_job?.status ?? null,
    recordCount: channelStatus.record_count,
    failedCount: channelStatus.latest_job?.failed_count ?? null,
    lastSyncedAt: channelStatus.last_sync_at,
  };
}

// Completion in Reminders remains external evidence. Only a separate, explicit
// MDOS action command may change an internal DailyAction.
export function reminderMayCompleteInternalAction(_reminder: { is_completed: boolean }): false {
  return false;
}
