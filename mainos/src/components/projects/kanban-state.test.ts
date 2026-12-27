import assert from "node:assert/strict";
import test from "node:test";

import { applyDragPlan, planTaskDrop, rollbackDragPlan } from "./kanban-state.ts";

const tasks = [
  { id: "a", status: "todo", order_index: 0, title: "A" },
  { id: "b", status: "doing", order_index: 0, title: "B" },
  { id: "c", status: "doing", order_index: 1, title: "C" },
];

test("cross-lane drop computes the new target order", () => {
  const plan = planTaskDrop(tasks, "a", "doing", 1);
  const next = applyDragPlan(tasks, plan);

  assert.deepEqual(
    next.filter((task) => task.status === "doing").map((task) => task.id),
    ["b", "a", "c"],
  );
  assert.deepEqual(plan.targetLaneIds, ["b", "a", "c"]);
});

test("failed cross-lane status update restores the original board", () => {
  const plan = planTaskDrop(tasks, "a", "done", 0);
  assert.deepEqual(rollbackDragPlan(applyDragPlan(tasks, plan), plan), tasks);
});

test("same-lane reorder does not require a status mutation", () => {
  const plan = planTaskDrop(tasks, "c", "doing", 0);
  assert.equal(plan.statusChanged, false);
  assert.deepEqual(plan.targetLaneIds, ["c", "b"]);
});
