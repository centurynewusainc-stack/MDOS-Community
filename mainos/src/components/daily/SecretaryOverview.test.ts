/// <reference types="node" />
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { after } from "node:test";
import { fileURLToPath } from "node:url";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import react from "@vitejs/plugin-react";
import { createServer } from "vite";
import type { SecretaryOverview } from "../../lib/api/client";

const { JSDOM } = createRequire(import.meta.url)("jsdom");
const vite = await createServer({
  root: fileURLToPath(new URL("../../..", import.meta.url)),
  configFile: false,
  appType: "custom",
  logLevel: "silent",
  server: { middlewareMode: true, hmr: false, watch: null },
  ssr: { noExternal: ["@tanstack/react-router"] },
  resolve: { alias: { "@": fileURLToPath(new URL("../..", import.meta.url)) } },
  plugins: [
    {
      name: "secretary-router-boundary",
      enforce: "pre",
      resolveId: (source) =>
        source === "@tanstack/react-router" ? "\0secretary-router" : undefined,
      load: (id) =>
        id === "\0secretary-router"
          ? `import React from 'react'; export function Link({to, search, children, ...rest}) { return React.createElement('a', {...rest, href: to + (search?.document ? '?document=' + search.document : '')}, children); }`
          : undefined,
    },
    react(),
  ],
});
after(() => vite.close());
const module = await vite.ssrLoadModule("/src/components/daily/SecretaryOverview.tsx");
const Component = module.SecretaryOverview;

test("integrated secretary renders evidence and completion only calls the existing command on explicit click", async () => {
  const dom = new JSDOM("<div id='root'></div>", { url: "http://localhost" });
  const globals = globalThis as unknown as Record<string, unknown>;
  const old = {
    window: globals.window,
    document: globals.document,
    IS_REACT_ACT_ENVIRONMENT: globals.IS_REACT_ACT_ENVIRONMENT,
  };
  Object.assign(globals, {
    window: dom.window,
    document: dom.window.document,
    IS_REACT_ACT_ENVIRONMENT: true,
  });
  const data: SecretaryOverview = {
    generated_at: "2026-09-06T09:00:00Z",
    timezone: "Asia/Shanghai",
    automation_status: "not_running",
    refresh_seconds: 300,
    signals: [
      {
        id: "mail",
        kind: "reply_needed",
        title: "客户确认需求",
        detail: "请核对最新回复",
        occurred_at: null,
        document_ids: ["doc-1"],
        action_id: null,
        can_complete: false,
      },
      {
        id: "done",
        kind: "completion_review",
        title: "交付报告",
        detail: "关联任务已完成",
        occurred_at: null,
        document_ids: ["doc-2"],
        action_id: "action-1",
        can_complete: true,
      },
    ],
    weekly_review: {
      since: "2026-08-31",
      through: "2026-09-06",
      completed: 1,
      open: 2,
      overdue: 0,
      dismissed: 0,
      completion_rate: null,
      summary: "一项完成，两项待办。",
    },
    scope_notes: ["范围有限，不代表全部实际工作。"],
  };
  const clicked: string[] = [];
  const root = createRoot(dom.window.document.getElementById("root")!);
  try {
    await act(async () =>
      root.render(
        React.createElement(Component, {
          data,
          onComplete: (id: string) => clicked.push(id),
          completing: false,
        }),
      ),
    );
    assert.equal(clicked.length, 0);
    assert.match(dom.window.document.body.textContent!, /后台更新尚未启动/);
    assert.equal(
      dom.window.document.querySelector('a[href="/knowledge?document=doc-1"]')?.textContent,
      "查看原文",
    );
    const buttons = Array.from(
      dom.window.document.querySelectorAll("button"),
    ) as HTMLButtonElement[];
    const complete = buttons.filter((button) => button.textContent === "确认行动完成");
    assert.equal(complete.length, 1);
    await act(async () => complete[0].click());
    assert.deepEqual(clicked, ["action-1"]);
    await act(async () =>
      root.render(
        React.createElement(Component, {
          data,
          onComplete: (id: string) => clicked.push(id),
          completing: true,
        }),
      ),
    );
    assert.ok((dom.window.document.querySelector("button") as HTMLButtonElement).disabled);
  } finally {
    await act(async () => root.unmount());
    Object.assign(globals, old);
    dom.window.close();
  }
});
