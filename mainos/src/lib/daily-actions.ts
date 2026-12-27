export type EvidenceTone = "current" | "judgment" | "invalid";

export interface EvidenceFirstAction {
  status: string;
  can_execute: boolean;
  invalidation_reason?: string | null;
  uncertainty_reason?: string | null;
  evidence: Array<{
    document_title: string;
    source_quote: string;
    open_target: string;
  }>;
  score_explanation?: {
    components?: Record<string, number>;
    reasons?: string[];
  } | null;
}

export const dismissalOptions = [
  { value: "not_relevant", label: "与当前目标无关" },
  { value: "wrong_priority", label: "优先级不合适" },
  { value: "already_handled", label: "已经处理" },
  { value: "other", label: "其他原因" },
] as const;

export type DismissalCategory = (typeof dismissalOptions)[number]["value"];

export function actionEvidenceState(action: EvidenceFirstAction): {
  executable: boolean;
  label: string;
  tone: EvidenceTone;
} {
  if (action.invalidation_reason || action.evidence.length === 0) {
    return {
      executable: false,
      label: "证据已失效或无权访问",
      tone: "invalid",
    };
  }
  if (!action.can_execute) {
    const lifecycleLabels: Record<string, string> = {
      postponed: "已延期",
      dismissed: "已驳回",
      completed: "已完成",
    };
    return {
      executable: false,
      label: lifecycleLabels[action.status] ?? "当前状态不可操作",
      tone: "current",
    };
  }
  const evidenceLabel = `${action.evidence.length} 条当前证据`;
  if (action.uncertainty_reason) {
    return {
      executable: true,
      label: `需要判断 · ${action.evidence.length} 条证据`,
      tone: "judgment",
    };
  }
  return { executable: true, label: evidenceLabel, tone: "current" };
}

export function scoreReasonLines(explanation: EvidenceFirstAction["score_explanation"]): string[] {
  return (explanation?.reasons ?? []).filter(
    (reason): reason is string => typeof reason === "string" && reason.trim().length > 0,
  );
}
