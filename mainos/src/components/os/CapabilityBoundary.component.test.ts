/// <reference types="node" />

import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { after, afterEach } from "node:test";
import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import React, { act } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createRoot, type Root } from "react-dom/client";
import { createServer, type Plugin } from "vite";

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
  HTMLFormElement: dom.window.HTMLFormElement,
  DocumentFragment: dom.window.DocumentFragment,
  Event: dom.window.Event,
  getComputedStyle: dom.window.getComputedStyle,
  IS_REACT_ACT_ENVIRONMENT: true,
});
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });

const mockDependencies: Plugin = {
  name: "capability-boundary-test-dependencies",
  enforce: "pre",
  resolveId(source) {
    if (
      source === "/src/lib/auth/AuthProvider" ||
      source.endsWith("/src/lib/auth/AuthProvider") ||
      source.endsWith("/src/lib/auth/AuthProvider.tsx")
    ) {
      return "\0capability-boundary-auth";
    }
    if (
      source === "/src/lib/api/client" ||
      source.endsWith("/src/lib/api/client") ||
      source.endsWith("/src/lib/api/client.ts")
    ) {
      return "\0capability-boundary-api";
    }
    if (
      source.endsWith("/src/components/os/Sidebar") ||
      source.endsWith("/src/components/os/Sidebar.tsx")
    ) {
      return "\0capability-sidebar";
    }
    if (
      source.endsWith("/src/components/os/TopBar") ||
      source.endsWith("/src/components/os/TopBar.tsx")
    ) {
      return "\0capability-topbar";
    }
    const mocks: Record<string, string> = {
      "@tanstack/react-router": "\0capability-router",
      "@/lib/auth/AuthProvider": "\0capability-boundary-auth",
      "@/lib/api/client": "\0capability-boundary-api",
      "@/components/os/Sidebar": "\0capability-sidebar",
      "@/components/os/TopBar": "\0capability-topbar",
    };
    return mocks[source];
  },
  load(id) {
    if (id === "\0capability-router")
      return `
      import React from 'react';
      export const createFileRoute = () => (config) => ({ options: config });
      export const Link = ({ to, search, children, ...props }) => React.createElement('a', { ...props, href: to }, children);
      export const useRouterState = () => { throw new Error('The content boundary receives pathname explicitly'); };
    `;
    if (id === "\0capability-boundary-auth") {
      return "export const useAuth = () => ({ user: { id: 'user-1' }, org: { id: 'org-1' }, loading: false });";
    }
    if (id === "\0capability-boundary-api") {
      return `
        const api = (prefix, value) => new Proxy({}, {
          get(_target, property) {
            return (..._args) => {
              window.__CAPABILITY_API_CALLS__.push(prefix + String(property));
              return Promise.resolve(value);
            };
          },
        });
        export const dailyActionAPI = new Proxy({}, {
          get(_target, property) {
            return (..._args) => {
              window.__CAPABILITY_API_CALLS__.push('daily:' + String(property));
              return Promise.resolve({ actions: [], items: [] });
            };
          },
        });
        const dashboard = {
          dashboard_date: '2026-09-02',
          source_health: { source_count: 0, parse_pending_count: 0, index_pending_count: 0, analysis_pending_count: 0, candidate_count: 0, confirmed_count: 0, parse_failed_count: 0, index_failed_count: 0, analysis_failed_count: 0, failed_count: 0, ai_reason: 'ready' },
          briefing: null, actions: [], groups: {}, blocking_reason: 'no_confirmed_memory', is_fresh: false,
        };
        export const workSecretaryAPI = {
          dashboard: api('secretary:', dashboard).dashboard,
          overview: api('secretary:', {
            generated_at: '2026-09-07T00:00:00Z', timezone: 'Asia/Shanghai',
            automation_status: 'not_running', refresh_seconds: 300, signals: [],
            scope_notes: [],
            weekly_review: { since: '2026-09-01', through: '2026-09-07',
              completed: 0, open: 0, overdue: 0, dismissed: 0,
              completion_rate: null, summary: '暂无行动' },
          }).overview,
        };
        export const projectAPI = api('project:', []);
        export const orgAPI = api('org:', []);
      `;
    }
    if (id === "\0capability-sidebar") return "export const Sidebar = () => null;";
    if (id === "\0capability-topbar") return "export const TopBar = () => null;";
  },
};

const mainosRoot = fileURLToPath(new URL("../../..", import.meta.url));
const vite = await createServer({
  root: mainosRoot,
  configFile: false,
  appType: "custom",
  logLevel: "silent",
  server: { middlewareMode: true, hmr: false, watch: null },
  ssr: { noExternal: ["@tanstack/react-router"] },
  resolve: { alias: { "@": fileURLToPath(new URL("../../../src", import.meta.url)) } },
  plugins: [mockDependencies, react()],
});

const { CapabilityBoundaryContent, resolveCapabilityAuthenticationState } =
  await vite.ssrLoadModule("/src/components/os/CapabilityBoundary.tsx");
const { Route: DailyRoute } = await vite.ssrLoadModule("/src/routes/daily.tsx");
const DailyDashboard = DailyRoute.options.component as React.ComponentType;

let mountedRoot: Root | null = null;

async function renderDailyAtCapabilityState(state: Record<string, unknown>) {
  dom.window.__CAPABILITY_API_CALLS__ = [];
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const container = document.getElementById("root")!;
  await act(async () => {
    mountedRoot = createRoot(container);
    mountedRoot.render(
      React.createElement(
        QueryClientProvider,
        { client: queryClient },
        React.createElement(
          CapabilityBoundaryContent,
          { pathname: "/daily", authenticationState: "authenticated", ...state },
          React.createElement(DailyDashboard),
        ),
      ),
    );
  });
  await act(async () => new Promise((resolve) => setTimeout(resolve, 0)));
}

async function cleanup() {
  if (mountedRoot) {
    await act(async () => mountedRoot?.unmount());
    mountedRoot = null;
  }
  const oldContainer = document.getElementById("root")!;
  const nextContainer = document.createElement("div");
  nextContainer.id = "root";
  oldContainer.replaceWith(nextContainer);
}

function pageText() {
  return document.body.textContent?.replace(/\s+/g, " ") ?? "";
}

declare global {
  interface Window {
    __CAPABILITY_API_CALLS__: string[];
  }
}

after(async () => {
  await cleanup();
  await vite.close();
  dom.window.close();
});

afterEach(cleanup);

test("disabled stale bookmark renders an unaccepted page without mounting Daily queries", async () => {
  await renderDailyAtCapabilityState({
    status: "ready",
    capabilities: {
      daily_actions: {
        stage: "A",
        status: "unaccepted",
        enabled: false,
        reason: "This capability has not been accepted for Stage A.",
      },
    },
  });

  assert.match(pageText(), /尚未验收/);
  assert.deepEqual(dom.window.__CAPABILITY_API_CALLS__, []);
});

test("capability loading failure renders a full-page unavailable state without Daily queries", async () => {
  await renderDailyAtCapabilityState({ status: "unavailable", capabilities: {} });

  assert.match(pageText(), /能力状态不可用/);
  assert.deepEqual(dom.window.__CAPABILITY_API_CALLS__, []);
});

test("auth recovery keeps a stale Daily bookmark behind a loading gate", async () => {
  const recoveringSession = {
    authLoading: true,
    user: { id: "user-1" },
    org: { id: "org-1" },
  };

  await renderDailyAtCapabilityState({
    authenticationState: resolveCapabilityAuthenticationState(
      recoveringSession.authLoading,
      recoveringSession.user,
    ),
    status: "ready",
    capabilities: {
      daily_actions: {
        stage: "A",
        status: "stable",
        enabled: true,
        reason: "default runtime capability enabled",
      },
    },
  });

  assert.match(pageText(), /正在确认登录状态/);
  assert.deepEqual(dom.window.__CAPABILITY_API_CALLS__, []);
});

test("enabled capability mounts the Daily route and executes its queries", async () => {
  await renderDailyAtCapabilityState({
    status: "ready",
    capabilities: {
      daily_actions: {
        stage: "A",
        status: "stable",
        enabled: true,
        reason: "default runtime capability enabled",
      },
    },
  });

  assert.match(pageText(), /每日工作小秘书/);
  assert.deepEqual(dom.window.__CAPABILITY_API_CALLS__.sort(), [
    "daily:history",
    "daily:stats",
    "org:members",
    "project:list",
    "secretary:dashboard",
    "secretary:overview",
  ]);
});
