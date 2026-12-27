import assert from "node:assert/strict";
import test from "node:test";

import {
  presentWorkSecretaryPreparation,
  presentWorkSecretaryPreparationFailure,
} from "./work-secretary-preparation.ts";
import type { WorkSecretaryPreparation } from "./api/client.ts";

const base: WorkSecretaryPreparation = {
  preparation_id: "prep-1",
  stage: "ready",
  document_count: 4,
  index_scheduled_count: 0,
  index_active_count: 0,
  index_failed_count: 0,
  analysis_scheduled_count: 0,
  analysis_active_count: 0,
  analysis_failed_count: 0,
  analysis_ready_count: 4,
  review_required_count: 0,
  confirmed_memory_count: 8,
  blockers: [],
  failures: [],
};

test("presents indexing progress without claiming the secretary is ready", () => {
  const result = presentWorkSecretaryPreparation({
    ...base,
    stage: "indexing",
    index_scheduled_count: 3,
  });

  assert.equal(result.title, "正在建立文档索引");
  assert.match(result.detail, /3/);
  assert.equal(result.tone, "progress");
});

test("makes review a required user step", () => {
  const result = presentWorkSecretaryPreparation({
    ...base,
    stage: "review_required",
    review_required_count: 6,
  });

  assert.equal(result.actionLabel, "审核候选记忆");
  assert.equal(result.actionTarget, "/memories");
  assert.match(result.detail, /6/);
});

test("reports failed attempts as explicit recovery work", () => {
  const result = presentWorkSecretaryPreparation({
    ...base,
    stage: "failed",
    index_failed_count: 1,
    analysis_failed_count: 2,
    blockers: ["index_retry_required", "analysis_retry_required"],
  });

  assert.equal(result.title, "有 3 个处理项需要处理");
  assert.equal(result.tone, "danger");
  assert.equal(result.actionTarget, "/memories");
});

test("tells the user to split documents when every failure is oversized", () => {
  const result = presentWorkSecretaryPreparation({
    ...base,
    stage: "failed",
    analysis_failed_count: 1,
    blockers: ["analysis_retry_required"],
    failures: [
      {
        document_id: "doc-1",
        document_title: "long-plan.md",
        stage: "analysis",
        error_code: "analysis_input_too_large",
        retryable: false,
      },
    ],
  });

  assert.match(result.title, /拆分/);
  assert.doesNotMatch(result.title, /重试/);
  assert.match(result.detail, /32,000/);
  assert.equal(result.actionTarget, "/knowledge");
});

test("does not call a zero-candidate analysis ready", () => {
  const result = presentWorkSecretaryPreparation({
    ...base,
    stage: "blocked",
    confirmed_memory_count: 0,
    blockers: ["no_confirmed_memory"],
  });

  assert.equal(result.title, "暂时没有可用于建议的确认记忆");
  assert.equal(result.actionTarget, "/knowledge");
});

test("explains an oversized analysis failure as split-required rather than retryable", () => {
  const result = presentWorkSecretaryPreparationFailure({
    document_id: "doc-1",
    document_title: "long-plan.md",
    stage: "analysis",
    error_code: "analysis_input_too_large",
    retryable: true,
  });

  assert.match(result.detail, /32,000/);
  assert.match(result.detail, /拆分/);
  assert.equal(result.canRetry, false);
  assert.equal(result.actionLabel, "请拆分文档");
});

test("explains invalid memory evidence as unsaved and retryable", () => {
  const result = presentWorkSecretaryPreparationFailure({
    document_id: "doc-1",
    document_title: "status.md",
    stage: "analysis",
    error_code: "memory_evidence_invalid",
    retryable: true,
  });

  assert.equal(result.detail, "AI 原文引用未通过验证，未保存，请重试。");
  assert.equal(result.canRetry, true);
  assert.equal(result.actionLabel, "重试");
});
