/// <reference types="node" />

import assert from "node:assert/strict";
import test, { after } from "node:test";
import { fileURLToPath } from "node:url";

import { createServer } from "vite";

const rootDir = fileURLToPath(new URL("../..", import.meta.url));
const vite = await createServer({
  root: rootDir,
  configFile: false,
  appType: "custom",
  logLevel: "silent",
  server: { middlewareMode: true, hmr: false, watch: null },
  resolve: { alias: { "@": fileURLToPath(new URL("../../src", import.meta.url)) } },
});
const { emailAPI, calendarAPI, localContinuityAPI, continuityAPI } =
  await vite.ssrLoadModule("/src/lib/api/client.ts");
after(async () => vite.close());

test("Stage E browser client can read and analyze but cannot mutate provider mail", () => {
  assert.equal(typeof emailAPI.listMessages, "function");
  assert.equal(typeof emailAPI.getMessage, "function");
  assert.equal(typeof emailAPI.getThread, "function");
  assert.equal(typeof emailAPI.analyzeMessage, "function");
  for (const method of ["send", "reply", "archive", "deleteMessage", "move", "markRead"]) {
    assert.equal(emailAPI[method], undefined, `${method} must not be exposed`);
  }
});

test("Stage E browser client can read and analyze but cannot mutate provider calendar", () => {
  assert.equal(typeof calendarAPI.listEvents, "function");
  assert.equal(typeof calendarAPI.getEvent, "function");
  assert.equal(typeof calendarAPI.analyzeEvent, "function");
  for (const method of [
    "createEvent",
    "updateEvent",
    "cancelEvent",
    "acceptEvent",
    "declineEvent",
  ]) {
    assert.equal(calendarAPI[method], undefined, `${method} must not be exposed`);
  }
});

test("local Mac browser client exposes only permission, scope and read-only sync controls", () => {
  assert.equal(typeof localContinuityAPI.status, "function");
  assert.equal(typeof localContinuityAPI.connect, "function");
  assert.equal(typeof localContinuityAPI.preview, "function");
  assert.equal(typeof localContinuityAPI.requestPermission, "function");
  assert.equal(typeof localContinuityAPI.channels, "function");
  assert.equal(typeof localContinuityAPI.setChannelEnabled, "function");
  assert.equal(typeof localContinuityAPI.rescanChannel, "function");
  for (const method of [
    "send",
    "reply",
    "move",
    "delete",
    "createEvent",
    "updateEvent",
    "completeReminder",
  ]) {
    assert.equal(localContinuityAPI[method], undefined, `${method} must not be exposed`);
  }
  assert.equal(typeof continuityAPI.syncAccount, "function");
});
