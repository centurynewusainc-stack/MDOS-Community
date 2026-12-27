import type { AICapabilitySnapshot } from "@/lib/api/client";
import type { WorkflowRun } from "@/lib/api/client";

export interface WorkflowExecutionState {
  canRun: boolean;
  reason: string | null;
  actionTarget: string | null;
}

export interface WorkflowRunStatusView {
  label: string;
  tone: "success" | "warning" | "danger";
}

export function workflowRunStatusView(status: string): WorkflowRunStatusView {
  if (status === "completed") return { label: "已完成", tone: "success" };
  if (status === "awaiting_confirmation") return { label: "待确认", tone: "warning" };
  if (status === "research_planning") return { label: "任务规划中", tone: "warning" };
  if (status === "research_retryable") return { label: "任务规划可重试", tone: "warning" };
  if (status === "stale") return { label: "来源已变化", tone: "danger" };
  return { label: "失败", tone: "danger" };
}

export function isResearchPlanningPending(status: string): boolean {
  return status === "research_planning" || status === "research_retryable";
}

export function isWorkflowCandidateSelectable(
  run: WorkflowRun,
  candidate: NonNullable<WorkflowRun["task_candidates"]>[number],
): boolean {
  return (
    run.status !== "stale" &&
    !isResearchPlanningPending(run.status) &&
    !run.publication_blocker &&
    candidate.status === "candidate" &&
    (candidate.blocked_by_constraint_ids?.length ?? 0) === 0
  );
}

export function remainingWorkflowCandidateIds(run: WorkflowRun): string[] {
  return (run.task_candidates ?? run.result_tasks ?? [])
    .filter((candidate) => isWorkflowCandidateSelectable(run, candidate))
    .map((candidate) => candidate.id);
}

export function toggleWorkflowCandidateWithDependencies(
  run: WorkflowRun,
  current: Set<string>,
  candidateId: string,
): Set<string> {
  const candidates = run.task_candidates ?? run.result_tasks ?? [];
  const byId = new Map(candidates.map((candidate) => [candidate.id, candidate]));
  const next = new Set(current);

  if (next.has(candidateId)) {
    const remove = new Set([candidateId]);
    let changed = true;
    while (changed) {
      changed = false;
      for (const candidate of candidates) {
        if (
          next.has(candidate.id) &&
          (candidate.dependency_candidate_ids ?? []).some((dependencyId) =>
            remove.has(dependencyId),
          ) &&
          !remove.has(candidate.id)
        ) {
          remove.add(candidate.id);
          changed = true;
        }
      }
    }
    remove.forEach((id) => next.delete(id));
    return next;
  }

  const visiting = new Set<string>();
  const addWithDependencies = (id: string) => {
    if (visiting.has(id)) return;
    visiting.add(id);
    const candidate = byId.get(id);
    if (candidate && isWorkflowCandidateSelectable(run, candidate)) {
      for (const dependencyId of candidate.dependency_candidate_ids ?? []) {
        addWithDependencies(dependencyId);
      }
      next.add(id);
    }
    visiting.delete(id);
  };
  addWithDependencies(candidateId);
  return next;
}

export function workflowCandidateSelectionIssue(
  run: WorkflowRun,
  selectedIds: Set<string>,
): string | null {
  if (isResearchPlanningPending(run.status)) return "任务规划尚未完成，请继续规划后再确认";
  if (run.status === "stale") return run.stale_message || "研究来源已变化，请重新运行研究";
  if (run.publication_blocker) return run.publication_blocker;
  if (selectedIds.size === 0) return "请至少选择一个候选任务";
  const candidates = run.task_candidates ?? run.result_tasks ?? [];
  const byId = new Map(candidates.map((candidate) => [candidate.id, candidate]));
  const confirmed = new Set(
    candidates
      .filter((candidate) => candidate.status === "confirmed")
      .map((candidate) => candidate.id),
  );
  for (const candidateId of selectedIds) {
    const candidate = byId.get(candidateId);
    if (!candidate) return "候选任务已变化，请刷新后重试";
    if ((candidate.blocked_by_constraint_ids?.length ?? 0) > 0) {
      return `“${candidate.title}”仍受研究约束阻塞，暂不可确认`;
    }
    if (candidate.status !== "candidate") return `“${candidate.title}”已不是待确认候选`;
    for (const dependencyId of candidate.dependency_candidate_ids ?? []) {
      if (selectedIds.has(dependencyId) || confirmed.has(dependencyId)) continue;
      const dependency = byId.get(dependencyId);
      if (!dependency) return `“${candidate.title}”的前置任务已失效`;
      if (!isWorkflowCandidateSelectable(run, dependency)) {
        return `“${candidate.title}”依赖“${dependency.title}”，但该前置任务当前不可确认`;
      }
      return `“${candidate.title}”依赖“${dependency.title}”，请一并选择`;
    }
  }
  return null;
}

export function workflowExecutionState(
  capability: AICapabilitySnapshot | null,
  documentId: string,
  projectId: string,
): WorkflowExecutionState {
  if (!capability) {
    return { canRun: false, reason: "正在检测 AI 能力", actionTarget: null };
  }
  if (!capability.executable) {
    return {
      canRun: false,
      reason: capability.reason,
      actionTarget:
        capability.recovery_action === "open_ai_settings" ? "/settings?section=api" : null,
    };
  }
  if (!documentId || !projectId) {
    return { canRun: false, reason: "请选择文档和目标项目", actionTarget: null };
  }
  return { canRun: true, reason: null, actionTarget: null };
}
