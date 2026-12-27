/// <reference types="node" />

import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { after, afterEach } from "node:test";
import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { createServer, type Plugin } from "vite";

import type { DailyAction } from "../lib/api/client";

const { JSDOM } = createRequire(import.meta.url)("jsdom") as {
  JSDOM: new (...args: any[]) => any;
};
const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', {
  url: "http://localhost/daily",
});
Object.assign(globalThis, {
  window: dom.window,
  document: dom.window.document,
  HTMLElement: dom.window.HTMLElement,
  Event: dom.window.Event,
  MouseEvent: dom.window.MouseEvent,
  IS_REACT_ACT_ENVIRONMENT: true,
});
Object.defineProperty(globalThis, "navigator", {
  value: dom.window.navigator,
  configurable: true,
});

const mocks: Plugin = {
  name: "daily-component-boundaries",
  enforce: "pre",
  resolveId(source) {
    const ids: Record<string, string> = {
      "@tanstack/react-router": "\0daily-router",
      "@/lib/auth/AuthProvider": "\0daily-auth",
      "@/lib/api/client": "\0daily-api",
      sonner: "\0daily-sonner",
    };
    return ids[source];
  },
  load(id) {
    if (id === "\0daily-router")
      return `
        import React from "react";
        export const createFileRoute = () => (config) => config;
        export const Link = ({ to, search, children, ...props }) => React.createElement("a", { href: to + (search ? "?" + new URLSearchParams(search) : ""), onClick: (event) => { event.preventDefault(); window.__DAILY_NAVIGATION__ = { to, search }; }, ...props }, children);
      `;
    if (id === "\0daily-auth") return "export const useAuth = () => ({ org: null });";
    if (id === "\0daily-api") return "export const dailyActionAPI = {};";
    if (id === "\0daily-sonner") return "export const toast = { success() {}, error() {} };";
  },
};

const rootDir = fileURLToPath(new URL("../..", import.meta.url));
const vite = await createServer({
  root: rootDir,
  configFile: false,
  appType: "custom",
  logLevel: "silent",
  server: { middlewareMode: true, hmr: false, watch: null },
  ssr: { noExternal: ["@tanstack/react-router"] },
  resolve: { alias: { "@": fileURLToPath(new URL("../../src", import.meta.url)) } },
  plugins: [mocks, react()],
});
const { EvidenceActionCard } = await vite.ssrLoadModule("/src/routes/daily.tsx");
let mounted: Root | null = null;

const currentAction: DailyAction = {
  id: "action-1",
  action_type: "decision",
  title: "My edited delivery decision",
  description: "Review both confirmed deadlines",
  original_title: "System delivery decision",
  original_description: "Two confirmed memories conflict",
  original_deadline: null,
  user_edited: true,
  final_score: 81,
  score_explanation: {
    components: { deadline: 35, type: 25, risk: 20 },
    reasons: ["Confirmed evidence conflicts"],
  },
  uncertainty_reason: "Confirmed memories conflict and requires user judgment",
  action_date: "2026-08-26",
  deadline: null,
  status: "pending",
  feedback_category: null,
  postponed_until: null,
  evidence: [
    {
      memory_id: "memory-1",
      memory_evidence_id: "evidence-1",
      document_id: "document-1",
      document_title: "Alpha plan",
      source_quote: "Alpha delivery is due Monday.",
      document_version: 2,
      index_generation: "generation-2",
      open_target: "/knowledge?document=document-1",
    },
    {
      memory_id: "memory-2",
      memory_evidence_id: "evidence-2",
      document_id: "document-2",
      document_title: "Revised Alpha plan",
      source_quote: "Alpha delivery is due Friday.",
      document_version: 1,
      index_generation: "generation-1",
      open_target: "/knowledge?document=document-2",
    },
  ],
  can_execute: true,
  invalidation_reason: null,
};

async function render(action: DailyAction) {
  const container = document.getElementById("root")!;
  await act(async () => {
    mounted = createRoot(container);
    mounted.render(
      React.createElement(EvidenceActionCard, {
        action,
        rank: 1,
        busy: false,
        onAccept() {},
        onComplete() {},
        onDismiss() {},
        onPostpone() {},
        onEdit() {},
      }),
    );
  });
}

afterEach(async () => {
  if (mounted) await act(async () => mounted?.unmount());
  mounted = null;
  document.body.innerHTML = '<div id="root"></div>';
});
after(async () => {
  await vite.close();
  dom.window.close();
});

test("evidence card presents both conflict sides and preserves the system suggestion", async () => {
  await render(currentAction);
  const text = document.body.textContent ?? "";
  assert.match(text, /需要你判断/);
  assert.match(text, /Alpha delivery is due Monday/);
  assert.match(text, /Alpha delivery is due Friday/);
  assert.match(text, /查看系统原建议/);
  assert.match(text, /My edited delivery decision/);
  const targets = [...document.querySelectorAll<HTMLAnchorElement>("a")].map((link) =>
    link.getAttribute("href"),
  );
  assert.deepEqual(targets, ["/knowledge?document=document-1", "/knowledge?document=document-2"]);
  await act(async () => document.querySelector<HTMLAnchorElement>("a")!.click());
  assert.deepEqual((window as unknown as { __DAILY_NAVIGATION__: unknown }).__DAILY_NAVIGATION__, {
    to: "/knowledge",
    search: { document: "document-1" },
  });
});

test("revoked evidence is redacted and exposes no mutation controls", async () => {
  await render({
    ...currentAction,
    title: "证据已失效或无权访问",
    description: null,
    original_title: null,
    original_description: null,
    user_edited: false,
    uncertainty_reason: null,
    evidence: [],
    can_execute: false,
    invalidation_reason: "evidence_revoked_or_stale",
  });
  const text = document.body.textContent ?? "";
  assert.match(text, /证据已失效或无权访问/);
  assert.match(text, /不可执行/);
  assert.doesNotMatch(text, /接受|完成|延后|忽略|修改/);
  assert.equal(document.querySelectorAll("a").length, 0);
});
