import { createFileRoute, Link } from "@tanstack/react-router";
import { documentNavigation } from "@/lib/document-navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import {
  AlertTriangle,
  CalendarClock,
  Check,
  CheckCircle2,
  ChevronRight,
  CircleDot,
  FileText,
  Pencil,
  RefreshCw,
  Scale,
  ShieldCheck,
  Sparkles,
  TimerReset,
  X,
} from "lucide-react";

import {
  dailyActionAPI,
  docAPI,
  orgAPI,
  projectAPI,
  workSecretaryAPI,
  type ActionStats,
  type DailyAction,
  type DailyBriefing,
  type DismissalCategory,
  type TaskDraftInput,
  type WorkSecretaryAction,
  type WorkSecretaryPreparation,
} from "@/lib/api/client";
import { groupSecretaryActions, secretaryEmptyState } from "@/lib/work-secretary";
import {
  presentWorkSecretaryPreparation,
  presentWorkSecretaryPreparationFailure,
} from "@/lib/work-secretary-preparation";
import { actionEvidenceState, dismissalOptions, scoreReasonLines } from "@/lib/daily-actions";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useAICapability } from "@/lib/ai-capabilities-provider";
import { WorkspacePageShell } from "@/components/os/WorkspacePageShell";
import { SourcePipelineSummary } from "@/components/daily/SourcePipelineSummary";
import { SecretaryOverview } from "@/components/daily/SecretaryOverview";
import { DailyBriefingCard } from "@/components/daily/DailyBriefingCard";
import { ActionGroup } from "@/components/daily/ActionGroup";
import { TaskDraftDialog } from "@/components/daily/TaskDraftDialog";
import { ResearchActionPlan } from "@/components/daily/ResearchActionPlan";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";

export const Route = createFileRoute("/daily")({ component: DailyDashboard });

function DailyDashboard() {
  const { org, user } = useAuth();
  const { capability, status: capabilityStatus } = useAICapability();
  const orgId = org?.id ?? "";
  const queryClient = useQueryClient();
  const todayKey = ["daily-today", orgId];
  const [taskDraftAction, setTaskDraftAction] = useState<WorkSecretaryAction | null>(null);
  const [preparationId, setPreparationId] = useState<string | null>(null);

  const today = useQuery({
    queryKey: todayKey,
    queryFn: () => workSecretaryAPI.dashboard(orgId),
    enabled: Boolean(orgId),
    refetchInterval: 60000,
  });
  const overview = useQuery({
    queryKey: ["secretary-overview", orgId],
    queryFn: () => workSecretaryAPI.overview(orgId),
    enabled: Boolean(orgId),
    refetchInterval: 60000,
  });
  const history = useQuery({
    queryKey: ["daily-history", orgId],
    queryFn: () => dailyActionAPI.history(orgId, 14),
    enabled: Boolean(orgId),
  });
  const stats = useQuery({
    queryKey: ["daily-stats", orgId],
    queryFn: () => dailyActionAPI.stats(orgId, 30),
    enabled: Boolean(orgId),
  });
  const projects = useQuery({
    queryKey: ["projects", orgId],
    queryFn: () => projectAPI.list(orgId),
    enabled: Boolean(orgId),
  });
  const members = useQuery({
    queryKey: ["organization-members", orgId],
    queryFn: () => orgAPI.members(orgId),
    enabled: Boolean(orgId),
  });

  const refreshServerTruth = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: todayKey }),
      queryClient.invalidateQueries({ queryKey: ["daily-history", orgId] }),
      queryClient.invalidateQueries({ queryKey: ["daily-stats", orgId] }),
      queryClient.invalidateQueries({ queryKey: ["secretary-overview", orgId] }),
    ]);
  };
  const preparationStatus = useQuery({
    queryKey: ["work-secretary-preparation", orgId, preparationId],
    queryFn: async () => {
      const result = await workSecretaryAPI.preparationStatus(orgId, preparationId!);
      await queryClient.invalidateQueries({ queryKey: todayKey });
      return result;
    },
    enabled: Boolean(orgId && preparationId),
    refetchInterval: (query) => {
      const stage = query.state.data?.stage;
      return stage === "indexing" || stage === "analysis" ? 1500 : false;
    },
  });
  const mutationOptions = {
    onSuccess: refreshServerTruth,
    onError: (error: Error) => toast.error(error.message || "操作未完成"),
  };
  const generate = useMutation({
    mutationFn: () => workSecretaryAPI.generate(orgId),
    onSuccess: async (data) => {
      queryClient.setQueryData(todayKey, data.dashboard);
      await refreshServerTruth();
      toast.success(data.reused ? "当前证据没有变化，已复用今日结果" : "已按当前证据生成今日行动");
    },
    onError: mutationOptions.onError,
  });
  const prepare = useMutation({
    mutationFn: () => workSecretaryAPI.prepare(orgId),
    onSuccess: async (data) => {
      setPreparationId(data.preparation_id);
      await refreshServerTruth();
      const presentation = presentWorkSecretaryPreparation(data);
      if (data.stage === "failed") toast.error(presentation.title);
      else if (data.stage === "ready") toast.success(presentation.title);
      else toast.info(presentation.title);
    },
    onError: mutationOptions.onError,
  });
  const retryPreparation = useMutation({
    mutationFn: async ({
      documentId,
      stage,
    }: {
      documentId: string;
      stage: "indexing" | "analysis";
    }) => {
      if (stage === "indexing") await docAPI.retryProcessing(orgId, documentId);
      else await docAPI.retryAnalysis(orgId, documentId);
    },
    onSuccess: async () => {
      await Promise.all([preparationStatus.refetch(), refreshServerTruth()]);
      toast.success("已重新提交处理任务");
    },
    onError: mutationOptions.onError,
  });
  const taskDraft = useMutation({
    mutationFn: ({ actionId, input }: { actionId: string; input: TaskDraftInput }) =>
      workSecretaryAPI.createTaskDraft(orgId, actionId, input),
    onSuccess: async (task) => {
      setTaskDraftAction(null);
      await refreshServerTruth();
      toast.success(`已创建站内任务草稿：${task.title}`);
    },
    onError: mutationOptions.onError,
  });
  const complete = useMutation({
    mutationFn: (actionId: string) => dailyActionAPI.complete(orgId, actionId),
    ...mutationOptions,
  });
  const dismiss = useMutation({
    mutationFn: ({
      actionId,
      category,
      feedback,
    }: {
      actionId: string;
      category: DismissalCategory;
      feedback?: string;
    }) => dailyActionAPI.dismiss(orgId, actionId, category, feedback),
    ...mutationOptions,
  });
  const postpone = useMutation({
    mutationFn: ({ actionId, until }: { actionId: string; until: string }) =>
      dailyActionAPI.postpone(orgId, actionId, new Date(until).toISOString()),
    ...mutationOptions,
  });
  const edit = useMutation({
    mutationFn: ({
      actionId,
      changes,
    }: {
      actionId: string;
      changes: { title?: string | null; description?: string | null; deadline?: string | null };
    }) => dailyActionAPI.edit(orgId, actionId, changes),
    ...mutationOptions,
  });

  const busy =
    taskDraft.isPending ||
    complete.isPending ||
    dismiss.isPending ||
    postpone.isPending ||
    edit.isPending;
  const actions = today.data?.actions ?? [];
  const preparationState = preparationStatus.data ?? prepare.data;
  const groupedActions = groupSecretaryActions(actions);
  const emptyState = today.data ? secretaryEmptyState(today.data) : null;
  const sections = [
    ["top_priorities", "今日优先事项"],
    ["decisions", "需要判断"],
    ["commitments", "承诺与截止"],
    ["waiting_replies", "等待回复"],
    ["stalled_projects", "待跟进工作"],
    ["risks", "风险"],
    ["opportunities", "机会"],
    ["meeting_preparation", "会前准备"],
    ["information_changes", "信息变化"],
  ] as const;

  return (
    <WorkspacePageShell>
      <div className="flex min-h-full flex-col">
        <header className="border-b border-border bg-card px-8 py-5">
          <div className="mx-auto flex w-full max-w-[1240px] flex-wrap items-start justify-between gap-4">
            <div>
              <div className="inline-flex items-center gap-2 rounded-full border border-border bg-surface px-2.5 py-1 text-[11px] text-muted-foreground">
                <CircleDot className="h-3.5 w-3.5 text-success" /> 证据驱动 · 站内执行
              </div>
              <h1 className="mt-3 font-display text-[28px] leading-tight tracking-tight text-foreground">
                每日工作小秘书
              </h1>
              <p className="mt-1 max-w-2xl text-[13px] leading-5 text-muted-foreground">
                汇总已授权的文档、邮件、日历与提醒事项；建议必须可回溯，确认后只创建站内任务草稿。
              </p>
            </div>
            <div className="flex items-center gap-2">
              <Button
                variant="outline"
                onClick={() => prepare.mutate()}
                disabled={!orgId || prepare.isPending}
              >
                {prepare.isPending ? (
                  <RefreshCw className="mr-2 h-4 w-4 animate-spin" />
                ) : (
                  <ShieldCheck className="mr-2 h-4 w-4" />
                )}
                准备工作秘书
              </Button>
              <Button
                variant="outline"
                onClick={() => refreshServerTruth()}
                disabled={today.isFetching}
              >
                <RefreshCw className={`mr-2 h-4 w-4 ${today.isFetching ? "animate-spin" : ""}`} />
                刷新状态
              </Button>
              <Button onClick={() => generate.mutate()} disabled={!orgId || generate.isPending}>
                {generate.isPending ? (
                  <RefreshCw className="mr-2 h-4 w-4 animate-spin" />
                ) : (
                  <Sparkles className="mr-2 h-4 w-4" />
                )}
                生成今日建议
              </Button>
            </div>
          </div>
        </header>

        <div className="mx-auto max-w-[1240px] space-y-5 px-8 py-6">
          {preparationState && (
            <PreparationStatusCard
              preparation={preparationState}
              retrying={retryPreparation.isPending}
              onRetry={(documentId, stage) => retryPreparation.mutate({ documentId, stage })}
            />
          )}
          {today.data?.source_health && <SourcePipelineSummary status={today.data.source_health} />}
          <DailyBriefingCard briefing={today.data?.briefing ?? null} />
          <OperatingStrip stats={stats.data} briefing={today.data?.briefing ?? null} />
          {overview.isError && (
            <Card className="border-destructive/30">
              <CardContent className="flex items-center justify-between gap-3 p-4 text-sm">
                <span>跟进工作台暂时未能读取，请重试；这不代表没有待办事项。</span>
                <Button variant="outline" size="sm" onClick={() => void overview.refetch()}>
                  重新读取
                </Button>
              </CardContent>
            </Card>
          )}
          {overview.isLoading && <Skeleton className="h-40 rounded-xl" />}
          {overview.data && (
            <SecretaryOverview
              data={overview.data}
              onComplete={(id) => complete.mutate(id)}
              completing={complete.isPending}
            />
          )}

          <ResearchActionPlan
            orgId={orgId}
            userId={user?.id ?? ""}
            projects={projects.data ?? []}
            capability={capability}
            capabilityStatus={capabilityStatus}
            busy={busy}
          />

          <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_290px]">
            <div className="space-y-6">
              {today.isLoading ? (
                [0, 1, 2].map((item) => <Skeleton key={item} className="h-52 rounded-xl" />)
              ) : actions.length === 0 && emptyState ? (
                <EmptyState
                  state={emptyState}
                  onGenerate={() => generate.mutate()}
                  busy={generate.isPending}
                />
              ) : (
                sections.map(([group, label]) => (
                  <ActionGroup key={group} title={label} count={groupedActions[group].length}>
                    {groupedActions[group].map((action) => (
                      <EvidenceActionCard
                        key={action.id}
                        action={action}
                        rank={actions.findIndex((item) => item.id === action.id) + 1}
                        busy={busy}
                        onAccept={() => setTaskDraftAction(action)}
                        onComplete={() => complete.mutate(action.id)}
                        onDismiss={(category, feedback) =>
                          dismiss.mutate({ actionId: action.id, category, feedback })
                        }
                        onPostpone={(until) => postpone.mutate({ actionId: action.id, until })}
                        onEdit={(changes) => edit.mutate({ actionId: action.id, changes })}
                      />
                    ))}
                  </ActionGroup>
                ))
              )}
            </div>

            <aside className="space-y-3">
              <div className="px-1">
                <h2 className="text-[15px] font-semibold">近 14 天操作</h2>
              </div>
              <Card>
                <CardContent className="divide-y p-0">
                  {(history.data?.items ?? []).length === 0 ? (
                    <p className="px-4 py-8 text-center text-sm text-muted-foreground">
                      暂无操作记录
                    </p>
                  ) : (
                    (history.data?.items ?? [])
                      .slice(0, 20)
                      .map((action) => <HistoryRow key={action.id} action={action} />)
                  )}
                </CardContent>
              </Card>
            </aside>
          </div>

          <TaskDraftDialog
            action={taskDraftAction}
            projects={projects.data ?? []}
            members={members.data ?? []}
            open={Boolean(taskDraftAction)}
            busy={taskDraft.isPending}
            onOpenChange={(open) => !open && setTaskDraftAction(null)}
            onSubmit={(input) =>
              taskDraftAction && taskDraft.mutate({ actionId: taskDraftAction.id, input })
            }
          />
        </div>
      </div>
    </WorkspacePageShell>
  );
}

function PreparationStatusCard({
  preparation,
  retrying,
  onRetry,
}: {
  preparation: WorkSecretaryPreparation;
  retrying: boolean;
  onRetry: (documentId: string, stage: "indexing" | "analysis") => void;
}) {
  const presentation = presentWorkSecretaryPreparation(preparation);
  const toneClass = {
    progress: "border-cyan-200 bg-cyan-50/70",
    warning: "border-amber-200 bg-amber-50/70",
    success: "border-emerald-200 bg-emerald-50/70",
    danger: "border-red-200 bg-red-50/70",
  }[presentation.tone];

  return (
    <Card className={toneClass}>
      <CardContent className="space-y-3 p-4">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <div className="text-sm font-semibold">{presentation.title}</div>
            <p className="mt-1 text-xs leading-5 text-muted-foreground">{presentation.detail}</p>
          </div>
          {presentation.actionTarget && presentation.actionLabel && (
            <InternalActionButton
              target={presentation.actionTarget}
              label={presentation.actionLabel}
              size="sm"
            />
          )}
        </div>
        {preparation.failures.length > 0 && (
          <div className="divide-y rounded-lg border bg-card/80">
            {preparation.failures.map((failure) => {
              const failurePresentation = presentWorkSecretaryPreparationFailure(failure);
              return (
                <div
                  key={`${failure.document_id}:${failure.stage}`}
                  className="flex flex-wrap items-center justify-between gap-3 px-3 py-2.5"
                >
                  <div className="min-w-0">
                    <div className="truncate text-xs font-medium">{failure.document_title}</div>
                    <div className="mt-0.5 text-[11px] text-muted-foreground">
                      {failure.stage === "indexing" ? "文档索引" : "AI 分析"} ·{" "}
                      {failurePresentation.detail}
                    </div>
                  </div>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={!failurePresentation.canRetry || retrying}
                    onClick={() => onRetry(failure.document_id, failure.stage)}
                  >
                    {failurePresentation.actionLabel}
                  </Button>
                </div>
              );
            })}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function InternalActionButton({
  target,
  label,
  size,
  className,
}: {
  target: "/memories" | "/knowledge" | "/settings?section=api";
  label: string;
  size?: "sm";
  className?: string;
}) {
  if (target === "/settings?section=api") {
    return (
      <Button asChild size={size} variant="outline" className={className}>
        <Link to="/settings" search={{ section: "api" }}>
          {label}
        </Link>
      </Button>
    );
  }
  return (
    <Button asChild size={size} variant="outline" className={className}>
      <Link to={target}>{label}</Link>
    </Button>
  );
}

function OperatingStrip({
  stats,
  briefing,
}: {
  stats?: ActionStats;
  briefing: DailyBriefing | null;
}) {
  const items = [
    ["接受率", stats ? `${stats.acceptance_rate}%` : "—"],
    ["完成率", stats ? `${stats.completion_rate}%` : "—"],
    ["待判断", String(briefing?.stats?.total_actions ?? 0)],
    ["风险项", String(briefing?.stats?.risk_count ?? 0)],
  ];
  return (
    <Card>
      <CardContent className="grid grid-cols-2 gap-y-3 p-4 sm:grid-cols-4">
        {items.map(([label, value]) => (
          <div
            key={label}
            className="border-border sm:border-l sm:pl-4 sm:first:border-l-0 sm:first:pl-0"
          >
            <div className="text-[10px] text-muted-foreground">{label}</div>
            <div className="mt-0.5 text-lg font-semibold tabular-nums">{value}</div>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}

function EmptyState({
  state,
  onGenerate,
  busy,
}: {
  state: ReturnType<typeof secretaryEmptyState>;
  onGenerate: () => void;
  busy: boolean;
}) {
  return (
    <Card className="border-dashed">
      <CardContent className="flex min-h-64 flex-col items-center justify-center px-6 text-center">
        <ShieldCheck className="mb-4 h-10 w-10 text-cyan-700" />
        <h3 className="font-semibold">{state.title}</h3>
        <p className="mt-2 max-w-md text-sm leading-6 text-muted-foreground">{state.detail}</p>
        {state.actionTarget ? (
          <InternalActionButton
            target={state.actionTarget}
            label={state.actionLabel}
            className="mt-5"
          />
        ) : (
          <Button onClick={onGenerate} disabled={busy} className="mt-5">
            {state.actionLabel}
          </Button>
        )}
      </CardContent>
    </Card>
  );
}

type EditorMode = "none" | "edit" | "dismiss" | "postpone";

export function EvidenceActionCard({
  action,
  rank,
  busy,
  onAccept,
  onComplete,
  onDismiss,
  onPostpone,
  onEdit,
}: {
  action: DailyAction;
  rank: number;
  busy: boolean;
  onAccept: () => void;
  onComplete: () => void;
  onDismiss: (category: DismissalCategory, feedback?: string) => void;
  onPostpone: (until: string) => void;
  onEdit: (changes: { title?: string; description?: string; deadline?: string | null }) => void;
}) {
  const [mode, setMode] = useState<EditorMode>("none");
  const [title, setTitle] = useState(action.title);
  const [description, setDescription] = useState(action.description ?? "");
  const [dismissal, setDismissal] = useState<DismissalCategory>("wrong_priority");
  const [feedback, setFeedback] = useState("");
  const [postponeUntil, setPostponeUntil] = useState("");
  const evidenceState = actionEvidenceState(action);
  const reasons = scoreReasonLines(action.score_explanation);
  const actionable = action.can_execute && ["pending", "accepted"].includes(action.status);
  const judgment = Boolean(action.uncertainty_reason);

  return (
    <Card className={`overflow-hidden ${judgment ? "border-amber-300 dark:border-amber-800" : ""}`}>
      <div className="grid md:grid-cols-[112px_minmax(0,1fr)]">
        <div
          className={`border-b px-4 py-4 md:border-b-0 md:border-r ${judgment ? "bg-amber-50 dark:bg-amber-950/20" : "bg-slate-50 dark:bg-slate-900/40"}`}
        >
          <div className="font-mono text-[10px] uppercase tracking-[0.16em] text-muted-foreground">
            Priority
          </div>
          <div className="mt-1 text-3xl font-semibold tabular-nums">
            {String(rank).padStart(2, "0")}
          </div>
          <div className="mt-4 font-mono text-[10px] uppercase tracking-[0.16em] text-muted-foreground">
            Score
          </div>
          <div className="mt-1 text-xl font-semibold tabular-nums">{action.final_score}</div>
        </div>

        <CardContent className="p-5">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant={judgment ? "secondary" : "outline"}>
              {judgment ? (
                <Scale className="mr-1 h-3 w-3" />
              ) : (
                <ShieldCheck className="mr-1 h-3 w-3" />
              )}
              {evidenceState.label}
            </Badge>
            <Badge variant="outline">{actionTypeLabel(action.action_type)}</Badge>
            {action.user_edited && <Badge variant="outline">已由你修改</Badge>}
            {action.deadline && (
              <Badge variant="outline">
                <CalendarClock className="mr-1 h-3 w-3" />
                {formatDeadline(action.deadline)}
              </Badge>
            )}
          </div>

          <h3 className="mt-3 text-base font-semibold leading-6">{action.title}</h3>
          {action.description && (
            <p className="mt-1 text-sm leading-6 text-muted-foreground">{action.description}</p>
          )}

          {judgment && (
            <div className="mt-4 flex gap-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-3 text-sm text-amber-950 dark:border-amber-900 dark:bg-amber-950/30 dark:text-amber-100">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
              <div>
                <strong>需要你判断。</strong> 系统保留了冲突双方，没有自动选择哪一方为真。
              </div>
            </div>
          )}

          {action.evidence.length > 0 && (
            <div className="mt-4 space-y-2">
              {action.evidence.map((evidence) => (
                <Link
                  key={evidence.memory_evidence_id}
                  {...documentNavigation(evidence.document_id)}
                  className="group flex gap-3 rounded-lg border bg-background px-3 py-3 transition-colors hover:border-cyan-500/60 hover:bg-cyan-50/40 dark:hover:bg-cyan-950/20"
                >
                  <FileText className="mt-0.5 h-4 w-4 shrink-0 text-cyan-700" />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-3 text-xs font-medium">
                      <span className="truncate">{evidence.document_title}</span>
                      <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground transition-transform group-hover:translate-x-0.5" />
                    </div>
                    <blockquote className="mt-1 line-clamp-2 text-xs leading-5 text-muted-foreground">
                      “{evidence.source_quote}”
                    </blockquote>
                  </div>
                </Link>
              ))}
            </div>
          )}

          {reasons.length > 0 && (
            <details className="mt-4 rounded-lg bg-muted/40 px-3 py-2 text-xs">
              <summary className="cursor-pointer font-medium">为什么排在这里</summary>
              <ul className="mt-2 space-y-1.5 text-muted-foreground">
                {reasons.map((reason) => (
                  <li key={reason}>• {reason}</li>
                ))}
              </ul>
            </details>
          )}

          {action.user_edited && action.original_title && (
            <details className="mt-3 text-xs text-muted-foreground">
              <summary className="cursor-pointer">查看系统原建议</summary>
              <div className="mt-2 rounded-md border border-dashed p-3">
                <p className="font-medium text-foreground">{action.original_title}</p>
                {action.original_description && (
                  <p className="mt-1">{action.original_description}</p>
                )}
              </div>
            </details>
          )}

          {mode === "edit" && (
            <InlineEditor
              onClose={() => setMode("none")}
              onSave={() => {
                onEdit({ title, description });
                setMode("none");
              }}
            >
              <Input
                value={title}
                onChange={(event) => setTitle(event.target.value)}
                aria-label="行动标题"
              />
              <Textarea
                value={description}
                onChange={(event) => setDescription(event.target.value)}
                aria-label="行动说明"
              />
            </InlineEditor>
          )}
          {mode === "dismiss" && (
            <InlineEditor
              onClose={() => setMode("none")}
              onSave={() => {
                onDismiss(dismissal, feedback || undefined);
                setMode("none");
              }}
            >
              <Select
                value={dismissal}
                onValueChange={(value) => setDismissal(value as DismissalCategory)}
              >
                <SelectTrigger aria-label="忽略原因">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {dismissalOptions.map((item) => (
                    <SelectItem key={item.value} value={item.value}>
                      {item.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <Textarea
                value={feedback}
                onChange={(event) => setFeedback(event.target.value)}
                placeholder="补充说明（可选）"
              />
            </InlineEditor>
          )}
          {mode === "postpone" && (
            <InlineEditor
              onClose={() => setMode("none")}
              onSave={() => {
                if (!postponeUntil) return;
                onPostpone(postponeUntil);
                setMode("none");
              }}
            >
              <Input
                type="datetime-local"
                value={postponeUntil}
                onChange={(event) => setPostponeUntil(event.target.value)}
                aria-label="延后到"
              />
            </InlineEditor>
          )}

          <div className="mt-4 flex flex-wrap items-center gap-2 border-t pt-4">
            {actionable ? (
              <>
                {action.status === "pending" && (
                  <Button size="sm" onClick={onAccept} disabled={busy}>
                    <Check className="mr-1 h-3.5 w-3.5" />
                    转为任务草稿
                  </Button>
                )}
                <Button size="sm" variant="outline" onClick={onComplete} disabled={busy}>
                  <CheckCircle2 className="mr-1 h-3.5 w-3.5" />
                  完成
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => setMode("postpone")}
                  disabled={busy}
                >
                  <TimerReset className="mr-1 h-3.5 w-3.5" />
                  延后
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => setMode("dismiss")}
                  disabled={busy}
                >
                  <X className="mr-1 h-3.5 w-3.5" />
                  忽略
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setMode("edit")} disabled={busy}>
                  <Pencil className="mr-1 h-3.5 w-3.5" />
                  修改
                </Button>
              </>
            ) : (
              <Badge variant="outline">{statusLabel(action)}</Badge>
            )}
          </div>
        </CardContent>
      </div>
    </Card>
  );
}

function InlineEditor({
  children,
  onClose,
  onSave,
}: {
  children: React.ReactNode;
  onClose: () => void;
  onSave: () => void;
}) {
  return (
    <div className="mt-4 space-y-3 rounded-lg border bg-muted/30 p-3">
      {children}
      <div className="flex justify-end gap-2">
        <Button size="sm" variant="ghost" onClick={onClose}>
          取消
        </Button>
        <Button size="sm" onClick={onSave}>
          保存
        </Button>
      </div>
    </div>
  );
}

function HistoryRow({ action }: { action: DailyAction }) {
  return (
    <div className="flex gap-3 px-4 py-3 text-xs">
      <span className="mt-0.5">
        {action.status === "completed" ? "✓" : action.status === "dismissed" ? "×" : "•"}
      </span>
      <div className="min-w-0 flex-1">
        <p className="truncate font-medium">{action.title}</p>
        <p className="mt-1 text-muted-foreground">
          {statusLabel(action)} ·{" "}
          {new Date(action.action_date).toLocaleDateString("zh-CN", {
            month: "short",
            day: "numeric",
          })}
        </p>
      </div>
    </div>
  );
}

function actionTypeLabel(type: string): string {
  return (
    (
      {
        deadline: "截止提醒",
        risk: "风险",
        decision: "待判断",
        opportunity: "机会",
        stale_project: "推进事项",
        waiting_reply: "等待回复",
        goal_deviation: "目标偏差",
      } as Record<string, string>
    )[type] ?? "行动"
  );
}

function statusLabel(action: DailyAction): string {
  if (!action.can_execute && action.invalidation_reason) return "不可执行 · 证据失效";
  return (
    {
      pending: "待处理",
      accepted: "已接受",
      postponed: "已延后",
      dismissed: "已忽略",
      completed: "已完成",
    } as const
  )[action.status];
}

function formatDeadline(deadline: string): string {
  const target = new Date(deadline);
  const days = Math.ceil((target.getTime() - Date.now()) / 86_400_000);
  if (days < 0) return `逾期 ${Math.abs(days)} 天`;
  if (days === 0) return "今天到期";
  if (days === 1) return "明天到期";
  if (days <= 7) return `${days} 天后`;
  return target.toLocaleDateString("zh-CN", { month: "short", day: "numeric" });
}
