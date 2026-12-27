import assert from "node:assert/strict";
import test from "node:test";

import {
  isWorkflowCandidateSelectable,
  remainingWorkflowCandidateIds,
  toggleWorkflowCandidateWithDependencies,
  workflowCandidateSelectionIssue,
  workflowExecutionState,
  workflowRunStatusView,
} from "./-workflows.logic.ts";

test("disabled AI prevents the workflow request", () => {
  const state = workflowExecutionState(
    {
      mode: "disabled",
      executable: false,
      reason: "ai_disabled",
      recovery_action: "open_ai_settings",
      checked_at: "2026-09-01T00:00:00Z",
    },
    "document-1",
    "project-1",
  );

  assert.equal(state.canRun, false);
  assert.equal(state.actionTarget, "/settings?section=api");
});

test("candidate selection requires every unconfirmed dependency", () => {
  const run = {
    id: "run-1",
    organization_id: "org-1",
    workflow_type: "meeting_summary_to_tasks",
    status: "awaiting_confirmation",
    task_candidates: [
      { id: "first", status: "candidate" as const, title: "先提交材料", priority: "P0", tags: [] },
      {
        id: "second",
        status: "candidate" as const,
        title: "再执行发布",
        priority: "P1",
        tags: [],
        dependency_candidate_ids: ["first"],
      },
    ],
  };

  assert.match(workflowCandidateSelectionIssue(run, new Set(["second"])) ?? "", /先提交材料/);
  assert.equal(workflowCandidateSelectionIssue(run, new Set(["first", "second"])), null);
});

test("ready capability still requires both selections", () => {
  const capability = {
    mode: "local" as const,
    executable: true,
    reason: "ready",
    recovery_action: null,
    checked_at: "2026-09-01T00:00:00Z",
  };
  assert.equal(workflowExecutionState(capability, "", "project-1").canRun, false);
  assert.equal(workflowExecutionState(capability, "document-1", "project-1").canRun, true);
});

test("awaiting confirmation is presented as a normal pending state", () => {
  assert.deepEqual(workflowRunStatusView("awaiting_confirmation"), {
    label: "待确认",
    tone: "warning",
  });
  assert.equal(workflowRunStatusView("completed").label, "已完成");
  assert.equal(workflowRunStatusView("failed").tone, "danger");
});

test("unfinished research planning is not presented or selectable as a confirmed candidate plan", () => {
  const candidate = {
    id: "draft",
    status: "candidate" as const,
    title: "Private draft",
    priority: "P1",
    tags: [],
  };
  for (const [status, label] of [
    ["research_planning", "任务规划中"],
    ["research_retryable", "任务规划可重试"],
  ]) {
    const run = {
      id: "pending",
      organization_id: "org-1",
      workflow_type: "research_to_tasks",
      status,
      task_candidates: [candidate],
    };
    assert.equal(workflowRunStatusView(status).label, label);
    assert.equal(isWorkflowCandidateSelectable(run, candidate), false);
    assert.deepEqual(remainingWorkflowCandidateIds(run), []);
    assert.match(workflowCandidateSelectionIssue(run, new Set(["draft"])) ?? "", /规划/);
  }
});

test("confirmed candidates are removed from the next selection", () => {
  const ids = remainingWorkflowCandidateIds({
    id: "run-1",
    organization_id: "org-1",
    workflow_type: "meeting_summary_to_tasks",
    status: "awaiting_confirmation",
    task_candidates: [
      { id: "done", status: "confirmed", title: "Done", priority: "P1", tags: [] },
      { id: "next", status: "candidate", title: "Next", priority: "P2", tags: [] },
    ],
  });
  assert.deepEqual(ids, ["next"]);
});

test("blocked candidates are not selectable or included in default selection", () => {
  const run = {
    id: "run-blocked",
    organization_id: "org-1",
    workflow_type: "research_to_tasks",
    status: "awaiting_confirmation",
    task_candidates: [
      {
        id: "blocked",
        status: "candidate" as const,
        title: "等待确认发布窗口",
        priority: "P1",
        tags: [],
        blocked_by_constraint_ids: ["C1"],
      },
      { id: "ready", status: "candidate" as const, title: "整理清单", priority: "P1", tags: [] },
    ],
  };

  assert.equal(isWorkflowCandidateSelectable(run, run.task_candidates[0]), false);
  assert.deepEqual(remainingWorkflowCandidateIds(run), ["ready"]);
  assert.match(workflowCandidateSelectionIssue(run, new Set(["blocked"])) ?? "", /约束/);
});

test("selecting a dependent candidate adds its eligible dependency closure", () => {
  const run = {
    id: "run-closure",
    organization_id: "org-1",
    workflow_type: "research_to_tasks",
    status: "awaiting_confirmation",
    task_candidates: [
      { id: "first", status: "candidate" as const, title: "先核对", priority: "P0", tags: [] },
      {
        id: "second",
        status: "candidate" as const,
        title: "再发布",
        priority: "P1",
        tags: [],
        dependency_candidate_ids: ["first"],
      },
    ],
  };

  const selected = toggleWorkflowCandidateWithDependencies(run, new Set(), "second");
  assert.deepEqual([...selected], ["first", "second"]);
  assert.equal(workflowCandidateSelectionIssue(run, selected), null);

  const removed = toggleWorkflowCandidateWithDependencies(run, selected, "first");
  assert.deepEqual([...removed], []);
});

test("stale and private-publication runs cannot be confirmed", () => {
  const stale = {
    id: "stale",
    organization_id: "org-1",
    workflow_type: "research_to_tasks",
    status: "stale",
    stale_message: "来源已变化，请重新运行研究",
    task_candidates: [],
  };
  assert.match(workflowCandidateSelectionIssue(stale, new Set(["candidate"])) ?? "", /重新/);

  const privateRun = {
    id: "private",
    organization_id: "org-1",
    workflow_type: "research_to_tasks",
    status: "awaiting_confirmation",
    publication_blocker: "私有证据不能发布为组织任务",
    task_candidates: [
      {
        id: "candidate",
        status: "candidate" as const,
        title: "私有计划",
        priority: "P1",
        tags: [],
      },
    ],
  };
  assert.equal(isWorkflowCandidateSelectable(privateRun, privateRun.task_candidates[0]), false);
  assert.equal(
    workflowCandidateSelectionIssue(privateRun, new Set(["candidate"])),
    privateRun.publication_blocker,
  );
});
