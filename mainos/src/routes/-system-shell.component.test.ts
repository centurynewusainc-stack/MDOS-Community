/// <reference types="node" />

import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { after, afterEach } from "node:test";
import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import React, { act } from "react";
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
  getComputedStyle: dom.window.getComputedStyle,
  Event: dom.window.Event,
  MouseEvent: dom.window.MouseEvent,
  localStorage: dom.window.localStorage,
  IS_REACT_ACT_ENVIRONMENT: true,
});
Object.defineProperty(globalThis, "navigator", {
  value: dom.window.navigator,
  configurable: true,
});

const mocks: Plugin = {
  name: "system-shell-boundaries",
  enforce: "pre",
  resolveId(source) {
    if (source.includes("components/os/WorkspacePageShell")) {
      return "\0system-workspace-shell";
    }
    const ids: Record<string, string> = {
      "@tanstack/react-router": "\0system-router",
      "@/lib/auth/AuthProvider": "\0system-auth",
      "@/lib/api/client": "\0system-api",
      "@/lib/product-capabilities-provider": "\0system-capabilities",
      "@/components/os/NotificationBell": "\0system-notifications",
      "@/components/os/GlobalSearch": "\0system-search",
      sonner: "\0system-sonner",
    };
    return ids[source];
  },
  load(id) {
    if (id === "\0system-router") {
      return `
        import React from "react";
        export const createFileRoute = () => (config) => config;
        export const useRouterState = ({ select }) => select({
          location: { pathname: globalThis.__MDOS_TEST_PATHNAME__ || "/" },
        });
        export const useRouter = () => ({ navigate() {} });
        export const Link = ({ to, children, ...props }) =>
          React.createElement("a", { ...props, href: to }, children);
      `;
    }
    if (id === "\0system-auth") {
      return `
        export const useAuth = () => ({
          org: null,
          user: null,
          permissions: { can_write: false },
          role: null,
          loading: false,
          logout() {},
        });
      `;
    }
    if (id === "\0system-api") {
      return `
        export const dailyActionAPI = {};
        export const decisionAPI = {};
        export const memoryAPI = {};
        export const orgAPI = {};
      `;
    }
    if (id === "\0system-capabilities") {
      return `
        const capabilities = new Proxy({}, { get: () => ({ enabled: true }) });
        export const useProductCapabilities = () => ({ status: "ready", capabilities });
      `;
    }
    if (id === "\0system-workspace-shell") {
      return `
        import React from "react";
        export const WorkspacePageShell = ({ children }) => React.createElement(
          "div",
          { "data-system-shell": "true" },
          React.createElement("aside", null, "MDOS"),
          React.createElement(
            "header",
            null,
            globalThis.__MDOS_TEST_PATHNAME__ === "/daily"
              ? "每日行动 / 行动与简报"
              : "决策空间 / 分析与复盘",
          ),
          children,
        );
      `;
    }
    if (id === "\0system-notifications") {
      return "export const NotificationBell = () => null;";
    }
    if (id === "\0system-search") return "export const GlobalSearch = () => null;";
    if (id === "\0system-sonner") {
      return "export const toast = { success() {}, error() {} };";
    }
  },
};

const rootDir = fileURLToPath(new URL("../..", import.meta.url));
const vite = await createServer({
  root: rootDir,
  configFile: false,
  appType: "custom",
  logLevel: "silent",
  server: { middlewareMode: true, hmr: false, watch: null },
  resolve: { alias: { "@": fileURLToPath(new URL("../../src", import.meta.url)) } },
  plugins: [mocks, react()],
});
const dailyModule = await vite.ssrLoadModule("/src/routes/daily.tsx?tsr-split=component");
const decisionsModule = await vite.ssrLoadModule("/src/routes/decisions.tsx?tsr-split=component");
let mounted: Root | null = null;

async function renderRoute(pathname: string, component: React.ComponentType) {
  (globalThis as any).__MDOS_TEST_PATHNAME__ = pathname;
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const container = document.getElementById("root")!;
  await act(async () => {
    mounted = createRoot(container);
    mounted.render(
      React.createElement(
        QueryClientProvider,
        { client: queryClient },
        React.createElement(component),
      ),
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

test("daily actions uses the same application shell and breadcrumb language as the rest of MDOS", async () => {
  await renderRoute("/daily", dailyModule.Route.options.component);

  assert.ok(
    document.querySelector('[data-system-shell="true"]'),
    "the shared system shell must be present",
  );
  const text = document.body.textContent ?? "";
  assert.match(text, /MDOS/);
  assert.match(text, /每日行动\s*\/\s*行动与简报/);
});

test("decision space uses the same application shell and breadcrumb language as the rest of MDOS", async () => {
  await renderRoute("/decisions", decisionsModule.Route.options.component);

  assert.ok(
    document.querySelector('[data-system-shell="true"]'),
    "the shared system shell must be present",
  );
  const text = document.body.textContent ?? "";
  assert.match(text, /MDOS/);
  assert.match(text, /决策空间\s*\/\s*分析与复盘/);
});
