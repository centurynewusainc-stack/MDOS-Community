import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ExternalLink,
  Loader2,
  LockKeyhole,
  SearchCheck,
  Sparkles,
} from "lucide-react";
import { Link } from "@tanstack/react-router";

import {
  chatAPI,
  workflowAPI,
  type AICapabilitySnapshot,
  type Project,
  type WorkflowRun,
  type WorkflowTaskCandidate,
  type WorkflowPurpose,
  type ResearchJob,
} from "@/lib/api/client";
import {
  isWorkflowCandidateSelectable,
  isResearchPlanningPending,
  toggleWorkflowCandidateWithDependencies,
  workflowCandidateSelectionIssue,
  workflowRunStatusView,
} from "@/routes/-workflows.logic";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { Markdown } from "@/components/ui/Markdown";

type CapabilityStatus = "idle" | "loading" | "ready" | "unavailable";
type GenerationPhase = "idle" | "researching" | "planning" | "failed" | "stale";

interface ResearchIdentity {
  projectId: string;
  conversationId: string;
  messageId: string;
  scopeKey: string;
  scopeVersion: number;
  purpose: WorkflowPurpose;
}

export interface ResearchActionPlanProps {
  orgId: string;
  userId: string;
  projects: Project[];
  capability: AICapabilitySnapshot | null;
  capabilityStatus: CapabilityStatus;
  busy?: boolean;
}

function defaultResearchQuestion(projectName: string): string {
  return `请基于当前可访问的内部资料，研究“${projectName}”当前最需要推进的工作、约束与未知项，并给出证据支持的建议行动。`;
}

type ObservedResearchJob = ResearchJob & { observedAt: number };
const researchStageLabels: Record<string, string> = {
  ready: "待开始",
  planning: "规划研究问题",
  retrieving: "检索证据",
  synthesizing: "整理研究结论",
  auditing: "证据审计",
  repairing: "修复研究结论",
  final_audit: "最终审计",
  completed: "研究完成",
};

function researchElapsed(job: ObservedResearchJob, now: number): string {
  const seconds = Math.max(
    0,
    Math.floor(
      job.elapsed_seconds +
        (job.status === "running" ? Math.max(0, now - job.observedAt) / 1000 : 0),
    ),
  );
  return `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`;
}

export function ResearchActionPlan({
  orgId,
  userId,
  projects,
  capability,
  capabilityStatus,
  busy = false,
}: ResearchActionPlanProps) {
  const [projectId, setProjectId] = useState("");
  const [question, setQuestion] = useState("");
  const [phase, setPhase] = useState<GenerationPhase>("idle");
  const [error, setError] = useState<string | null>(null);
  const [errorScopeKey, setErrorScopeKey] = useState("");
  const [failureStage, setFailureStage] = useState<"research" | "planning" | "stale" | null>(null);
  const [researchIdentity, setResearchIdentity] = useState<ResearchIdentity | null>(null);
  const [runs, setRuns] = useState<WorkflowRun[]>([]);
  const [runsScopeKey, setRunsScopeKey] = useState("");
  const [runsLoading, setRunsLoading] = useState(false);
  const [runsError, setRunsError] = useState<string | null>(null);
  const [confirmingRunId, setConfirmingRunId] = useState<string | null>(null);
  const [selectedByRun, setSelectedByRun] = useState<Record<string, Set<string>>>({});
  const [recoveryErrorsByRun, setRecoveryErrorsByRun] = useState<Record<string, string>>({});
  const [researchJobs, setResearchJobs] = useState<{ scope: string; items: ObservedResearchJob[] }>(
    { scope: "", items: [] },
  );
  const [researchJobsError, setResearchJobsError] = useState<string | null>(null);
  const [pageVisible, setPageVisible] = useState(
    () => typeof document === "undefined" || document.visibilityState !== "hidden",
  );
  const [displayNow, setDisplayNow] = useState(Date.now);
  const [pollPaused, setPollPaused] = useState(false);
  const [activeResearchId, setActiveResearchId] = useState<string | null>(null);
  const scopeKey = `${orgId}:${userId}:${projectId}`;
  const dataScopeKey = `${orgId}:${userId}`;
  const externalActionBlocker = busy
    ? "其他每日操作正在进行，请完成后再继续研究"
    : capabilityStatus !== "ready" || !capability?.executable
      ? capability?.reason || "AI 当前不可用，请先检查 AI 设置"
      : null;
  const actionBlockerRef = useRef(externalActionBlocker);
  const scopeRef = useRef(scopeKey);
  const scopeVersionRef = useRef(0);
  const dataScopeRef = useRef(dataScopeKey);
  const dataScopeVersionRef = useRef(0);
  const listGenerationRef = useRef(0);
  const confirmGenerationRef = useRef(0);
  const researchListGenerationRef = useRef(0);
  const researchPollCountRef = useRef(0);
  const mountedRef = useRef(true);
  const enterScope = (nextScope: string) => {
    if (scopeRef.current !== nextScope) {
      scopeRef.current = nextScope;
      scopeVersionRef.current += 1;
    }
    return scopeVersionRef.current;
  };
  actionBlockerRef.current = externalActionBlocker;
  enterScope(scopeKey);
  if (dataScopeRef.current !== dataScopeKey) {
    dataScopeRef.current = dataScopeKey;
    dataScopeVersionRef.current += 1;
    listGenerationRef.current += 1;
    confirmGenerationRef.current += 1;
    researchListGenerationRef.current += 1;
  }

  const visibleRuns = runsScopeKey === dataScopeKey ? runs : [];
  const visibleRunsError = runsScopeKey === dataScopeKey ? runsError : null;
  const visibleError = errorScopeKey === dataScopeKey ? error : null;
  const visibleResearchJobs =
    researchJobs.scope === dataScopeKey
      ? researchJobs.items.filter(
          (job) =>
            (!projectId || job.project_id === projectId) &&
            projects.some((project) => project.id === job.project_id),
        )
      : [];
  const hasRunningResearch =
    Boolean(activeResearchId) || visibleResearchJobs.some((job) => job.status === "running");

  const showError = (message: string) => {
    setErrorScopeKey(dataScopeKey);
    setError(message);
  };

  useEffect(() => {
    setProjectId("");
    setQuestion("");
    setPhase("idle");
    setError(null);
    setErrorScopeKey(dataScopeKey);
    setFailureStage(null);
    setResearchIdentity(null);
    setSelectedByRun({});
    setRecoveryErrorsByRun({});
    setRuns([]);
    setRunsScopeKey(dataScopeKey);
    setRunsError(null);
    setConfirmingRunId(null);
    setResearchJobs({ scope: dataScopeKey, items: [] });
    setResearchJobsError(null);
    setActiveResearchId(null);
  }, [dataScopeKey, orgId, userId]);

  useEffect(() => {
    if (!projectId || projects.some((project) => project.id === projectId)) return;
    setProjectId("");
    setPhase("idle");
    setError(null);
    setFailureStage(null);
    setResearchIdentity(null);
  }, [projectId, projects]);

  useEffect(() => {
    mountedRef.current = true;
    const visibilityChanged = () => {
      setPageVisible(document.visibilityState !== "hidden");
      researchListGenerationRef.current += 1;
    };
    document.addEventListener("visibilitychange", visibilityChanged);
    return () => {
      mountedRef.current = false;
      scopeVersionRef.current += 1;
      researchListGenerationRef.current += 1;
      document.removeEventListener("visibilitychange", visibilityChanged);
    };
  }, []);

  const loadResearchJobs = useCallback(async () => {
    if (!orgId || !userId || document.visibilityState === "hidden") return;
    const version = scopeVersionRef.current;
    const generation = ++researchListGenerationRef.current;
    const isCurrent = () =>
      mountedRef.current &&
      dataScopeRef.current === dataScopeKey &&
      scopeVersionRef.current === version &&
      researchListGenerationRef.current === generation;
    try {
      const items = await chatAPI.researchJobs(orgId);
      if (!isCurrent()) return;
      setResearchJobs({
        scope: dataScopeKey,
        items: items
          .filter(
            (job) => job.organization_id === orgId && job.user_id === userId && job.project_id,
          )
          .map((job) => ({ ...job, observedAt: Date.now() })),
      });
      setResearchJobsError(null);
    } catch (caught) {
      if (!isCurrent()) return;
      if (
        typeof caught === "object" &&
        caught !== null &&
        "status" in caught &&
        (caught.status === 401 || caught.status === 403)
      ) {
        setResearchJobs({ scope: dataScopeKey, items: [] });
      }
      setResearchJobsError(
        caught instanceof Error ? caught.message : "研究进度读取失败，请刷新状态",
      );
    }
  }, [dataScopeKey, orgId, userId]);

  useEffect(() => {
    researchPollCountRef.current = 0;
    setPollPaused(false);
    if (pageVisible) void loadResearchJobs();
    return () => {
      researchListGenerationRef.current += 1;
    };
  }, [loadResearchJobs, projectId, question, pageVisible]);

  useEffect(() => {
    if (!pageVisible || !hasRunningResearch || pollPaused) return;
    let inFlight = false;
    const poll = window.setInterval(() => {
      if (inFlight || document.visibilityState === "hidden") return;
      if (++researchPollCountRef.current > 120) {
        setPollPaused(true);
        return;
      }
      inFlight = true;
      void loadResearchJobs().finally(() => {
        inFlight = false;
      });
    }, 5_000);
    const timer = window.setInterval(() => setDisplayNow(Date.now()), 1_000);
    return () => {
      window.clearInterval(poll);
      window.clearInterval(timer);
    };
  }, [hasRunningResearch, pageVisible, pollPaused, loadResearchJobs]);

  const saveResearchJob = (job: ResearchJob) => {
    if (
      !mountedRef.current ||
      dataScopeRef.current !== dataScopeKey ||
      job.organization_id !== orgId ||
      job.user_id !== userId
    )
      return;
    researchListGenerationRef.current += 1;
    setResearchJobs((current) => ({
      scope: dataScopeKey,
      items: [
        { ...job, observedAt: Date.now() },
        ...(current.scope === dataScopeKey
          ? current.items.filter((item) => item.id !== job.id)
          : []),
      ],
    }));
    setDisplayNow(Date.now());
  };

  const loadRuns = useCallback(async () => {
    if (!orgId || !userId) {
      setRuns([]);
      return;
    }
    const operationScope = dataScopeKey;
    const operationScopeVersion = dataScopeVersionRef.current;
    const requestGeneration = ++listGenerationRef.current;
    const isCurrent = () =>
      dataScopeRef.current === operationScope &&
      dataScopeVersionRef.current === operationScopeVersion &&
      listGenerationRef.current === requestGeneration;
    setRunsLoading(true);
    try {
      const items = await workflowAPI.list(orgId, "daily_secretary");
      if (isCurrent()) {
        setRuns(items.filter((item) => item.workflow_type === "research_to_tasks"));
        setRunsScopeKey(operationScope);
        setRunsError(null);
      }
    } catch (caught) {
      if (isCurrent()) {
        const status =
          typeof caught === "object" && caught !== null && "status" in caught
            ? Number(caught.status)
            : null;
        if (status === 401 || status === 403) {
          setRuns([]);
          setSelectedByRun({});
        }
        setRunsScopeKey(operationScope);
        setRunsError(caught instanceof Error ? caught.message : "研究任务方案读取失败");
      }
    } finally {
      if (isCurrent()) setRunsLoading(false);
    }
  }, [dataScopeKey, orgId, userId]);

  useEffect(() => {
    void loadRuns();
    const poll = window.setInterval(() => void loadRuns(), 60_000);
    return () => {
      listGenerationRef.current += 1;
      window.clearInterval(poll);
    };
  }, [loadRuns]);

  const saveRun = (run: WorkflowRun, expectedScope = dataScopeKey) => {
    if (dataScopeRef.current !== expectedScope) return;
    setRunsScopeKey(expectedScope);
    setRuns((current) => [run, ...current.filter((item) => item.id !== run.id)]);
  };

  const planFromResearch = async (identity: ResearchIdentity) => {
    const isCurrent = () =>
      scopeRef.current === identity.scopeKey && scopeVersionRef.current === identity.scopeVersion;
    if (!isCurrent()) return;
    const actionBlocker = actionBlockerRef.current;
    if (actionBlocker) {
      showError(actionBlocker);
      setResearchIdentity(identity);
      setFailureStage("planning");
      setPhase("failed");
      return;
    }
    setPhase("planning");
    setError(null);
    setFailureStage(null);
    listGenerationRef.current += 1;
    setRunsLoading(false);
    try {
      const run = await workflowAPI.textToTasks(orgId, {
        project_id: identity.projectId,
        conversation_id: identity.conversationId,
        message_id: identity.messageId,
        purpose: identity.purpose,
      });
      if (!isCurrent()) return;
      saveRun(run, `${orgId}:${userId}`);
      setResearchIdentity(null);
      setPhase("idle");
      await loadRuns();
    } catch (caught) {
      if (!isCurrent()) return;
      const message = caught instanceof Error ? caught.message : "研究任务规划失败";
      const status =
        typeof caught === "object" && caught !== null && "status" in caught
          ? Number(caught.status)
          : null;
      const code =
        typeof caught === "object" && caught !== null && "code" in caught ? caught.code : null;
      if (
        typeof caught === "object" &&
        caught !== null &&
        "retryable" in caught &&
        caught.retryable === false &&
        "workflowId" in caught &&
        typeof caught.workflowId === "string"
      ) {
        const workflowId = caught.workflowId;
        setRecoveryErrorsByRun((current) => ({ ...current, [workflowId]: message }));
      }
      showError(message);
      // Legacy evidence conflicts are string-detail 409s. Structured busy /
      // lease conflicts must keep the same research identity for recovery.
      if (status === 409 && (!code || code === "research_task_checkpoint_invalid")) {
        setResearchIdentity(null);
        setFailureStage("stale");
        setPhase("stale");
      } else if (code === "research_task_capacity_requires_split") {
        setResearchIdentity(null);
        setFailureStage("research");
        setPhase("failed");
      } else {
        setFailureStage("planning");
        setPhase("failed");
      }
      await loadRuns();
    }
  };

  const executeResearchJob = async (
    job: ResearchJob,
    operationScope: string,
    operationVersion: number,
  ) => {
    const isCurrent = () =>
      mountedRef.current &&
      scopeRef.current === operationScope &&
      scopeVersionRef.current === operationVersion;
    if (!isCurrent()) return;
    if (
      job.organization_id !== orgId ||
      job.user_id !== userId ||
      `${orgId}:${userId}:${job.project_id}` !== operationScope ||
      !job.project_id ||
      !projects.some((project) => project.id === job.project_id)
    ) {
      showError("研究记录与当前范围不匹配，请刷新后重试");
      setPhase("failed");
      return;
    }
    if (actionBlockerRef.current) {
      showError(actionBlockerRef.current);
      setPhase("failed");
      return;
    }
    setActiveResearchId(job.id);
    setPhase("researching");
    researchPollCountRef.current = 0;
    setPollPaused(false);
    try {
      const response = await chatAPI.runResearch(orgId, job.id);
      if (!isCurrent()) return;
      setActiveResearchId(null);
      saveResearchJob({
        ...job,
        status: "completed",
        stage: "completed",
        message_id: response.message_id,
      });
      try {
        const current = await chatAPI.researchJob(orgId, job.id);
        if (isCurrent()) saveResearchJob(current);
      } catch {
        /* The verified response remains usable; a GET failure is not an AI failure. */
      }
      if (!isCurrent()) return;
      const identity: ResearchIdentity = {
        projectId: job.project_id,
        conversationId: response.conversation_id,
        messageId: response.message_id,
        scopeKey: operationScope,
        scopeVersion: operationVersion,
        purpose: "daily_secretary",
      };
      setResearchIdentity(identity);
      await planFromResearch(identity);
    } catch (caught) {
      if (!isCurrent()) return;
      showError(caught instanceof Error ? caught.message : "研究暂未完成，可刷新状态后继续");
      const denied =
        typeof caught === "object" &&
        caught !== null &&
        "retryable" in caught &&
        caught.retryable === false;
      setFailureStage(denied ? "stale" : "research");
      setPhase(denied ? "stale" : "failed");
      try {
        const current = await chatAPI.researchJob(orgId, job.id);
        if (isCurrent()) saveResearchJob(current);
      } catch {
        if (isCurrent()) await loadResearchJobs();
      }
    } finally {
      if (isCurrent()) setActiveResearchId(null);
    }
  };

  const continueResearch = async (job: ResearchJob) => {
    if (
      phase === "researching" ||
      phase === "planning" ||
      actionBlockerRef.current ||
      job.organization_id !== orgId ||
      job.user_id !== userId ||
      !job.project_id ||
      !projects.some((project) => project.id === job.project_id) ||
      !(job.status === "ready" || job.status === "completed" || job.retryable)
    )
      return;
    setProjectId(job.project_id);
    setQuestion(job.question);
    scopeVersionRef.current += 1;
    const scope = `${orgId}:${userId}:${job.project_id}`;
    const version = enterScope(scope);
    setError(null);
    setFailureStage(null);
    setResearchIdentity(null);
    await executeResearchJob(job, scope, version);
  };

  const generate = async (targetProjectId = projectId, targetQuestion = question) => {
    const project = projects.find((item) => item.id === targetProjectId);
    const actionBlocker = actionBlockerRef.current;
    if (actionBlocker) {
      showError(actionBlocker);
      return;
    }
    if (!orgId || !userId || !project || phase === "researching" || phase === "planning") return;
    const operationScope = `${orgId}:${userId}:${project.id}`;
    const operationScopeVersion = enterScope(operationScope);
    const isCurrent = () =>
      scopeRef.current === operationScope && scopeVersionRef.current === operationScopeVersion;
    if (project.id !== projectId) setProjectId(project.id);
    setError(null);
    setFailureStage(null);
    setResearchIdentity(null);
    setPhase("researching");
    try {
      const job = await chatAPI.startResearch(orgId, {
        request_id: crypto.randomUUID(),
        message: targetQuestion.trim() || defaultResearchQuestion(project.name),
        project_id: project.id,
      });
      if (!isCurrent()) return;
      saveResearchJob(job);
      await executeResearchJob(job, operationScope, operationScopeVersion);
    } catch (caught) {
      if (!isCurrent()) return;
      showError(caught instanceof Error ? caught.message : "研究任务方案生成失败");
      setFailureStage("research");
      setPhase("failed");
      await loadResearchJobs();
    }
  };

  const recoveryBlocker = (run: WorkflowRun): string | null => {
    if (run.organization_id !== orgId || run.triggered_by !== userId) {
      return "此研究不属于当前组织与用户，不能恢复";
    }
    if (recoveryErrorsByRun[run.id]) return recoveryErrorsByRun[run.id];
    if (!run.project_id || !projects.some((project) => project.id === run.project_id)) {
      return "目标项目当前不可用，不能恢复任务规划";
    }
    const input = run.input_payload;
    if (
      !input?.conversation_id ||
      !input.message_id ||
      (input.purpose !== "daily_secretary" && input.purpose !== "general")
    ) {
      return "缺少已保存的研究引用，请重新研究";
    }
    return externalActionBlocker;
  };

  const recoverRun = async (run: WorkflowRun) => {
    if (!isResearchPlanningPending(run.status) || phase === "researching" || phase === "planning")
      return;
    const blocker = recoveryBlocker(run);
    if (blocker) {
      showError(blocker);
      return;
    }
    const operationScope = `${orgId}:${userId}:${run.project_id}`;
    const identity: ResearchIdentity = {
      projectId: run.project_id!,
      conversationId: run.input_payload!.conversation_id!,
      messageId: run.input_payload!.message_id!,
      purpose: run.input_payload!.purpose!,
      scopeKey: operationScope,
      scopeVersion: enterScope(operationScope),
    };
    setProjectId(identity.projectId);
    setResearchIdentity(identity);
    await planFromResearch(identity);
  };

  const confirmRun = async (run: WorkflowRun) => {
    const selected = selectedByRun[run.id] ?? new Set<string>();
    const issue = workflowCandidateSelectionIssue(run, selected);
    if (issue || confirmingRunId || busy) {
      if (issue) showError(issue);
      return;
    }
    const operationScope = dataScopeKey;
    const operationScopeVersion = dataScopeVersionRef.current;
    const confirmationGeneration = ++confirmGenerationRef.current;
    const isCurrent = () =>
      dataScopeRef.current === operationScope &&
      dataScopeVersionRef.current === operationScopeVersion &&
      confirmGenerationRef.current === confirmationGeneration;
    listGenerationRef.current += 1;
    setRunsLoading(false);
    setConfirmingRunId(run.id);
    setError(null);
    try {
      const updated = await workflowAPI.confirmCandidates(orgId, run.id, [...selected]);
      if (!isCurrent()) return;
      saveRun(updated, operationScope);
      setSelectedByRun((current) => ({ ...current, [run.id]: new Set() }));
      await loadRuns();
    } catch (caught) {
      if (isCurrent()) showError(caught instanceof Error ? caught.message : "确认任务失败");
    } finally {
      if (isCurrent()) setConfirmingRunId(null);
    }
  };

  const generating = phase === "researching" || phase === "planning";
  const canGenerate =
    Boolean(orgId && userId && projectId) &&
    capabilityStatus === "ready" &&
    Boolean(capability?.executable) &&
    !busy &&
    !generating;
  const researchDisabledReason =
    externalActionBlocker ?? (generating ? "当前研究或规划尚未完成" : null);

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <CardTitle className="flex items-center gap-2 text-base">
              <SearchCheck className="h-4 w-4 text-gold" /> 研究 → 每日任务候选
            </CardTitle>
            <p className="mt-1 text-xs leading-5 text-muted-foreground">
              本地研究与规划可能需要数分钟；研究结论先转为候选，只有你确认后才创建项目任务。
            </p>
          </div>
          <Badge variant="outline">站内任务</Badge>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid gap-3 md:grid-cols-[minmax(220px,0.7fr)_minmax(0,1.3fr)_auto] md:items-end">
          <div>
            <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
              目标项目
            </label>
            <Select
              value={projectId}
              onValueChange={(value) => {
                enterScope(`${orgId}:${userId}:${value}`);
                setProjectId(value);
                setPhase("idle");
                setError(null);
                setFailureStage(null);
                setResearchIdentity(null);
                setActiveResearchId(null);
              }}
            >
              <SelectTrigger aria-label="目标项目">
                <SelectValue placeholder="选择项目" />
              </SelectTrigger>
              <SelectContent>
                {projects.map((project) => (
                  <SelectItem key={project.id} value={project.id}>
                    {project.name}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div>
            <label className="mb-1.5 block text-xs font-medium text-muted-foreground">
              工作问题（可选）
            </label>
            <Textarea
              aria-label="工作问题（可选）"
              value={question}
              onInput={(event) => {
                scopeVersionRef.current += 1;
                researchListGenerationRef.current += 1;
                setQuestion(event.currentTarget.value);
                setPhase("idle");
                setError(null);
                setFailureStage(null);
                setResearchIdentity(null);
                setActiveResearchId(null);
              }}
              placeholder="例如：本周最需要推进什么？留空则研究所选项目当前的行动、约束与未知项"
              className="min-h-9 resize-y py-2"
            />
          </div>
          <Button
            onClick={() =>
              failureStage === "planning" && researchIdentity
                ? void planFromResearch(researchIdentity)
                : void generate()
            }
            disabled={!canGenerate}
          >
            {generating ? (
              <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            ) : (
              <Sparkles className="mr-2 h-4 w-4" />
            )}
            {phase === "researching"
              ? "正在研究…"
              : phase === "planning"
                ? "正在规划…"
                : failureStage === "planning" && researchIdentity
                  ? "重试任务规划"
                  : failureStage === "stale"
                    ? "重新研究"
                    : "生成研究任务方案"}
          </Button>
        </div>
        {capabilityStatus !== "ready" || !capability?.executable ? (
          <p className="text-xs text-muted-foreground">
            {capabilityStatus === "loading"
              ? "正在检测 AI 能力…"
              : capability?.reason || "AI 当前不可用，请先检查 AI 设置"}
          </p>
        ) : null}
        {visibleError && <p className="text-sm text-destructive">{visibleError}</p>}
        {(visibleResearchJobs.length > 0 || researchJobsError) && (
          <div className="space-y-3">
            <div className="flex items-center justify-between gap-3">
              <span className="text-xs font-semibold">已保存的研究进度</span>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  researchPollCountRef.current = 0;
                  setPollPaused(false);
                  void loadResearchJobs();
                }}
              >
                刷新研究状态
              </Button>
            </div>
            {researchJobsError && <p className="text-xs text-destructive">{researchJobsError}</p>}
            {pollPaused && (
              <p className="text-xs text-muted-foreground">
                已暂停自动状态检查，请手动刷新；不会自动重试研究。
              </p>
            )}
            {visibleResearchJobs.map((job) => {
              const canContinue =
                job.status === "ready" || job.status === "completed" || job.retryable;
              const needsNewResearch =
                job.status === "stale" || (job.status === "failed" && !job.retryable);
              const linkedPlan = visibleRuns.some(
                (run) => run.input_payload?.message_id === job.message_id && job.message_id,
              );
              return (
                <div
                  key={job.id}
                  className="rounded-lg border border-border p-3"
                  data-research-job={job.id}
                >
                  <p className="text-sm font-medium">{job.question}</p>
                  <p className="mt-1 text-xs text-muted-foreground">
                    {researchStageLabels[job.stage] || job.stage} · 累计执行{" "}
                    {researchElapsed(job, displayNow)}
                    {job.status === "retryable"
                      ? " · 可继续"
                      : job.status === "stale"
                        ? " · 来源或政策已变化"
                        : job.status === "failed"
                          ? " · 研究未完成"
                          : ""}
                  </p>
                  {!linkedPlan && (
                    <Button
                      className="mt-2"
                      size="sm"
                      variant="outline"
                      disabled={
                        Boolean(externalActionBlocker) ||
                        generating ||
                        (!canContinue && !needsNewResearch)
                      }
                      onClick={() =>
                        needsNewResearch
                          ? void generate(job.project_id!, job.question)
                          : void continueResearch(job)
                      }
                    >
                      {needsNewResearch
                        ? "重新研究"
                        : job.status === "completed"
                          ? "继续任务规划"
                          : job.status === "running"
                            ? "研究进行中"
                            : "继续研究"}
                    </Button>
                  )}
                  {externalActionBlocker && (
                    <p className="mt-1 text-xs text-muted-foreground">{externalActionBlocker}</p>
                  )}
                </div>
              );
            })}
          </div>
        )}
        {visibleRunsError && (
          <p className="rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive">
            {visibleRunsError}
          </p>
        )}
        {runsLoading && visibleRuns.length === 0 && (
          <p className="flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="h-4 w-4 animate-spin" /> 正在读取已保存方案…
          </p>
        )}
        {visibleRuns.length === 0 && !generating && !runsLoading && !visibleRunsError && (
          <p className="rounded-lg border border-dashed p-4 text-sm text-muted-foreground">
            暂无已保存的研究任务方案。
          </p>
        )}
        {visibleRuns.length > 0 && (
          <div className="space-y-4">
            {visibleRuns.map((run) => {
              const selected = selectedByRun[run.id] ?? new Set<string>();
              return (
                <ResearchRunCard
                  key={run.id}
                  run={run}
                  selected={selected}
                  confirming={confirmingRunId === run.id}
                  disabled={busy || generating}
                  researchDisabledReason={researchDisabledReason}
                  recoveryDisabledReason={recoveryBlocker(run)}
                  onToggle={(candidateId) =>
                    setSelectedByRun((current) => ({
                      ...current,
                      [run.id]: toggleWorkflowCandidateWithDependencies(
                        run,
                        current[run.id] ?? new Set<string>(),
                        candidateId,
                      ),
                    }))
                  }
                  onConfirm={() => void confirmRun(run)}
                  onResearchAgain={() => run.project_id && void generate(run.project_id)}
                  onRecover={() => void recoverRun(run)}
                />
              );
            })}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

const constraintKindLabel = {
  conflict: "证据冲突",
  inference: "推断与不确定性",
  missing_information: "缺失信息",
} as const;

function taskStatusLabel(status: NonNullable<WorkflowTaskCandidate["task_status"]>): string {
  return {
    backlog: "待规划",
    todo: "待开始",
    doing: "进行中",
    review: "待审核",
    done: "已完成",
  }[status];
}

function ResearchRunCard({
  run,
  selected,
  confirming,
  disabled,
  researchDisabledReason,
  recoveryDisabledReason,
  onToggle,
  onConfirm,
  onResearchAgain,
  onRecover,
}: {
  run: WorkflowRun;
  selected: Set<string>;
  confirming: boolean;
  disabled: boolean;
  researchDisabledReason: string | null;
  recoveryDisabledReason: string | null;
  onToggle: (candidateId: string) => void;
  onConfirm: () => void;
  onResearchAgain: () => void;
  onRecover: () => void;
}) {
  const input = run.input_payload;
  const tasks = run.task_candidates ?? run.result_tasks ?? [];
  const titleById = new Map(tasks.map((task) => [task.id, task.title]));
  const addressedConstraintIds = new Set(
    tasks.flatMap((task) => task.addresses_constraint_ids ?? []),
  );
  const unresolvedConstraintIds = new Set(input?.unresolved_constraint_ids ?? []);
  const selectableTasks = tasks.filter((task) => isWorkflowCandidateSelectable(run, task));
  const selectionIssue = workflowCandidateSelectionIssue(run, selected);

  if (isResearchPlanningPending(run.status)) {
    return (
      <div className="rounded-xl border border-border bg-surface/40 p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <span className="text-sm font-semibold">{input?.project_name || "研究任务方案"}</span>
          <Badge variant="outline">{workflowRunStatusView(run.status).label}</Badge>
        </div>
        <p className="mt-3 text-sm text-muted-foreground">
          研究结果已保存；任务规划尚未完成，不会创建项目任务。继续规划会复用原研究，重新检查权限与证据。
        </p>
        <Button
          className="mt-3"
          size="sm"
          variant="outline"
          disabled={disabled || Boolean(recoveryDisabledReason)}
          onClick={onRecover}
        >
          继续任务规划
        </Button>
        {recoveryDisabledReason && (
          <p className="mt-2 text-xs text-muted-foreground">{recoveryDisabledReason}</p>
        )}
      </div>
    );
  }

  if (run.status === "stale") {
    return (
      <div className="rounded-xl border border-destructive/30 bg-destructive/5 p-4">
        <div className="flex items-start gap-2 text-sm text-destructive">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{run.stale_message || "研究来源已变化，请重新运行研究"}</span>
        </div>
        {run.project_id && (
          <div className="mt-3">
            <Button
              size="sm"
              variant="outline"
              disabled={Boolean(researchDisabledReason)}
              onClick={onResearchAgain}
            >
              重新研究
            </Button>
            {researchDisabledReason && (
              <p className="mt-2 text-xs text-muted-foreground">{researchDisabledReason}</p>
            )}
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="rounded-xl border border-border bg-surface/40 p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="text-sm font-semibold">{input?.project_name || "研究任务方案"}</div>
          {input?.server_day && (
            <div className="mt-1 text-[11px] text-muted-foreground">
              服务端日期：{input.server_day}
            </div>
          )}
        </div>
        <Badge variant="outline">
          {run.status === "completed" ? "已确认" : workflowRunStatusView(run.status).label}
        </Badge>
      </div>

      {run.publication_blocker && (
        <div className="mt-3 flex items-start gap-2 rounded-lg border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive">
          <LockKeyhole className="mt-0.5 h-4 w-4 shrink-0" /> {run.publication_blocker}
        </div>
      )}

      {input?.report?.conclusion && (
        <div className="mt-4 rounded-lg border border-gold/20 bg-gold/5 p-3">
          <div className="text-[11px] font-semibold text-gold">研究结论</div>
          <Markdown className="mt-1" compact content={input.report.conclusion} />
          {input.report.findings.length > 0 && (
            <ul className="mt-2 space-y-1 text-xs text-foreground/90">
              {input.report.findings.map((finding, index) => (
                <li key={`${finding.statement}:${index}`}>• {finding.statement}</li>
              ))}
            </ul>
          )}
        </div>
      )}

      {run.result_summary && (
        <div className="mt-3">
          <div className="text-[11px] font-semibold text-muted-foreground">任务方案摘要</div>
          <Markdown className="mt-1" compact content={run.result_summary} />
        </div>
      )}

      {(input?.research_constraints?.length ?? 0) > 0 && (
        <div className="mt-4">
          <div className="text-xs font-semibold">研究约束与未知项</div>
          <div className="mt-2 space-y-2">
            {input!.research_constraints!.map((constraint) => (
              <div key={constraint.id} className="rounded-lg border border-border bg-card p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant="outline">{constraint.id}</Badge>
                  <span className="text-[11px] text-muted-foreground">
                    {constraintKindLabel[constraint.kind]}
                  </span>
                  {addressedConstraintIds.has(constraint.id) && (
                    <span className="text-[11px] text-gold">已规划处理，不代表已解决</span>
                  )}
                  {unresolvedConstraintIds.has(constraint.id) && (
                    <span className="text-[11px] text-destructive">仍未解决</span>
                  )}
                </div>
                <p className="mt-1.5 text-xs leading-5">{constraint.text}</p>
                {constraint.uncertainty && (
                  <p className="mt-1 text-[11px] text-muted-foreground">
                    不确定性：{constraint.uncertainty}
                  </p>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="mt-4 space-y-2">
        {tasks.length === 0 ? (
          <p className="text-sm text-muted-foreground">此方案没有可显示的任务候选。</p>
        ) : (
          tasks.map((task) => {
            const selectable = isWorkflowCandidateSelectable(run, task);
            const dependencyTitles = (task.dependency_candidate_ids ?? [])
              .map((id) => titleById.get(id))
              .filter((title): title is string => Boolean(title));
            const sources = task.evidence?.sources ?? [];
            return (
              <div key={task.id} className="rounded-lg border border-border bg-card p-3">
                <div className="flex items-start gap-2.5">
                  {task.status === "candidate" ? (
                    <input
                      type="checkbox"
                      className="mt-1"
                      aria-label={`选择候选任务 ${task.title}`}
                      checked={selected.has(task.id)}
                      disabled={!selectable || disabled}
                      onChange={() => onToggle(task.id)}
                    />
                  ) : (
                    <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-success" />
                  )}
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-medium">{task.title}</span>
                      <Badge variant="outline">{task.priority}</Badge>
                      {(task.tags ?? []).map((tag) => (
                        <span key={tag} className="text-[11px] text-muted-foreground">
                          #{tag}
                        </span>
                      ))}
                      {(task.blocked_by_constraint_ids?.length ?? 0) > 0 && (
                        <Badge variant="destructive">
                          受约束阻塞：{task.blocked_by_constraint_ids!.join("、")}
                        </Badge>
                      )}
                    </div>
                    {task.description && (
                      <Markdown className="mt-1" compact content={task.description} />
                    )}
                    {task.objective && (
                      <p className="mt-2 text-xs">
                        <span className="font-medium text-muted-foreground">目标：</span>
                        {task.objective}
                      </p>
                    )}
                    {task.next_step && (
                      <p className="mt-1 text-xs">
                        <span className="font-medium text-muted-foreground">立即下一步：</span>
                        {task.next_step}
                      </p>
                    )}
                    <div className="mt-2 flex flex-wrap gap-2 text-[11px] text-muted-foreground">
                      {task.suggested_owner && (
                        <span>建议负责人（未分配）：{task.suggested_owner}</span>
                      )}
                      <span>AI 建议截止：{task.due_date || "待确认"}</span>
                      <span>
                        AI 建议工时：
                        {task.estimated_minutes ? `${task.estimated_minutes} 分钟` : "待确认"}
                      </span>
                    </div>
                    {dependencyTitles.length > 0 && (
                      <p className="mt-2 text-xs text-muted-foreground">
                        前置任务：{dependencyTitles.join("、")}
                      </p>
                    )}
                    {(task.acceptance_criteria?.length ?? 0) > 0 && (
                      <div className="mt-2 text-xs">
                        <span className="font-medium text-muted-foreground">AI 建议验收标准：</span>
                        {task.acceptance_criteria!.join("；")}
                      </div>
                    )}
                    {task.risk && (
                      <p className="mt-2 text-xs text-destructive">AI 建议风险：{task.risk}</p>
                    )}
                    {task.uncertainty && (
                      <p className="mt-1 text-xs text-gold">待确认：{task.uncertainty}</p>
                    )}
                    {task.evidence?.source_quote && (
                      <blockquote className="mt-2 border-l-2 border-gold/40 pl-2 text-xs text-muted-foreground">
                        原文依据：{task.evidence.source_quote}
                      </blockquote>
                    )}
                    {sources.length > 0 && (
                      <div className="mt-2 flex flex-wrap gap-2 text-xs">
                        {sources.map((source) => (
                          <Link
                            key={`${task.id}:${source.citation_id}`}
                            to="/knowledge"
                            search={{ document: source.document_id }}
                            className="text-gold hover:underline"
                          >
                            {source.document_title}
                          </Link>
                        ))}
                      </div>
                    )}
                    {task.status === "confirmed" && (
                      <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
                        {task.task_status ? (
                          <Badge variant="outline">
                            任务状态：{taskStatusLabel(task.task_status)}
                          </Badge>
                        ) : (
                          <Badge variant="destructive">关联任务不可用</Badge>
                        )}
                        {task.project_task_id && task.task_status && (
                          <Link
                            to="/projects"
                            className="inline-flex items-center gap-1 text-gold hover:underline"
                          >
                            查看项目任务 <ExternalLink className="h-3 w-3" />
                          </Link>
                        )}
                      </div>
                    )}
                  </div>
                </div>
              </div>
            );
          })
        )}
      </div>

      {selectableTasks.length > 0 && !run.publication_blocker && (
        <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
          <span className="text-xs text-destructive">
            {selected.size > 0 ? selectionIssue : "选择任务时会自动补齐可确认的前置依赖"}
          </span>
          <Button
            size="sm"
            onClick={onConfirm}
            disabled={disabled || confirming || Boolean(selectionIssue)}
          >
            {confirming && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            确认所选任务
          </Button>
        </div>
      )}
    </div>
  );
}
