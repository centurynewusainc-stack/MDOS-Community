/// <reference types="node" />

import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { after, afterEach } from "node:test";
import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { createServer, type Plugin } from "vite";

import type { AIExecutionMode } from "../../lib/api/client";

const { JSDOM } = createRequire(import.meta.url)("jsdom") as {
  JSDOM: new (...args: any[]) => any;
};
const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', {
  url: "http://localhost/",
});
Object.assign(globalThis, {
  window: dom.window,
  document: dom.window.document,
  HTMLElement: dom.window.HTMLElement,
  Event: dom.window.Event,
  IS_REACT_ACT_ENVIRONMENT: true,
});
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
dom.window.HTMLElement.prototype.scrollIntoView = () => {};

const mocks: Plugin = {
  name: "ai-panel-test-boundaries",
  enforce: "pre",
  resolveId(source) {
    if (
      source === "@/lib/auth/AuthProvider" ||
      source.endsWith("/src/lib/auth/AuthProvider") ||
      source.endsWith("/src/lib/auth/AuthProvider.tsx")
    )
      return "\0ai-auth";
    if (
      source === "@/lib/api/client" ||
      source.endsWith("/src/lib/api/client") ||
      source.endsWith("/src/lib/api/client.ts")
    )
      return "\0ai-api";
    const ids: Record<string, string> = {
      "@tanstack/react-router": "\0ai-router",
      "@/components/ui/Markdown": "\0ai-markdown",
      sonner: "\0ai-sonner",
    };
    return ids[source];
  },
  load(id) {
    if (id === "\0ai-router") return "export const useRouter = () => window.__AI_ROUTER__;";
    if (id === "\0ai-auth") return "export const useAuth = () => window.__AI_AUTH__;";
    if (id === "\0ai-api") {
      return `
        const boundary = (group) => new Proxy({}, { get: (_target, key) =>
          (...args) => window.__AI_API__[group][key](...args) });
        export const agentAPI = boundary("agentAPI");
        export const chatAPI = boundary("chatAPI");
        export const settingsAPI = boundary("settingsAPI");
      `;
    }
    if (id === "\0ai-markdown") return "export const Markdown = ({ content }) => content;";
    if (id === "\0ai-sonner") return "export const toast = { error() {}, success() {} };";
  },
};

const rootDir = fileURLToPath(new URL("../../..", import.meta.url));
const vite = await createServer({
  root: rootDir,
  configFile: false,
  appType: "custom",
  logLevel: "silent",
  server: { middlewareMode: true, hmr: false, watch: null },
  ssr: { noExternal: ["@tanstack/react-router"] },
  resolve: { alias: { "@": fileURLToPath(new URL("../../../src", import.meta.url)) } },
  plugins: [mocks, react()],
});
const { AIPanel } = await vite.ssrLoadModule("/src/components/os/AIPanel.tsx");
let mounted: Root | null = null;

declare global {
  interface Window {
    __AI_AUTH__: unknown;
    __AI_API__: Record<string, Record<PropertyKey, (...args: any[]) => unknown>>;
    __AI_ROUTER__: unknown;
  }
}

async function waitFor(assertion: () => void) {
  let error: unknown;
  for (let attempt = 0; attempt < 100; attempt += 1) {
    try {
      assertion();
      return;
    } catch (caught) {
      error = caught;
      await act(async () => new Promise((resolve) => setTimeout(resolve, 5)));
    }
  }
  throw error;
}

async function renderPanel(mode: AIExecutionMode | Error, withSource = false) {
  dom.window.__AI_AUTH__ = {
    org: { id: "organization-1", name: "MDOS" },
    user: { id: "user-1" },
  };
  dom.window.__AI_API__ = {
    agentAPI: { list: async () => [] },
    chatAPI: {
      conversations: async () => (withSource ? [{ id: "conversation-1", agent_id: null }] : []),
      messages: async () =>
        withSource
          ? [
              {
                id: "message-1",
                role: "assistant",
                content: "Verified answer",
                created_at: "2026-09-08T00:00:00Z",
                sources: [
                  {
                    citation_id: "S1",
                    document_id: "doc-17",
                    document_title: "Original source",
                    line_start: 17,
                  },
                ],
              },
            ]
          : [],
      send: async () => {
        throw new Error("send must not run in this test");
      },
    },
    settingsAPI: {
      get: async () => {
        if (mode instanceof Error) throw mode;
        return { ai_mode: mode };
      },
    },
  };
  const container = document.getElementById("root")!;
  await act(async () => {
    mounted = createRoot(container);
    mounted.render(React.createElement(AIPanel));
  });
  await waitFor(() => assert.equal(document.body.textContent?.includes("Loading AI Panel"), false));
}

async function cleanup() {
  if (mounted) {
    await act(async () => mounted?.unmount());
    mounted = null;
  }
  const old = document.getElementById("root")!;
  const next = document.createElement("div");
  next.id = "root";
  old.replaceWith(next);
}

afterEach(cleanup);
after(async () => {
  await cleanup();
  await vite.close();
  dom.window.close();
});

test("AIPanel source click carries its document and original line through router navigation", async () => {
  const navigations: unknown[] = [];
  dom.window.__AI_ROUTER__ = { navigate: (options: unknown) => navigations.push(options) };
  await renderPanel("local", true);
  await act(async () =>
    [...document.querySelectorAll<HTMLButtonElement>("button")]
      .find((button) => button.textContent?.includes("引用来源"))!
      .click(),
  );
  await act(async () =>
    [...document.querySelectorAll<HTMLButtonElement>("button")]
      .find((button) => button.textContent?.includes("Original source"))!
      .click(),
  );
  assert.deepEqual(navigations, [
    { to: "/knowledge", search: { document: "doc-17", position: "L17" } },
  ]);
});

for (const [mode, label, canSend] of [
  ["disabled", "AI 已禁用 · 知识库搜索仍可使用", false],
  ["local", "本地 AI · 内容不经 MDOS 云端", true],
  ["mdos_cloud", "MDOS AI 云端 · 回答附带知识引用", true],
] as const) {
  test(`AIPanel presents ${mode} and ${canSend ? "enables" : "disables"} sending`, async () => {
    await renderPanel(mode);
    assert.match(document.body.textContent ?? "", new RegExp(label.replace(/[·]/g, "\\·")));
    assert.equal(document.querySelector<HTMLTextAreaElement>("textarea")?.disabled, !canSend);
    assert.doesNotMatch(document.body.textContent ?? "", /DeepSeek/i);
  });
}

test("AIPanel fails closed when organization settings cannot be loaded", async () => {
  await renderPanel(new Error("settings unavailable"));
  assert.match(document.body.textContent ?? "", /AI 状态不可用/);
  assert.equal(document.querySelector<HTMLTextAreaElement>("textarea")?.disabled, true);
  const quickAction = [...document.querySelectorAll<HTMLButtonElement>("button")].find((button) =>
    button.textContent?.includes("分析公司最大风险"),
  );
  assert.equal(quickAction?.disabled, true);
});
