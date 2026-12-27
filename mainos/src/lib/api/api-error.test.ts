import assert from "node:assert/strict";
import test from "node:test";

import { APIError, parseAPIErrorPayload } from "./client.ts";

test("business error envelope keeps code and recovery action", () => {
  const error = parseAPIErrorPayload(
    {
      error: {
        code: "ai_disabled",
        message: "当前组织已禁用 AI",
        recovery_action: "open_ai_settings",
      },
    },
    409,
  );

  assert.ok(error instanceof APIError);
  assert.equal(error.message, "当前组织已禁用 AI");
  assert.equal(error.code, "ai_disabled");
  assert.equal(error.recoveryAction, "open_ai_settings");
  assert.equal(error.status, 409);
});

test("legacy detail remains readable", () => {
  const error = parseAPIErrorPayload({ detail: "Document not found" }, 404);
  assert.equal(error.message, "Document not found");
  assert.equal(error.code, null);
});

test("research job errors retain the durable recovery identity", () => {
  const error = parseAPIErrorPayload(
    {
      detail: {
        code: "research_retry_required",
        message: "研究可继续",
        retryable: true,
        research_job_id: "research-1",
      },
    },
    503,
  );
  assert.equal(error.researchJobId, "research-1");
  assert.equal(error.retryable, true);
});

test("workflow recovery detail preserves actionable message and retryability", () => {
  const error = parseAPIErrorPayload(
    {
      detail: {
        code: "research_task_in_progress",
        message: "任务规划仍在处理中，请稍后继续。",
        workflow_id: "run-1",
        retryable: true,
      },
    },
    409,
  );
  assert.equal(error.message, "任务规划仍在处理中，请稍后继续。");
  assert.equal(error.code, "research_task_in_progress");
  assert.equal(error.retryable, true);
  assert.equal(error.workflowId, "run-1");
});

test("capacity detail displays the supplied split guidance instead of generic status", () => {
  const error = parseAPIErrorPayload(
    {
      detail: {
        code: "research_task_capacity_requires_split",
        message: "需要 7 个串行阶段，当前上限 6 个任务，请拆分研究问题。",
        required_stages: 7,
        maximum_tasks: 6,
      },
    },
    422,
  );
  assert.match(error.message, /7.*6.*拆分/);
  assert.equal(error.code, "research_task_capacity_requires_split");
});
