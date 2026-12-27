/// <reference types="node" />

import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { after, afterEach } from "node:test";
import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { createServer } from "vite";

const { JSDOM } = createRequire(import.meta.url)("jsdom") as {
  JSDOM: new (...args: any[]) => any;
};

const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', {
  url: "http://localhost/desktop.html#/knowledge",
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
dom.window.__REFRESH_COUNT__ = 0;

const mainosRoot = fileURLToPath(new URL("../../..", import.meta.url));
const vite = await createServer({
  root: mainosRoot,
  configFile: false,
  appType: "custom",
  logLevel: "silent",
  server: { middlewareMode: true, hmr: false, watch: null },
  resolve: { alias: { "@": fileURLToPath(new URL("../../../src", import.meta.url)) } },
  plugins: [react()],
});
const { DesktopLocalSourcePanel } = await vite.ssrLoadModule(
  "/src/components/knowledge/DesktopLocalSourcePanel.tsx",
);

let mountedRoot: Root | null = null;

async function click(label: string) {
  const button = [...document.querySelectorAll("button")].find((candidate) =>
    candidate.textContent?.includes(label),
  ) as HTMLButtonElement | undefined;
  assert.ok(button, `button ${label} exists`);
  await act(async () => button.click());
  await act(async () => new Promise((resolve) => setTimeout(resolve, 0)));
}

async function renderPanel(commands: Record<string, (...args: any[]) => Promise<any>>) {
  const container = document.getElementById("root")!;
  await act(async () => {
    mountedRoot = createRoot(container);
    mountedRoot.render(
      React.createElement(DesktopLocalSourcePanel, {
        capability: {
          available: true,
          reason: "desktop_profile",
          status: "available",
          agentOnline: true,
        },
        sources: [],
        files: {},
        jobs: {},
        busySourceId: null,
        commands,
        onSync: async () => {},
        onRefresh: async () => {
          dom.window.__REFRESH_COUNT__ += 1;
        },
      }),
    );
  });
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
  dom.window.__REFRESH_COUNT__ = 0;
}

after(async () => {
  await cleanup();
  await vite.close();
  dom.window.close();
});
afterEach(cleanup);

test("selection and preview use only an opaque id; registration waits for confirmation", async () => {
  const calls: { name: string; args: unknown[] }[] = [];
  const commands = {
    select: async () => ({
      selectionId: "selection-opaque-1",
      name: "Strategy",
      displayPath: "~/…/Strategy",
    }),
    preview: async (...args: unknown[]) => {
      calls.push({ name: "preview", args });
      return {
        displayPath: "~/…/Strategy",
        supportedExtensions: [".md", ".txt", ".pdf", ".docx"],
        total: 4,
        newCount: 2,
        changedCount: 1,
        unchangedCount: 1,
        movedCount: 0,
        missingCount: 0,
        warningCount: 0,
        incomplete: false,
        items: [],
      };
    },
    register: async (...args: unknown[]) => {
      calls.push({ name: "register", args });
      return { id: "source-1", name: "Strategy", displayPath: "~/…/Strategy" };
    },
    setEnabled: async () => ({}),
    previewRevoke: async () => ({}),
    revoke: async () => ({}),
  };

  await renderPanel(commands);
  assert.equal(document.querySelector('input[name="root_path"]'), null);
  await click("添加文件夹");

  assert.match(document.body.textContent ?? "", /~\/…\/Strategy/);
  assert.match(document.body.textContent ?? "", /新增\s*2/);
  assert.equal(calls.filter((call) => call.name === "register").length, 0);
  assert.deepEqual(calls[0], {
    name: "preview",
    args: ["selection-opaque-1", [], []],
  });
  assert.doesNotMatch(JSON.stringify(calls), /Users|Documents|root_path/);

  await click("确认并建立索引");
  assert.equal(calls.filter((call) => call.name === "register").length, 1);
  assert.equal(dom.window.__REFRESH_COUNT__, 1);
  assert.doesNotMatch(JSON.stringify(calls), /Users|Documents|root_path/);
});

test("cancelling the native picker performs no preview or write", async () => {
  let writes = 0;
  await renderPanel({
    select: async () => null,
    preview: async () => {
      writes += 1;
      return {};
    },
    register: async () => {
      writes += 1;
      return {};
    },
    setEnabled: async () => ({}),
    previewRevoke: async () => ({}),
    revoke: async () => ({}),
  });

  await click("添加文件夹");
  assert.equal(writes, 0);
  assert.equal(dom.window.__REFRESH_COUNT__, 0);
});

declare global {
  interface Window {
    __REFRESH_COUNT__: number;
  }
}
