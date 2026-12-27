import assert from "node:assert/strict";
import test from "node:test";

import { groupSecretaryActions, secretaryEmptyState } from "./work-secretary.ts";
import type { WorkSecretaryAction, WorkSecretaryDashboard } from "./api/client.ts";

const action = {
  id: "action-1",
  action_type: "waiting_reply",
  title: "等待客户回复",
  description: null,
  original_title: "等待客户回复",
  original_description: null,
  original_deadline: null,
  user_edited: false,
  final_score: 80,
  action_date: "2026-09-02",
  deadline: null,
  status: "pending",
  evidence: [],
  can_execute: true,
  invalidation_reason: null,
  primary_group: "waiting_replies",
  secondary_tags: ["risks"],
} satisfies WorkSecretaryAction;

test("one action appears in one primary group only", () => {
  const groups = groupSecretaryActions([action]);
  assert.equal(groups.waiting_replies.length, 1);
  assert.equal(groups.risks.length, 0);
});

test("missing confirmed memory sends the user to memory review", () => {
  const dashboard = {
    blocking_reason: "no_confirmed_memory",
    recovery_action: "review_memories",
    actions: [],
  } as unknown as WorkSecretaryDashboard;
  assert.deepEqual(secretaryEmptyState(dashboard), {
    title: "还没有可用于行动的已确认记忆",
    detail: "先审核来源提取出的候选记忆，再生成今天的工作建议。",
    actionLabel: "去审核记忆",
    actionTarget: "/memories",
  });
});
