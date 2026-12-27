/// <reference types="node" />

import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { after, afterEach } from "node:test";
import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { createServer } from "vite";

const { JSDOM } = createRequire(import.meta.url)("jsdom");
const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>');
Object.assign(globalThis, {
  window: dom.window,
  document: dom.window.document,
  HTMLElement: dom.window.HTMLElement,
  IS_REACT_ACT_ENVIRONMENT: true,
});
const vite = await createServer({
  root: fileURLToPath(new URL("../../..", import.meta.url)),
  configFile: false,
  appType: "custom",
  logLevel: "silent",
  server: { middlewareMode: true, hmr: false, watch: null },
  plugins: [react()],
});
let root: Root | null = null;

afterEach(async () => {
  await act(async () => root?.unmount());
  root = null;
});
after(async () => {
  await vite.close();
  dom.window.close();
});

async function renderToolbar() {
  const { ReaderToolbar } = await vite.ssrLoadModule("/src/components/knowledge/ReaderToolbar.tsx");
  await act(async () => {
    root = createRoot(document.getElementById("root")!);
    root.render(
      React.createElement(ReaderToolbar, {
        panels: {
          classification: {
            summary: "工作 · 2 个标签",
            content: React.createElement("input", { "aria-label": "添加标签", defaultValue: "" }),
          },
          access: {
            summary: "组织内成员",
            content: React.createElement("button", { disabled: true }, "保存访问权限"),
          },
          policy: {
            summary: "永不外发",
            content: React.createElement(
              "select",
              { "aria-label": "AI 数据边界" },
              React.createElement("option", null, "永不外发"),
            ),
          },
          relations: {
            summary: "2 条待审核",
            content: React.createElement("button", null, "确认关系"),
          },
        },
      }),
    );
  });
}

function trigger(label: string): HTMLButtonElement {
  return Array.from(document.querySelectorAll<HTMLButtonElement>("button[aria-expanded]")).find(
    (button) => button.textContent?.includes(label),
  )!;
}

function visiblePanels() {
  return Array.from(document.querySelectorAll<HTMLElement>("[role=region]")).filter(
    (panel) => !panel.hidden,
  );
}

test("reader toolbar starts as four ordered summaries and reveals only the selected controls", async () => {
  await renderToolbar();
  const buttons = Array.from(document.querySelectorAll<HTMLButtonElement>("button[aria-expanded]"));
  assert.equal(buttons.length, 4);
  ["分类与标签", "访问权限", "AI处理策略", "文档关联"].forEach((label, index) => {
    assert.ok(buttons[index].textContent?.includes(label));
    assert.equal(buttons[index].getAttribute("aria-expanded"), "false");
  });
  assert.equal(visiblePanels().length, 0);

  await act(async () => trigger("访问权限").click());
  assert.equal(visiblePanels().length, 1);
  const panel = visiblePanels()[0];
  assert.equal(trigger("访问权限").getAttribute("aria-controls"), panel.id);
  assert.equal(panel.querySelector("button")?.disabled, true);
  assert.equal(trigger("访问权限").getAttribute("aria-expanded"), "true");

  await act(async () => trigger("文档关联").click());
  assert.equal(visiblePanels().length, 1);
  assert.equal(visiblePanels()[0].querySelector("button")?.textContent, "确认关系");
  assert.equal(trigger("访问权限").getAttribute("aria-expanded"), "false");
  await act(async () => trigger("文档关联").click());
  assert.equal(visiblePanels().length, 0);
});

test("switching and collapsing reader tools preserves an unfinished input", async () => {
  await renderToolbar();
  await act(async () => trigger("分类与标签").click());
  const input = visiblePanels()[0].querySelector("input")!;
  input.value = "待保存的标签";
  await act(async () => trigger("AI处理策略").click());
  assert.ok(visiblePanels()[0].querySelector("select"));
  await act(async () => trigger("分类与标签").click());
  assert.equal(visiblePanels()[0].querySelector("input"), input);
  assert.equal(input.value, "待保存的标签");
  await act(async () => trigger("分类与标签").click());
  await act(async () => trigger("分类与标签").click());
  assert.equal(visiblePanels()[0].querySelector("input")?.value, "待保存的标签");
});
