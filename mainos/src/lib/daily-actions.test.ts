import assert from "node:assert/strict";
import test from "node:test";

import {
  actionEvidenceState,
  dismissalOptions,
  scoreReasonLines,
  type EvidenceFirstAction,
} from "./daily-actions.ts";
import type { ActionStats } from "./api/client.ts";

const action: EvidenceFirstAction = {
  status: "pending",
  can_execute: true,
  invalidation_reason: null,
  uncertainty_reason: null,
  evidence: [
    {
      document_title: "Board notes",
      source_quote: "Runway crosses the threshold in September",
      open_target: "/knowledge?document=one",
    },
  ],
  score_explanation: {
    components: { deadline: 35, type: 25, feedback: -10 },
    reasons: ["Deadline is within 3 days", "Feedback marked this as wrong priority"],
  },
};

test("actionEvidenceState trusts server execution truth and current evidence", () => {
  assert.deepEqual(actionEvidenceState(action), {
    executable: true,
    label: "1 条当前证据",
    tone: "current",
  });
  assert.deepEqual(
    actionEvidenceState({
      ...action,
      evidence: [],
      can_execute: false,
      invalidation_reason: "evidence_revoked_or_stale",
    }),
    { executable: false, label: "证据已失效或无权访问", tone: "invalid" },
  );
});

test("terminal and postponed actions do not masquerade as revoked evidence", () => {
  assert.deepEqual(actionEvidenceState({ ...action, status: "completed", can_execute: false }), {
    executable: false,
    label: "已完成",
    tone: "current",
  });
  assert.deepEqual(actionEvidenceState({ ...action, status: "postponed", can_execute: false }), {
    executable: false,
    label: "已延期",
    tone: "current",
  });
});

test("conflicts remain explicit judgment items", () => {
  assert.deepEqual(
    actionEvidenceState({
      ...action,
      uncertainty_reason: "Confirmed memories conflict and requires user judgment",
    }),
    { executable: true, label: "需要判断 · 1 条证据", tone: "judgment" },
  );
});

test("scoreReasonLines exposes bounded component adjustments without confidence ranking", () => {
  const lines = scoreReasonLines(action.score_explanation);
  assert.deepEqual(lines, ["Deadline is within 3 days", "Feedback marked this as wrong priority"]);
  assert.ok(!lines.some((line) => line.includes("confidence")));
});

test("dismissal options use the closed backend vocabulary", () => {
  assert.deepEqual(
    dismissalOptions.map((item) => item.value),
    ["not_relevant", "wrong_priority", "already_handled", "other"],
  );
});

test("action stats expose the closed dismissal reason breakdown", () => {
  const stats: ActionStats = {
    period_days: 30,
    total: 2,
    accepted: 0,
    completed: 0,
    dismissed: 2,
    postponed: 0,
    acceptance_rate: 0,
    completion_rate: 0,
    dismissal_reasons: {
      not_relevant: 1,
      wrong_priority: 1,
      already_handled: 0,
      other: 0,
    },
  };
  assert.equal(stats.dismissal_reasons.wrong_priority, 1);
});
