import type {
  DecisionAnalysis,
  DecisionEvidence,
  DecisionOption,
  DecisionOptionInput,
  DecisionStatus,
  ReassessmentReason,
} from "./api/client.ts";

export interface DecisionOptionDraft {
  title: string;
  description: string;
  pros: string;
  cons: string;
  tradeoffs: string;
  cost_estimate: string;
  expected_outcome: string;
  risk_level: "low" | "medium" | "high";
  reversibility: "reversible" | "irreversible";
}

export function decisionOptionDraft(option?: DecisionOption | null): DecisionOptionDraft {
  return {
    title: option?.title ?? "",
    description: option?.description ?? "",
    pros: (option?.pros ?? []).join("\n"),
    cons: (option?.cons ?? []).join("\n"),
    tradeoffs: (option?.tradeoffs ?? []).join("\n"),
    cost_estimate: option?.cost_estimate ?? "",
    expected_outcome: option?.expected_outcome ?? "",
    risk_level: (option?.risk_level ?? "medium") as "low" | "medium" | "high",
    reversibility: (option?.reversibility ?? "reversible") as "reversible" | "irreversible",
  };
}

export function decisionOptionInput(
  draft: DecisionOptionDraft,
): Omit<DecisionOptionInput, "expected_version"> {
  const lines = (value: string) =>
    value
      .split("\n")
      .map((item) => item.trim())
      .filter(Boolean);
  return {
    ...draft,
    pros: lines(draft.pros),
    cons: lines(draft.cons),
    tradeoffs: lines(draft.tradeoffs),
  };
}

const STATUS_LABELS: Record<DecisionStatus, string> = {
  open: "待决定",
  decided: "已决定",
  retrospected: "已复盘",
  archived: "已归档",
};

const REASSESSMENT_LABELS: Record<ReassessmentReason, string> = {
  evidence_revoked: "证据访问权已变化",
  evidence_stale: "证据版本已过期",
  assumption_due: "关键假设到期未确认",
  assumption_refuted: "关键假设已被推翻",
  review_overdue: "复盘日期已到",
  follow_up_overdue: "跟进事项已逾期",
  new_conflicting_evidence: "出现新的冲突证据",
};

export function decisionStatusLabel(status: DecisionStatus): string {
  return STATUS_LABELS[status];
}

export function reassessmentLabel(reason: string): string {
  return REASSESSMENT_LABELS[reason as ReassessmentReason] ?? "需要重新检查";
}

export function decisionEvidenceView(evidence: DecisionEvidence) {
  if (!evidence.current) {
    const legacy = evidence.provenance_status === "legacy_unverified";
    return {
      title: evidence.title,
      description: legacy ? evidence.content : null,
      quote: null,
      sourceTitle: null,
      openTarget: null,
      badge: legacy
        ? "未验证历史记录"
        : evidence.invalidation_reason === "evidence_stale"
          ? "证据已过期"
          : "访问权已变化",
      canUse: false,
      tone: legacy ? "neutral" : "danger",
    } as const;
  }
  return {
    title: evidence.title,
    description: evidence.content,
    quote: evidence.source_quote,
    sourceTitle: evidence.document_title,
    openTarget: evidence.open_target,
    badge:
      evidence.stance === "support"
        ? "支持证据"
        : evidence.stance === "against"
          ? "反方证据"
          : "中立证据",
    canUse: true,
    tone:
      evidence.stance === "support"
        ? "support"
        : evidence.stance === "against"
          ? "against"
          : "neutral",
  } as const;
}

export function decisionAnalysisView(analysis: DecisionAnalysis) {
  return {
    badge: analysis.redacted
      ? "AI 分析依据已失效"
      : analysis.stale
        ? "AI 分析已过期"
        : "AI 分析草稿",
    selectedOptionId: null,
    canDecideForUser: false,
    evidenceSummary: analysis.evidence_summary,
    counterargument: analysis.counterargument,
    missingInformation: analysis.missing_information,
    stale: analysis.stale,
  } as const;
}

export function canOpenDecisionControls(detail: {
  decision: { status: DecisionStatus };
  evidence: DecisionEvidence[];
  options: unknown[];
}): boolean {
  return (
    detail.decision.status === "open" &&
    detail.options.length >= 2 &&
    detail.evidence.some((item) => item.current)
  );
}

export function localDateAtNoonIso(value: string): string | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const [year, month, day] = value.split("-").map(Number);
  const parsed = new Date(year, month - 1, day, 12, 0, 0, 0);
  if (
    Number.isNaN(parsed.getTime()) ||
    parsed.getFullYear() !== year ||
    parsed.getMonth() !== month - 1 ||
    parsed.getDate() !== day
  ) {
    return null;
  }
  return parsed.toISOString();
}

export function reconcileDecisionSelection(
  selectedId: string | null,
  visibleIds: string[],
  pendingCreatedId: string | null,
): string | null {
  if (pendingCreatedId && selectedId === pendingCreatedId) return selectedId;
  if (selectedId && visibleIds.includes(selectedId)) return selectedId;
  return visibleIds[0] ?? null;
}
