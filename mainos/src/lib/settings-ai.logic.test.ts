import assert from "node:assert/strict";
import test from "node:test";

import { parseSettingsSearch, resolveSettingsSection } from "./settings-ai.logic.ts";

test("AI recovery search opens the existing AI execution section for admins", () => {
  assert.deepEqual(parseSettingsSearch({ section: "api" }), { section: "api" });
  assert.equal(resolveSettingsSection("api", true), "api");
});

test("unknown or unauthorized settings sections fail closed to profile", () => {
  assert.deepEqual(parseSettingsSearch({ section: "ai" }), { section: undefined });
  assert.equal(resolveSettingsSection("api", false), "profile");
  assert.equal(resolveSettingsSection("unknown", true), "profile");
});
