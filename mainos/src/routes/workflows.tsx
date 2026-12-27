import { createFileRoute, useRouter } from "@tanstack/react-router";
import { useEffect, useMemo, useState } from "react";
import { Sidebar } from "@/components/os/Sidebar";
import { TopBar } from "@/components/os/TopBar";
import { useAuth } from "@/lib/auth/AuthProvider";
import {
  workflowAPI,
  docAPI,
  projectAPI,
  type WorkflowRun,
  type Document,
  type Project,
} from "@/lib/api/client";
import {
  FileText,
  FolderKanban,
  CheckCircle2,
  Clock3,
  XCircle,
  Loader2,
  ListTodo,
  Sparkles,
  History,
  Inbox,
  Play,
  RefreshCw,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { toast } from "sonner";
import { Markdown } from "@/components/ui/Markdown";
import { presentAICapability } from "@/lib/ai-capabilities";
import { useAICapability } from "@/lib/ai-capabilities-provider";
import {
  isWorkflowCandidateSelectable,
  remainingWorkflowCandidateIds,
  toggleWorkflowCandidateWithDependencies,
  workflowCandidateSelectionIssue,
  workflowExecutionState,
  workflowRunStatusView,
} from "./-workflows.logic";

export const Route = createFileRoute("/workflows")({
  component: WorkflowsPage,
  head: () => ({
    meta: [
      { title: "工作流历史 · MDOS 企业 AI 决策操作系统" },
      {
        name: "description",
        content: "查看 AI 工作流运行历史：会议纪要转任务等自动化执行的输入、输出与结果。",
      },
    ],
  }),
});

const typeMeta: Record<string, { label: string }> = {
  meeting_summary_to_tasks: { label: "会议纪要 → 任务" },
  ai_answer_to_tasks: { label: "AI 回答 → 任务" },
};

function timeAgo(iso?: string | null): string {
  if (!iso) return "";
  const diff = Date.now() - new Date(iso).getTime();
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return "刚刚";
  if (mins < 60) return `${mins} 分钟前`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours} 小时前`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days} 天前`;
  return new Date(iso).toLocaleDateString();
}

function WorkflowsPage() {
  const { org, user, loading } = useAuth();
  const router = useRouter();
  const [runs, setRuns] = useState<WorkflowRun[]>([]);
  const [pageLoading, setPageLoading] = useState(true);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [docs, setDocs] = useState<Document[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedDoc, setSelectedDoc] = useState("");
  const [selectedProject, setSelectedProject] = useState("");
  const [running, setRunning] = useState(false);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [selectedCandidates, setSelectedCandidates] = useState<Record<string, Set<string>>>({});
  const { capability, status: capabilityStatus, refresh: refreshCapability } = useAICapability();
  const executionState = workflowExecutionState(capability, selectedDoc, selectedProject);
  const capabilityView = capability ? presentAICapability(capability) : null;

  const loadRuns = () => {
    if (!org) return;
    setPageLoading(true);
    workflowAPI
      .list(org.id)
      .then(setRuns)
      .finally(() => setPageLoading(false));
  };

  useEffect(() => {
    if (loading) return;
    if (!user) {
      router.navigate({ to: "/login" });
      return;
    }
    if (!org) return;
    setPageLoading(true);
    Promise.all([workflowAPI.list(org.id), docAPI.list(org.id), projectAPI.list(org.id)])
      .then(([workflowRuns, docList, projectList]) => {
        setRuns(workflowRuns);
        setDocs(docList);
        setProjects(projectList);
      })
      .finally(() => setPageLoading(false));
  }, [org, user, loading, router]);

  const handleRun = async () => {
    if (!org || !executionState.canRun || running) return;
    setRunning(true);
    try {
      const run = await workflowAPI.runMeetingSummary(org.id, {
        document_id: selectedDoc,
        project_id: selectedProject,
      });
      const candidates = run.task_candidates ?? run.result_tasks ?? [];
      toast.success(`已生成 ${candidates.length} 个候选任务，请确认后写入项目`);
      setRuns((prev) => [run, ...prev]);
      setExpanded((prev) => new Set(prev).add(run.id));
      setSelectedCandidates((prev) => ({
        ...prev,
        [run.id]: new Set(remainingWorkflowCandidateIds(run)),
      }));
    } catch (e: any) {
      toast.error(e?.message || "任务生成失败");
    } finally {
      setRunning(false);
    }
  };

  const handleConfirm = async (run: WorkflowRun) => {
    if (!org || confirming) return;
    const selectedSet = selectedCandidates[run.id] ?? new Set<string>();
    const selectionIssue = workflowCandidateSelectionIssue(run, selectedSet);
    if (selectionIssue) {
      toast.error(selectionIssue);
      return;
    }
    const selected = [...selectedSet];
    setConfirming(run.id);
    try {
      const updated = await workflowAPI.confirmCandidates(org.id, run.id, selected);
      setRuns((items) => items.map((item) => (item.id === run.id ? updated : item)));
      setSelectedCandidates((previous) => ({
        ...previous,
        [run.id]: new Set(remainingWorkflowCandidateIds(updated)),
      }));
      toast.success(`已确认并创建 ${selected.length} 个项目任务`);
    } catch (error: any) {
      toast.error(error?.message || "确认任务失败");
    } finally {
      setConfirming(null);
    }
  };

  const toggleCandidate = (runId: string, candidateId: string) => {
    setSelectedCandidates((previous) => {
      const run = runs.find((item) => item.id === runId);
      if (!run) return previous;
      return {
        ...previous,
        [runId]: toggleWorkflowCandidateWithDependencies(
          run,
          previous[runId] ?? new Set<string>(),
          candidateId,
        ),
      };
    });
  };

  const toggle = (id: string) => {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const priorityColor = (p: string) => {
    if (p === "P0") return "bg-danger/12 text-danger";
    if (p === "P1") return "bg-gold/12 text-gold";
    return "bg-muted text-muted-foreground";
  };

  return (
    <div className="flex h-screen w-full overflow-hidden bg-background">
      <Sidebar />
      <div className="flex flex-1 flex-col min-w-0">
        <TopBar />
        <div className="flex-1 overflow-y-auto px-8 py-8">
          <div className="mb-6">
            <div className="text-[10.5px] font-semibold uppercase tracking-[0.14em] text-gold">
              Workflows
            </div>
            <h1 className="mt-1 font-display text-[32px] leading-none tracking-tight">
              工作流历史
            </h1>
            <p className="mt-2 text-[14px] text-muted-foreground">
              AI 自动化工作流的运行记录 · 共 {runs.length} 次
            </p>
          </div>

          <div className="mb-6 rounded-xl border border-gold/25 bg-gradient-to-br from-card to-gold/5 p-5 shadow-card">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-gold/15">
                <Sparkles className="h-4.5 w-4.5 text-gold" />
              </div>
              <div>
                <h3 className="text-[14px] font-semibold text-foreground">会议纪要 → 生成任务</h3>
                <p className="text-[11px] text-muted-foreground">
                  选择文档与目标项目，AI 先生成候选任务，由你确认后才写入项目
                </p>
              </div>
            </div>
            <div className="mt-4 flex flex-wrap items-end gap-3">
              <div className="min-w-[220px] flex-1">
                <label className="mb-1 block text-[11px] font-medium text-muted-foreground">
                  源文档
                </label>
                <select
                  value={selectedDoc}
                  onChange={(e) => setSelectedDoc(e.target.value)}
                  className="h-9 w-full rounded-lg border border-border bg-surface px-3 text-[12.5px] text-foreground outline-none focus:border-ring"
                >
                  <option value="">选择文档…</option>
                  {docs.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.title}
                    </option>
                  ))}
                </select>
              </div>
              <div className="min-w-[200px] flex-1">
                <label className="mb-1 block text-[11px] font-medium text-muted-foreground">
                  目标项目
                </label>
                <select
                  value={selectedProject}
                  onChange={(e) => setSelectedProject(e.target.value)}
                  className="h-9 w-full rounded-lg border border-border bg-surface px-3 text-[12.5px] text-foreground outline-none focus:border-ring"
                >
                  <option value="">选择项目…</option>
                  {projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </div>
              <button
                onClick={handleRun}
                disabled={!executionState.canRun || running}
                className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-primary px-4 text-[12.5px] font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
              >
                {running ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Play className="h-3.5 w-3.5" />
                )}
                {running ? "AI 处理中..." : "运行工作流"}
              </button>
            </div>
            <div className="mt-3 flex flex-wrap items-center gap-2 text-[11.5px]">
              <span
                className={cn(
                  "rounded-full px-2.5 py-1",
                  capabilityView?.tone === "ready" && "bg-success/12 text-success",
                  capabilityView?.tone === "disabled" && "bg-muted text-muted-foreground",
                  capabilityView?.tone === "unavailable" && "bg-danger/12 text-danger",
                )}
              >
                {capabilityView?.label ??
                  (capabilityStatus === "loading" ? "正在检测 AI" : "AI 状态未知")}
              </span>
              {capabilityView?.actionTarget && (
                <button
                  onClick={() => window.location.assign(capabilityView.actionTarget!)}
                  className="font-medium text-gold hover:underline"
                >
                  {capabilityView.actionLabel}
                </button>
              )}
              {capabilityView?.actionLabel === "重新检测" && (
                <button
                  onClick={() => void refreshCapability()}
                  className="font-medium text-gold hover:underline"
                >
                  重新检测
                </button>
              )}
              {!executionState.canRun && executionState.reason && capability?.executable && (
                <span className="text-muted-foreground">{executionState.reason}</span>
              )}
            </div>
          </div>

          {pageLoading ? (
            <div className="flex items-center gap-2 text-[13px] text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" /> 加载中...
            </div>
          ) : runs.length === 0 ? (
            <div className="flex flex-col items-center gap-3 rounded-xl border border-dashed border-border py-20 text-muted-foreground">
              <History className="h-10 w-10" />
              <span className="text-[13px]">暂无工作流记录</span>
              <span className="text-[12px]">
                在上方选择文档与项目，点击「运行工作流」创建第一条
              </span>
            </div>
          ) : (
            <div className="space-y-3">
              {runs.map((run) => {
                const meta = typeMeta[run.workflow_type] ?? { label: run.workflow_type };
                const tasks = run.task_candidates ?? run.result_tasks ?? [];
                const isOpen = expanded.has(run.id);
                const input = run.input_payload as Record<string, string> | null;
                const statusView = workflowRunStatusView(run.status);
                const selectedForRun = selectedCandidates[run.id] ?? new Set<string>();
                const selectionIssue = tasks.some((task) => task.status === "candidate")
                  ? workflowCandidateSelectionIssue(run, selectedForRun)
                  : null;
                const titleByCandidateId = new Map(tasks.map((task) => [task.id, task.title]));
                return (
                  <div
                    key={run.id}
                    className="overflow-hidden rounded-xl border border-border bg-card shadow-card"
                  >
                    <button
                      onClick={() => toggle(run.id)}
                      className="flex w-full items-center gap-4 px-5 py-4 text-left transition hover:bg-surface/60"
                    >
                      <span
                        className={cn(
                          "flex h-9 w-9 shrink-0 items-center justify-center rounded-lg",
                          statusView.tone === "success"
                            ? "bg-success/12 text-success"
                            : statusView.tone === "warning"
                              ? "bg-gold/12 text-gold"
                              : "bg-danger/12 text-danger",
                        )}
                      >
                        {statusView.tone === "success" ? (
                          <CheckCircle2 className="h-4 w-4" />
                        ) : statusView.tone === "warning" ? (
                          <Clock3 className="h-4 w-4" />
                        ) : (
                          <XCircle className="h-4 w-4" />
                        )}
                      </span>
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2">
                          <span className="truncate text-[13.5px] font-medium text-foreground">
                            {meta.label}
                          </span>
                          <span
                            className={cn(
                              "shrink-0 rounded-full px-2 py-0.5 text-[11px]",
                              statusView.tone === "success"
                                ? "bg-success/12 text-success"
                                : statusView.tone === "warning"
                                  ? "bg-gold/12 text-gold"
                                  : "bg-danger/12 text-danger",
                            )}
                          >
                            {statusView.label}
                          </span>
                        </div>
                        <div className="mt-1 flex items-center gap-3 text-[11.5px] text-muted-foreground">
                          <span className="inline-flex items-center gap-1">
                            <FileText className="h-3 w-3" />
                            {input?.document_title ?? "文档"}
                          </span>
                          <span className="inline-flex items-center gap-1">
                            <FolderKanban className="h-3 w-3" />
                            {input?.project_name ?? "项目"}
                          </span>
                          <span>{timeAgo(run.created_at)}</span>
                        </div>
                      </div>
                      <div className="flex shrink-0 items-center gap-2 text-[11px] text-muted-foreground">
                        <ListTodo className="h-3.5 w-3.5" />
                        {tasks.length} 个任务
                        <span className={cn("ml-1 transition", isOpen && "rotate-180")}>▾</span>
                      </div>
                    </button>

                    {isOpen && (
                      <div className="border-t border-border px-5 py-4">
                        {run.result_summary && (
                          <div className="mb-4 rounded-lg border border-gold/20 bg-gold/[0.05] p-3.5">
                            <div className="mb-1.5 flex items-center gap-1.5 text-[11px] font-medium text-gold">
                              <Sparkles className="h-3.5 w-3.5" /> AI 总结
                            </div>
                            <Markdown content={run.result_summary} compact />
                          </div>
                        )}
                        <div className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
                          生成任务
                        </div>
                        <div className="mt-2 space-y-1.5">
                          {tasks.length === 0 ? (
                            <div className="text-[12.5px] text-muted-foreground">无任务</div>
                          ) : (
                            tasks.map((t, i) => {
                              const dependencyTitles = (t.dependency_candidate_ids ?? [])
                                .map((id) => titleByCandidateId.get(id))
                                .filter((title): title is string => Boolean(title));
                              const sourceQuote = t.evidence?.source_quote;
                              return (
                                <div
                                  key={t.id || i}
                                  className="rounded-lg border border-border bg-surface/50 p-3"
                                >
                                  <div className="flex items-start gap-2.5">
                                    {t.status === "candidate" ? (
                                      <input
                                        type="checkbox"
                                        className="mt-0.5"
                                        checked={selectedForRun.has(t.id)}
                                        onChange={() => toggleCandidate(run.id, t.id)}
                                        disabled={!isWorkflowCandidateSelectable(run, t)}
                                        aria-label={`选择候选任务 ${t.title}`}
                                      />
                                    ) : (
                                      <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-success" />
                                    )}
                                    <div className="min-w-0 flex-1">
                                      <div className="flex flex-wrap items-center gap-2">
                                        <span className="text-[13px] font-medium text-foreground">
                                          {t.title}
                                        </span>
                                        <span
                                          className={cn(
                                            "shrink-0 rounded px-1.5 py-0.5 text-[10.5px] font-medium",
                                            priorityColor(t.priority),
                                          )}
                                        >
                                          {t.priority}
                                        </span>
                                        {(t.tags ?? []).map((tag) => (
                                          <span
                                            key={tag}
                                            className="text-[10.5px] text-muted-foreground"
                                          >
                                            #{tag}
                                          </span>
                                        ))}
                                        {(t.blocked_by_constraint_ids?.length ?? 0) > 0 && (
                                          <span className="rounded bg-danger/10 px-1.5 py-0.5 text-[10.5px] text-danger">
                                            受约束阻塞：{t.blocked_by_constraint_ids!.join("、")}
                                          </span>
                                        )}
                                      </div>
                                      {t.description && (
                                        <Markdown
                                          content={t.description}
                                          compact
                                          className="mt-1"
                                        />
                                      )}

                                      <div className="mt-3 grid gap-2 sm:grid-cols-2">
                                        <div className="rounded-md bg-card px-3 py-2">
                                          <div className="text-[10.5px] font-medium text-muted-foreground">
                                            目标
                                          </div>
                                          <div className="mt-1 text-[12px] text-foreground">
                                            {t.objective || "—"}
                                          </div>
                                        </div>
                                        <div className="rounded-md bg-card px-3 py-2">
                                          <div className="text-[10.5px] font-medium text-muted-foreground">
                                            立即下一步
                                          </div>
                                          <div className="mt-1 text-[12px] text-foreground">
                                            {t.next_step || "—"}
                                          </div>
                                        </div>
                                      </div>

                                      <div className="mt-2 flex flex-wrap gap-2 text-[10.5px] text-muted-foreground">
                                        <span className="rounded-full border border-border px-2 py-0.5">
                                          建议负责人：{t.suggested_owner || "待确认"}
                                        </span>
                                        <span className="rounded-full border border-border px-2 py-0.5">
                                          AI 建议截止：{t.due_date || "待确认"}
                                        </span>
                                        <span className="rounded-full border border-border px-2 py-0.5">
                                          AI 建议工时：
                                          {t.estimated_minutes
                                            ? `${t.estimated_minutes} 分钟`
                                            : "待确认"}
                                        </span>
                                      </div>

                                      {dependencyTitles.length > 0 && (
                                        <div className="mt-2 text-[11.5px] text-muted-foreground">
                                          前置任务：{dependencyTitles.join("、")}
                                        </div>
                                      )}
                                      {(t.acceptance_criteria ?? []).length > 0 && (
                                        <div className="mt-2">
                                          <div className="text-[10.5px] font-medium text-muted-foreground">
                                            AI 建议验收标准
                                          </div>
                                          <ul className="mt-1 space-y-0.5 text-[11.5px] text-foreground/90">
                                            {(t.acceptance_criteria ?? []).map((criterion) => (
                                              <li key={criterion}>• {criterion}</li>
                                            ))}
                                          </ul>
                                        </div>
                                      )}
                                      {(t.risk || t.uncertainty) && (
                                        <div className="mt-2 grid gap-2 sm:grid-cols-2">
                                          {t.risk && (
                                            <div className="rounded-md border border-danger/20 bg-danger/[0.04] px-3 py-2 text-[11.5px]">
                                              <span className="font-medium text-danger">
                                                AI 建议风险：
                                              </span>
                                              {t.risk}
                                            </div>
                                          )}
                                          {t.uncertainty && (
                                            <div className="rounded-md border border-gold/20 bg-gold/[0.04] px-3 py-2 text-[11.5px]">
                                              <span className="font-medium text-gold">
                                                待确认：
                                              </span>
                                              {t.uncertainty}
                                            </div>
                                          )}
                                        </div>
                                      )}
                                      {sourceQuote && (
                                        <blockquote className="mt-2 border-l-2 border-gold/40 pl-2 text-[11px] text-muted-foreground">
                                          原文依据：{sourceQuote}
                                        </blockquote>
                                      )}
                                    </div>
                                  </div>
                                </div>
                              );
                            })
                          )}
                        </div>
                        {tasks.some((task) => task.status === "candidate") && (
                          <div className="mt-3 flex items-center justify-between gap-3">
                            <span className="text-[11.5px] text-danger">{selectionIssue}</span>
                            <button
                              onClick={() => void handleConfirm(run)}
                              disabled={confirming === run.id || Boolean(selectionIssue)}
                              className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-primary px-4 text-[12px] font-medium text-primary-foreground disabled:opacity-50"
                            >
                              {confirming === run.id && (
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                              )}
                              确认所选任务
                            </button>
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
