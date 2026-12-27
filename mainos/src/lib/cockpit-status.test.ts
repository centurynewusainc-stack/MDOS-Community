import assert from "node:assert/strict";
import test from "node:test";

import { cockpitHeroCopy } from "./cockpit-status.ts";

test("disabled AI is never presented as running", () => {
  const copy = cockpitHeroCopy({
    aiLabel: "AI 已禁用",
    documentCount: 0,
    messageCount: 0,
    insightCount: 0,
  });

  assert.equal(copy.badge, "AI 已禁用 · 知识库 0 篇");
  assert.doesNotMatch(copy.summary, /提炼出 3|运行中/);
  assert.match(copy.summary, /还没有/);
});

test("insight summary uses the real returned count", () => {
  const copy = cockpitHeroCopy({
    aiLabel: "本地模型可用",
    documentCount: 7,
    messageCount: 12,
    insightCount: 2,
  });

  assert.equal(copy.badge, "本地模型可用 · 知识库 7 篇");
  assert.match(copy.summary, /2 项/);
  assert.doesNotMatch(copy.summary, /3 项/);
});
