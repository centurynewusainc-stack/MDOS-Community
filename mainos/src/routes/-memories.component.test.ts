/// <reference types="node" />

import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { after, afterEach } from "node:test";
import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { createServer, type Plugin } from "vite";

import type { Memory } from "../lib/api/client";

const { JSDOM } = createRequire(import.meta.url)("jsdom") as {
  JSDOM: new (...args: any[]) => any;
};
const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', {
  url: "http://localhost/memories",
});
Object.assign(globalThis, {
  window: dom.window,
  document: dom.window.document,
  HTMLElement: dom.window.HTMLElement,
  Event: dom.window.Event,
  MouseEvent: dom.window.MouseEvent,
  IS_REACT_ACT_ENVIRONMENT: true,
});
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });

const mocks: Plugin = {
  name: "memories-component-boundaries",
  enforce: "pre",
  resolveId(source) {
    const ids: Record<string, string> = {
      "@tanstack/react-router": "\0memories-router",
      "@/components/os/Sidebar": "\0memories-sidebar",
      "@/components/os/TopBar": "\0memories-topbar",
      "@/lib/auth/AuthProvider": "\0memories-auth",
      "@/lib/api/client": "\0memories-api",
      sonner: "\0memories-sonner",
    };
    return ids[source];
  },
  load(id) {
    if (id === "\0memories-router")
      return 'import React from "react"; export const createFileRoute = () => (config) => config; export const useRouter = () => ({ navigate() {} }); export const Link = ({to, search, children, ...props}) => React.createElement("a", {href: to + "?" + new URLSearchParams(search), onClick: (event) => { event.preventDefault(); window.__MEMORY_NAVIGATION__ = {to, search}; }, ...props}, children);';
    if (id === "\0memories-sidebar") return "export const Sidebar = () => null;";
    if (id === "\0memories-topbar") return "export const TopBar = () => null;";
    if (id === "\0memories-auth") return "export const useAuth = () => window.__MEMORIES_AUTH__;";
    if (id === "\0memories-api")
      return "export const memoryAPI = new Proxy({}, { get: (_target, key) => (...args) => window.__MEMORIES_API__[key](...args) });";
    if (id === "\0memories-sonner") return "export const toast = { success() {}, error() {} };";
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
const { CandidateCard } = await vite.ssrLoadModule("/src/routes/memories.tsx");
let mounted: Root | null = null;

const memory: Memory = {
  id: "memory-1",
  memory_type: "promise",
  title: "Alpha deadline",
  content: "Alpha delivery is due Monday",
  confidence: 0.94,
  status: "candidate",
  can_confirm: true,
  evidence: [
    {
      document_id: "document-1",
      document_title: "Alpha plan",
      document_version: 2,
      document_content_hash: "a".repeat(64),
      index_generation: "generation-2",
      source_quote: "Alpha delivery is due Monday.",
      quote_start: 0,
      quote_end: 29,
      quote_hash: "b".repeat(64),
      is_current: true,
      open_target: "/knowledge?document=document-1",
    },
  ],
  conflicts: [
    {
      memory_id: "memory-2",
      title: "Alpha deadline",
      content: "Alpha delivery is due Friday",
      evidence: [
        {
          document_id: "document-2",
          document_title: "Revised Alpha plan",
          document_version: 1,
          document_content_hash: "c".repeat(64),
          index_generation: "generation-1",
          source_quote: "Alpha delivery is due Friday.",
          quote_start: 0,
          quote_end: 29,
          quote_hash: "d".repeat(64),
          is_current: true,
          open_target: "/knowledge?document=document-2",
        },
      ],
    },
  ],
};

async function render(candidate: Memory, onConfirm = () => {}) {
  const container = document.getElementById("root")!;
  await act(async () => {
    mounted = createRoot(container);
    mounted.render(
      React.createElement(CandidateCard, {
        memory: candidate,
        selected: false,
        acting: false,
        onToggleSelect() {},
        onConfirm,
        onReject() {},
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

test("candidate card renders evidence links and both sides of a contradiction", async () => {
  await render(memory);
  assert.match(document.body.textContent ?? "", /Alpha delivery is due Monday\./);
  assert.match(document.body.textContent ?? "", /Alpha delivery is due Friday/);
  assert.match(document.body.textContent ?? "", /存在矛盾/);
  const targets = [...document.querySelectorAll<HTMLAnchorElement>("a")].map((link) =>
    link.getAttribute("href"),
  );
  assert.deepEqual(targets, ["/knowledge?document=document-1", "/knowledge?document=document-2"]);
  await act(async () => document.querySelector<HTMLAnchorElement>("a")!.click());
  assert.deepEqual(
    (window as unknown as { __MEMORY_NAVIGATION__: unknown }).__MEMORY_NAVIGATION__,
    { to: "/knowledge", search: { document: "document-1" } },
  );
});

test("candidate card disables confirmation when evidence is stale", async () => {
  let confirmations = 0;
  await render(
    {
      ...memory,
      can_confirm: false,
      evidence: [{ ...memory.evidence[0], is_current: false }],
    },
    () => {
      confirmations += 1;
    },
  );
  const confirm = [...document.querySelectorAll<HTMLButtonElement>("button")].find((button) =>
    button.textContent?.includes("确认"),
  );
  assert.equal(confirm?.disabled, true);
  assert.match(document.body.textContent ?? "", /证据已过期/);
  confirm?.click();
  assert.equal(confirmations, 0);
});
