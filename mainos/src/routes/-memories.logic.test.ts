/// <reference types="node" />

import assert from "node:assert/strict";
import test from "node:test";

import type { Memory } from "../lib/api/client";
import {
  evidenceDocumentTarget,
  memoryEmptyState,
  memoryCanConfirm,
  runCandidateActionAndRefresh,
  selectableCandidateIds,
} from "./-memories.logic.ts";

test("pipeline failure wins over generic empty state", () => {
  const state = memoryEmptyState({
    source_count: 1,
    parse_pending_count: 0,
    index_pending_count: 0,
    analysis_pending_count: 0,
    candidate_count: 0,
    confirmed_count: 0,
    parse_failed_count: 0,
    index_failed_count: 2,
    analysis_failed_count: 0,
    failed_count: 2,
    blocking_reason: "pipeline_failed",
    recovery_action: "review_failures",
    ai_reason: "ready",
    checked_at: "2026-09-01T00:00:00Z",
    last_activity_at: null,
  });

  assert.equal(state.code, "index_failed");
  assert.equal(state.action, "retry_indexing");
});

const currentMemory = {
  id: "memory-current",
  memory_type: "fact",
  title: "Current fact",
  content: "Alpha is green",
  confidence: 0.91,
  status: "candidate",
  can_confirm: true,
  evidence: [
    {
      document_id: "document-1",
      document_title: "Alpha status",
      document_version: 3,
      document_content_hash: "a".repeat(64),
      index_generation: "generation-3",
      source_quote: "Alpha is green.",
      quote_start: 0,
      quote_end: 15,
      quote_hash: "b".repeat(64),
      is_current: true,
      open_target: "/knowledge?document=document-1",
    },
  ],
  conflicts: [],
} satisfies Memory;

test("confirmation requires visible current evidence and server permission", () => {
  assert.equal(memoryCanConfirm(currentMemory), true);
  assert.equal(
    memoryCanConfirm({
      ...currentMemory,
      id: "memory-stale",
      can_confirm: false,
      evidence: [{ ...currentMemory.evidence[0], is_current: false }],
    }),
    false,
  );
  assert.equal(memoryCanConfirm({ ...currentMemory, evidence: [] }), false);
});

test("bulk confirmation excludes stale candidates", () => {
  const stale = {
    ...currentMemory,
    id: "memory-stale",
    can_confirm: false,
    evidence: [{ ...currentMemory.evidence[0], is_current: false }],
  };
  assert.deepEqual(selectableCandidateIds([currentMemory, stale]), ["memory-current"]);
});

test("document target comes from server-owned evidence context", () => {
  assert.equal(evidenceDocumentTarget(currentMemory.evidence[0]), "/knowledge?document=document-1");
  assert.equal(
    evidenceDocumentTarget({ ...currentMemory.evidence[0], open_target: "https://evil.test/" }),
    null,
  );
});

for (const actionName of ["confirm", "reject"]) {
  test(`${actionName} refreshes from server truth after the mutation`, async () => {
    const calls: string[] = [];
    const result = await runCandidateActionAndRefresh(
      async () => {
        calls.push(actionName);
        return actionName;
      },
      async () => {
        calls.push("refresh");
      },
    );
    assert.equal(result, actionName);
    assert.deepEqual(calls, [actionName, "refresh"]);
  });
}
