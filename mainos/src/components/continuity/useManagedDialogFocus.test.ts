import assert from "node:assert/strict";
import test, { after } from "node:test";
import { fileURLToPath } from "node:url";

import { createServer } from "vite";
// @ts-expect-error jsdom is a test-only transitive dependency without bundled declarations.
import { JSDOM } from "jsdom";
import React, { useState } from "react";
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
const focus = await vite.ssrLoadModule("/src/components/continuity/useManagedDialogFocus.ts");
after(async () => vite.close());

test("dialog focus wraps forward and backward without escaping the modal", () => {
  const next = focus.nextDialogFocusIndex as (
    current: number,
    length: number,
    backwards: boolean,
  ) => number;
  assert.equal(next(2, 3, false), 0);
  assert.equal(next(0, 3, true), 2);
  assert.equal(next(-1, 3, false), 0);
  assert.equal(next(-1, 3, true), 2);
  assert.equal(next(0, 0, false), -1);
});

test("mounted dialog receives focus, traps Tab and Shift+Tab, closes on Escape and restores focus", async () => {
  const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', {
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
  const useFocus =
    focus.useManagedDialogFocus as typeof import("./useManagedDialogFocus").useManagedDialogFocus;
  function Harness() {
    const [open, setOpen] = useState(false);
    const ref = useFocus<HTMLDivElement>(open, () => setOpen(false), true);
    return React.createElement(
      React.Fragment,
      null,
      React.createElement("button", { id: "opener", onClick: () => setOpen(true) }, "open"),
      open &&
        React.createElement(
          "div",
          { ref, role: "dialog", tabIndex: -1 },
          React.createElement("button", { id: "first" }, "first"),
          React.createElement("button", { id: "last" }, "last"),
        ),
    );
  }
  const root = createRoot(dom.window.document.getElementById("root")!);
  try {
    await act(async () => root.render(React.createElement(Harness)));
    const opener = dom.window.document.getElementById("opener") as HTMLButtonElement;
    opener.focus();
    await act(async () => opener.click());
    assert.equal(dom.window.document.activeElement?.id, "first");
    (dom.window.document.getElementById("last") as HTMLButtonElement).focus();
    dom.window.document.dispatchEvent(
      new dom.window.KeyboardEvent("keydown", { key: "Tab", bubbles: true }),
    );
    assert.equal(dom.window.document.activeElement?.id, "first");
    dom.window.document.dispatchEvent(
      new dom.window.KeyboardEvent("keydown", { key: "Tab", shiftKey: true, bubbles: true }),
    );
    assert.equal(dom.window.document.activeElement?.id, "last");
    await act(async () => {
      dom.window.document.dispatchEvent(
        new dom.window.KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
      );
    });
    assert.equal(dom.window.document.querySelector('[role="dialog"]'), null);
    assert.equal(dom.window.document.activeElement?.id, "opener");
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
