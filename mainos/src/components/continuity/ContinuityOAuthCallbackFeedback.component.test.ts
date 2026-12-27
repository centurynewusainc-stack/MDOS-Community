import assert from "node:assert/strict";
import test, { after } from "node:test";
import { fileURLToPath } from "node:url";

import { createServer } from "vite";
// @ts-expect-error jsdom is a test-only transitive dependency without bundled declarations.
import { JSDOM } from "jsdom";
import React from "react";
import { act } from "react";
import { createRoot } from "react-dom/client";

const rootDir = fileURLToPath(new URL("../../..", import.meta.url));
const vite = await createServer({
  root: rootDir,
  configFile: false,
  appType: "custom",
  logLevel: "silent",
  server: { middlewareMode: true, hmr: false, watch: null },
  resolve: { alias: { "@": fileURLToPath(new URL("../../../src", import.meta.url)) } },
});
const callback = await vite
  .ssrLoadModule("/src/components/continuity/ContinuityOAuthCallbackFeedback.tsx")
  .catch(() => ({}));
after(async () => vite.close());

test("mounted root callback feedback emits one toast and cleans browser history", async () => {
  const Feedback = (callback as Record<string, any>).ContinuityOAuthCallbackFeedback;
  assert.equal(typeof Feedback, "function");
  const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', {
    url: "http://127.0.0.1:8080/settings?continuity_connected=invalid&keep=1#connections",
    pretendToBeVisual: true,
  });
  const previousWindow = globalThis.window;
  const previousDocument = globalThis.document;
  const previousHTMLElement = globalThis.HTMLElement;
  Object.assign(globalThis, {
    window: dom.window,
    document: dom.window.document,
    HTMLElement: dom.window.HTMLElement,
    IS_REACT_ACT_ENVIRONMENT: true,
  });
  const notices: Array<{ kind: string; message: string }> = [];
  const root = createRoot(dom.window.document.getElementById("root")!);
  try {
    await act(async () => {
      root.render(
        React.createElement(Feedback, {
          browserWindow: dom.window,
          notify: (kind: string, message: string) => notices.push({ kind, message }),
        }),
      );
    });

    assert.deepEqual(notices, [
      {
        kind: "error",
        message: "Microsoft 连接未完成。请返回设置检查连接后重试。",
      },
    ]);
    assert.equal(dom.window.location.pathname, "/settings");
    assert.equal(dom.window.location.search, "?keep=1");
    assert.equal(dom.window.location.hash, "#connections");
  } finally {
    await act(async () => root.unmount());
    Object.assign(globalThis, {
      window: previousWindow,
      document: previousDocument,
      HTMLElement: previousHTMLElement,
    });
    dom.window.close();
  }
});
