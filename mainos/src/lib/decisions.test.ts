import assert from "node:assert/strict";
import test from "node:test";
import type { DecisionOption } from "./api/client.ts";

import {
  decisionAnalysisView,
  decisionEvidenceView,
  decisionOptionDraft,
  decisionOptionInput,
  decisionStatusLabel,
  localDateAtNoonIso,
  reconcileDecisionSelection,
  reassessmentLabel,
} from "./decisions.ts";

test("revoked evidence exposes no source text or decision controls", () => {
  const view = decisionEvidenceView({
    id: "e-1",
    stance: "support",
    provenance_status: "verified",
    current: false,
    invalidation_reason: "evidence_revoked",
    title: "来源已不可访问",
    content: null,
    source_quote: null,
    document_title: null,
    open_target: null,
  });
  assert.equal(view.title, "来源已不可访问");
  assert.equal(view.quote, null);
  assert.equal(view.canUse, false);
  assert.equal(JSON.stringify(view).includes("secret"), false);
});

test("stale and legacy evidence remain visibly different", () => {
  const stale = decisionEvidenceView({
    id: "e-2",
    stance: "against",
    provenance_status: "verified",
    current: false,
    invalidation_reason: "evidence_stale",
    title: "来源已过期",
    content: null,
    source_quote: null,
    document_title: null,
    open_target: null,
  });
  const legacy = decisionEvidenceView({
    id: "e-3",
    stance: "neutral",
    provenance_status: "legacy_unverified",
    current: false,
    invalidation_reason: "legacy_unverified",
    title: "旧备注",
    content: "仅作历史参考",
    source_quote: null,
    document_title: null,
    open_target: null,
  });
  assert.equal(stale.badge, "证据已过期");
  assert.equal(legacy.badge, "未验证历史记录");
  assert.equal(legacy.canUse, false);
});

test("AI draft never renders as final selection", () => {
  const view = decisionAnalysisView({
    id: "a-1",
    decision_version: 2,
    stale: false,
    execution_mode: "local",
    provider: "local",
    model: "model",
    evidence_summary: "分析",
    option_tradeoffs: [],
    counterargument: "反方",
    missing_information: [],
    citation_ids: ["e-1"],
    created_at: null,
  });
  assert.equal(view.badge, "AI 分析草稿");
  assert.equal(view.selectedOptionId, null);
  assert.equal(view.canDecideForUser, false);
});

test("redacted AI output is visibly invalid and contains no derived text", () => {
  const view = decisionAnalysisView({
    id: "a-redacted",
    decision_version: 2,
    stale: true,
    redacted: true,
    execution_mode: "local",
    provider: "local",
    model: "model",
    evidence_summary: "分析依据已不可访问或已过期",
    option_tradeoffs: [],
    counterargument: "",
    missing_information: [],
    citation_ids: [],
  });
  assert.equal(view.badge, "AI 分析依据已失效");
  assert.equal(view.evidenceSummary, "分析依据已不可访问或已过期");
});

test("status and reassessment labels are closed and actionable", () => {
  assert.equal(decisionStatusLabel("open"), "待决定");
  assert.equal(reassessmentLabel("evidence_revoked"), "证据访问权已变化");
  assert.equal(reassessmentLabel("new_conflicting_evidence"), "出现新的冲突证据");
  assert.equal(reassessmentLabel("not-real"), "需要重新检查");
});

test("decision dates fail closed instead of leaking Invalid time value", () => {
  assert.equal(localDateAtNoonIso("2026-09-10"), new Date("2026-09-10T12:00:00").toISOString());
  assert.equal(localDateAtNoonIso(""), null);
  assert.equal(localDateAtNoonIso("2026-02-31"), null);
  assert.equal(localDateAtNoonIso("not-a-date"), null);
});

test("a newly created decision remains selected while its list refresh is pending", () => {
  assert.equal(reconcileDecisionSelection("new", ["old"], "new"), "new");
  assert.equal(reconcileDecisionSelection("new", ["new", "old"], "new"), "new");
  assert.equal(reconcileDecisionSelection("missing", ["first"], null), "first");
  assert.equal(reconcileDecisionSelection(null, ["first"], null), "first");
});

test("editing an option preserves every tradeoff field", () => {
  const option = {
    id: "o-1",
    decision_id: "d-1",
    title: "原方案",
    description: "说明",
    pros: ["收益一", "收益二"],
    cons: ["代价一"],
    tradeoffs: ["速度换范围"],
    cost_estimate: "10 万",
    risk_level: "high",
    reversibility: "irreversible",
    expected_outcome: "增长",
    is_selected: false,
  } satisfies DecisionOption;
  const draft = decisionOptionDraft(option);
  const updated = decisionOptionInput({ ...draft, title: "新标题" });
  assert.deepEqual(updated.pros, option.pros);
  assert.deepEqual(updated.cons, option.cons);
  assert.deepEqual(updated.tradeoffs, option.tradeoffs);
  assert.equal(updated.cost_estimate, option.cost_estimate);
  assert.equal(updated.risk_level, option.risk_level);
  assert.equal(updated.reversibility, option.reversibility);
});
