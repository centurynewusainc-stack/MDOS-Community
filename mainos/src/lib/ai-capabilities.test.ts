import assert from "node:assert/strict";
import test from "node:test";

import { presentAICapability } from "./ai-capabilities.ts";

test("disabled mode points to settings instead of execution", () => {
  const view = presentAICapability({
    mode: "disabled",
    executable: false,
    reason: "ai_disabled",
    recovery_action: "open_ai_settings",
    checked_at: "2026-09-01T00:00:00Z",
  });

  assert.equal(view.actionTarget, "/settings?section=api");
  assert.equal(view.actionLabel, "配置 AI");
  assert.equal(view.tone, "disabled");
});

test("unavailable local model offers a retry", () => {
  const view = presentAICapability({
    mode: "local",
    executable: false,
    reason: "local_ai_unavailable",
    recovery_action: "retry_later",
    checked_at: "2026-09-01T00:00:00Z",
  });

  assert.equal(view.label, "本地模型暂时不可用");
  assert.equal(view.actionLabel, "重新检测");
  assert.equal(view.actionTarget, null);
});

test("ready MDOS plan is presented as executable", () => {
  const view = presentAICapability({
    mode: "mdos_cloud",
    executable: true,
    reason: "ready",
    recovery_action: null,
    checked_at: "2026-09-01T00:00:00Z",
  });

  assert.equal(view.label, "MDOS AI 套餐可用");
  assert.equal(view.tone, "ready");
});
