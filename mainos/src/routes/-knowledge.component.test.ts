/// <reference types="node" />
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { after, afterEach } from "node:test";
import { fileURLToPath } from "node:url";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import react from "@vitejs/plugin-react";
import { createServer, type Plugin } from "vite";
import type { Document as ApiDocument } from "../lib/api/client";

const { JSDOM } = createRequire(import.meta.url)("jsdom");
const dom = new JSDOM('<div id="root"></div>', { url: "http://localhost/knowledge" });
Object.assign(globalThis, {
  window: dom.window,
  document: dom.window.document,
  self: dom.window,
  HTMLElement: dom.window.HTMLElement,
  HTMLInputElement: dom.window.HTMLInputElement,
  Node: dom.window.Node,
  NodeFilter: dom.window.NodeFilter,
  DocumentFragment: dom.window.DocumentFragment,
  CustomEvent: dom.window.CustomEvent,
  MutationObserver: dom.window.MutationObserver,
  getComputedStyle: dom.window.getComputedStyle,
  Event: dom.window.Event,
  scrollTo() {},
  IS_REACT_ACT_ENVIRONMENT: true,
});
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });

const boundaries: Plugin = {
  name: "knowledge-route-boundaries",
  enforce: "pre",
  resolveId(source) {
    source = source.replace(/^.*\/src\//, "@/").replace(/\.(tsx?|jsx?)$/, "");
    if (
      source === "@/lib/auth/AuthProvider" ||
      /\/src\/lib\/auth\/AuthProvider(\.tsx)?$/.test(source)
    )
      return "\0knowledge-auth";
    if (source === "@/lib/api/client" || /\/src\/lib\/api\/client(\.ts)?$/.test(source))
      return "\0knowledge-api";
    if (source === "@/components/knowledge/DocumentReader") return "\0knowledge-reader";
    const shells: Record<string, string> = {
      "@/components/os/Sidebar": "Sidebar",
      "@/components/os/TopBar": "TopBar",
      "@/components/knowledge/KnowledgeBrowser": "KnowledgeBrowser",
    };
    if (shells[source]) return `\0knowledge-shell:${shells[source]}`;
  },
  load(id) {
    if (id === "\0knowledge-auth")
      return 'import {useSyncExternalStore} from "react"; const subscribe = (notify) => { window.addEventListener("knowledge-test-auth", notify); return () => window.removeEventListener("knowledge-test-auth", notify); }; export const useAuth = () => useSyncExternalStore(subscribe, () => window.__KNOWLEDGE_AUTH__, () => window.__KNOWLEDGE_AUTH__);';
    if (id === "\0knowledge-api")
      return "export const docAPI = new Proxy({}, { get: (_, key) => (...args) => window.__KNOWLEDGE_API__[key](...args) });";
    // The reader has its own behavior suite. This boundary exposes exactly what the real route supplies.
    if (id === "\0knowledge-reader")
      return 'import React from "react"; export const DocumentReader = ({doc, sourcePosition}) => React.createElement("article", {"aria-label": "Current document", "data-position": sourcePosition}, React.createElement("h1", null, doc.title), doc.content);';
    if (id === "\0knowledge-shell:KnowledgeBrowser")
      return 'import React from "react"; export const KnowledgeBrowser = ({onOrganize, organizing, onOpenReviews, pendingReviewCount}) => React.createElement(React.Fragment, null, React.createElement("button", {onClick: onOrganize, disabled: organizing}, "Start organize"), pendingReviewCount > 0 ? React.createElement("button", {onClick: onOpenReviews}, `Open reviews ${pendingReviewCount}`) : null);';
    if (id.startsWith("\0knowledge-shell:"))
      return `export const ${id.split(":")[1]} = () => null;`;
  },
};
const vite = await createServer({
  root: fileURLToPath(new URL("../..", import.meta.url)),
  configFile: false,
  appType: "custom",
  logLevel: "silent",
  server: { middlewareMode: true, hmr: false, watch: null },
  ssr: { noExternal: ["@tanstack/react-router", "@tanstack/router-core"] },
  resolve: { alias: { "@": fileURLToPath(new URL("../../src", import.meta.url)) } },
  plugins: [boundaries, react()],
});
const { createRootRoute, createRouter, createMemoryHistory, RouterProvider } =
  await vite.ssrLoadModule("@tanstack/react-router");
let mounted: Root | null = null;

function sourceDocument(id: string, title: string, content: string): ApiDocument {
  return {
    id,
    title,
    content,
    organization_id: "org-test",
    uploaded_by: "user-test",
    folder_id: null,
    visibility: "organization",
    allowed_user_ids: [],
    project_id: null,
    department: null,
    ai_content_policy: "local_only",
    effective_ai_content_policy: "local_only",
    file_type: "md",
    file_size: 100,
    summary: null,
    tags: {},
    chunk_count: 1,
    is_processed: true,
    version: 1,
    deleted_at: null,
    deletion_reason: null,
    merged_into_id: null,
    created_at: "2026-09-08T00:00:00Z",
    updated_at: "2026-09-08T00:00:00Z",
  };
}

async function mountKnowledge(
  target: string,
  get: (orgId: string, documentId: string) => Promise<unknown>,
  apiOverrides: Record<string, unknown> = {},
) {
  dom.window.__KNOWLEDGE_AUTH__ = { org: { id: "org-test" }, user: { id: "user-test" } };
  dom.window.__KNOWLEDGE_API__ = {
    list: async () => [
      sourceDocument(
        "first-unrelated",
        "UNRELATED FIRST DOCUMENT",
        "Never substitute this content for a source",
      ),
    ],
    listFolders: async () => [],
    pendingReviews: async () => ({ items: [] }),
    structureUpgradePlan: async () => ({ items: [], upgradeable_count: 0 }),
    get,
    ...apiOverrides,
  };
  const { Route } = await vite.ssrLoadModule("/src/routes/knowledge.tsx");
  const rootRoute = createRootRoute();
  const knowledgeRoute = Route.update({
    id: "/knowledge",
    path: "/knowledge",
    getParentRoute: () => rootRoute,
  });
  const router = createRouter({
    routeTree: rootRoute.addChildren([knowledgeRoute]),
    history: createMemoryHistory({ initialEntries: [target] }),
    isServer: false,
  });
  await router.load();
  await act(async () => {
    mounted = createRoot(document.getElementById("root")!);
    mounted.render(React.createElement(RouterProvider, { router }));
  });
  return router;
}

test("knowledge review queue confirms every pending classification in one action", async () => {
  let pending = [
    {
      id: "review-a",
      title: "预算文档",
      category: "财务",
      labels: ["预算"],
      updated_at: "2026-09-09T00:00:00Z",
    },
    {
      id: "review-b",
      title: "战略文档",
      category: "战略",
      labels: ["路线图"],
      updated_at: "2026-09-09T00:00:00Z",
    },
  ];
  const confirmations: string[] = [];
  dom.window.confirm = () => true;
  await mountKnowledge("/knowledge", async (_org, id) => sourceDocument(id, id, "Synthetic"), {
    pendingReviews: async () => ({ items: pending }),
    confirmAllPendingReviews: async (orgId: string) => {
      confirmations.push(orgId);
      pending = [];
      return { requested: 2, confirmed: 1, skipped_locked: 1 };
    },
  });
  await waitFor(() => assert.ok(document.body.textContent?.includes("Open reviews 2")));

  await act(async () =>
    [...document.querySelectorAll<HTMLButtonElement>("button")]
      .find((button) => button.textContent === "Open reviews 2")!
      .click(),
  );
  await waitFor(() => assert.ok(document.body.textContent?.includes("全部审核通过（2）")));
  await act(async () =>
    [...document.querySelectorAll<HTMLButtonElement>("button")]
      .find((button) => button.textContent === "全部审核通过（2）")!
      .click(),
  );

  await waitFor(() => assert.equal(document.body.textContent?.includes("知识审核队列"), false));
  assert.deepEqual(confirmations, ["org-test"]);
  assert.equal(document.body.textContent?.includes("Open reviews 2"), false);
});

test("switching organizations clears an open review queue before the new scope loads", async () => {
  await mountKnowledge("/knowledge", async (_org, id) => sourceDocument(id, id, "Synthetic"), {
    list: async (orgId: string) => {
      if (orgId === "org-new") throw new Error("new scope unavailable");
      return [sourceDocument("scope-a", "Scope A", "A")];
    },
    pendingReviews: async () => ({
      items: [
        {
          id: "review-a",
          title: "Scope A review",
          category: "财务",
          labels: ["预算"],
          updated_at: "2026-09-09T00:00:00Z",
        },
      ],
    }),
  });
  await waitFor(() => assert.ok(document.body.textContent?.includes("Open reviews 1")));
  await act(async () =>
    [...document.querySelectorAll<HTMLButtonElement>("button")]
      .find((button) => button.textContent === "Open reviews 1")!
      .click(),
  );
  await waitFor(() => assert.ok(document.body.textContent?.includes("Scope A review")));

  await act(async () => {
    dom.window.__KNOWLEDGE_AUTH__ = {
      ...dom.window.__KNOWLEDGE_AUTH__,
      org: { id: "org-new" },
    };
    window.dispatchEvent(new Event("knowledge-test-auth"));
  });

  await waitFor(() => assert.ok(document.body.textContent?.includes("无法打开该文档或知识库")));
  assert.equal(document.body.textContent?.includes("知识审核队列"), false);
  assert.equal(document.body.textContent?.includes("Scope A review"), false);
  assert.equal(document.body.textContent?.includes("Open reviews 1"), false);
});

async function waitFor(assertion: () => void) {
  let lastError: unknown;
  for (let attempt = 0; attempt < 100; attempt++) {
    try {
      assertion();
      return;
    } catch (error) {
      lastError = error;
    }
    await act(async () => new Promise((resolve) => setTimeout(resolve, 5)));
  }
  throw lastError;
}
afterEach(async () => {
  await act(async () => mounted?.unmount());
  mounted = null;
  document.body.innerHTML = '<div id="root"></div>';
  window.sessionStorage.clear();
});
after(async () => {
  await vite.close();
  dom.window.close();
});

test("knowledge route loads the exact query document even when absent from the list and replaces it on same-route navigation", async () => {
  const requests: string[][] = [];
  const router = await mountKnowledge(
    "/knowledge?document=source-A&position=L17",
    async (orgId, id) => {
      requests.push([orgId, id]);
      return sourceDocument(id, `Original ${id}`, `Verified text for ${id}`);
    },
  );
  await waitFor(() =>
    assert.match(
      document.querySelector("article")?.textContent ?? "",
      /Verified text for source-A/,
    ),
  );
  assert.deepEqual(requests, [["org-test", "source-A"]]);
  assert.equal(document.querySelector("article")?.getAttribute("data-position"), "L17");
  assert.doesNotMatch(document.body.textContent ?? "", /UNRELATED FIRST DOCUMENT/);
  await act(async () => {
    await router.navigate({ to: "/knowledge", search: { document: "source-B" } });
  });
  await waitFor(() =>
    assert.match(
      document.querySelector("article")?.textContent ?? "",
      /Verified text for source-B/,
    ),
  );
  assert.deepEqual(requests, [
    ["org-test", "source-A"],
    ["org-test", "source-B"],
  ]);
  assert.doesNotMatch(
    document.querySelector("article")?.textContent ?? "",
    /source-A|UNRELATED FIRST DOCUMENT/,
  );
});

for (const status of [403, 404]) {
  test(`knowledge source ${status} shows an explicit error without falling back to the first document`, async () => {
    const requests: string[][] = [];
    await mountKnowledge("/knowledge?document=unavailable-source", async (orgId, id) => {
      requests.push([orgId, id]);
      throw Object.assign(new Error("Source unavailable"), { status });
    });
    await waitFor(() => assert.ok(document.querySelector('[role="alert"]')));
    assert.deepEqual(requests, [["org-test", "unavailable-source"]]);
    assert.equal(document.querySelector("article"), null);
    assert.doesNotMatch(
      document.body.textContent ?? "",
      /UNRELATED FIRST DOCUMENT|Never substitute/,
    );
  });
}

for (const change of ["organization", "user"] as const) {
  test(`switching ${change} clears a pending organize session and rejects its late events and result`, async () => {
    await mountKnowledge("/knowledge?document=source", async (_org, id) =>
      sourceDocument(id, "Current scope source", "Current scope text"),
    );
    await waitFor(() => assert.ok(document.querySelector("article")));
    type StreamSession = {
      orgId: string;
      emit: (event: unknown) => void;
      signal: AbortSignal;
      resolve: (value: unknown) => void;
    };
    const sessions: StreamSession[] = [];
    dom.window.__KNOWLEDGE_API__.organizeStream = (
      orgId: string,
      emit: (event: unknown) => void,
      signal: AbortSignal,
    ) => new Promise((resolve) => sessions.push({ orgId, emit, signal, resolve }));
    const start = () =>
      [...document.querySelectorAll<HTMLButtonElement>("button")].find(
        (button) => button.textContent === "Start organize",
      )!;
    await act(async () => start().click());
    assert.equal(sessions.length, 1);
    await act(async () =>
      sessions[0].emit({
        type: "progress",
        stage: "titles",
        message: "Old scope progress",
        completed: 1,
        total: 4,
        documents: [
          { id: "old-a", title: "OLD PRIVATE TITLE A" },
          { id: "old-b", title: "OLD PRIVATE TITLE B" },
        ],
      }),
    );
    await waitFor(() =>
      assert.match(
        document.querySelector('[role="dialog"]')?.textContent ?? "",
        /OLD PRIVATE TITLE A/,
      ),
    );
    assert.match(document.querySelector('[role="dialog"]')?.textContent ?? "", /当前批次文档/);
    assert.equal(start().disabled, true);

    await act(async () => {
      const previous = dom.window.__KNOWLEDGE_AUTH__;
      dom.window.__KNOWLEDGE_AUTH__ =
        change === "organization"
          ? { ...previous, org: { id: "org-new" } }
          : { ...previous, user: { id: "user-new" } };
      window.dispatchEvent(new Event("knowledge-test-auth"));
    });
    await waitFor(() => assert.equal(start()?.disabled, false));
    assert.equal(sessions[0].signal.aborted, true);
    assert.equal(document.querySelector('[role="dialog"]'), null);
    assert.doesNotMatch(document.body.textContent ?? "", /OLD PRIVATE TITLE|Old scope progress/);

    await act(async () => start().click());
    assert.equal(sessions.length, 2);
    assert.equal(sessions[1].orgId, change === "organization" ? "org-new" : "org-test");
    await act(async () =>
      sessions[1].emit({
        type: "progress",
        stage: "classifying",
        message: "New scope progress",
        completed: 0,
        total: 2,
        documents: [{ id: "new-a", title: "New scope document" }],
      }),
    );
    await act(async () => {
      sessions[0].emit({
        type: "progress",
        stage: "titles",
        message: "LATE OLD PRIVATE EVENT",
        documents: [{ id: "old-late", title: "OLD PRIVATE TITLE LATE" }],
      });
      sessions[0].resolve({
        plan: {
          summary: "LATE OLD PRIVATE RESULT",
          title_suggestions: [{ id: "old-a", title: "OLD PRIVATE SUGGESTION" }],
          groups: [],
        },
        stats: { classified: 99 },
      });
    });
    const dialog = document.querySelector('[role="dialog"]');
    assert.ok(dialog);
    assert.match(dialog.textContent ?? "", /New scope progress|New scope document/);
    assert.doesNotMatch(document.body.textContent ?? "", /LATE OLD|OLD PRIVATE|本轮整理完成/);
    assert.equal(start().disabled, true);
    assert.equal(sessions[1].signal.aborted, false);
    const stop = [...dialog.querySelectorAll<HTMLButtonElement>("button")].find(
      (button) => button.textContent === "停止后续整理",
    );
    assert.ok(stop);
    await act(async () => stop.click());
    assert.equal(sessions[1].signal.aborted, true);
    assert.equal(stop.disabled, true);
    await act(async () => {
      sessions[1].emit({
        type: "progress",
        message: "AFTER STOP RESULT",
        documents: [{ id: "stopped", title: "After stop title" }],
      });
      sessions[1].resolve({
        plan: { summary: "AFTER STOP COMPLETE", title_suggestions: [], groups: [] },
        stats: {},
      });
    });
    await waitFor(() =>
      assert.match(document.querySelector('[role="dialog"]')?.textContent ?? "", /整理未完成/),
    );
    assert.doesNotMatch(
      document.body.textContent ?? "",
      /AFTER STOP|After stop title|本轮整理完成/,
    );
  });
}

test("applying suggestions preserves confirmed successes and retries only the remaining title after a 500", async () => {
  await mountKnowledge("/knowledge", async (_org, id) => sourceDocument(id, id, "Synthetic"));
  let rows = [sourceDocument("a", "Old A", "A"), sourceDocument("b", "Old B", "B")];
  dom.window.__KNOWLEDGE_API__.list = async () => rows;
  dom.window.__KNOWLEDGE_API__.organizeStream = async () => ({
    plan: {
      summary: "Synthetic suggestions",
      title_suggestions: [
        { id: "a", title: "New A" },
        { id: "b", title: "New B" },
      ],
      groups: [],
    },
    stats: {},
  });
  const calls: string[] = [];
  dom.window.__KNOWLEDGE_API__.update = async (
    _org: string,
    id: string,
    data: { title: string },
  ) => {
    calls.push(id);
    if (calls.length === 2) throw new Error("Internal Server Error");
    rows = rows.map((row) => (row.id === id ? { ...row, ...data } : row));
    return rows.find((row) => row.id === id);
  };
  const button = (label: string) =>
    [...document.querySelectorAll<HTMLButtonElement>("button")].find(
      (item) => item.textContent === label,
    )!;
  await act(async () => button("Start organize").click());
  await waitFor(() => assert.ok(button("查看标题与合并建议")));
  await act(async () => button("查看标题与合并建议").click());
  await act(async () => button("确认应用所选建议").click());
  await waitFor(() =>
    assert.match(document.querySelector('[role="alert"]')?.textContent ?? "", /已保存 1 个标题/),
  );
  assert.match(document.body.textContent ?? "", /标题优化（1）/);
  assert.deepEqual(calls, ["a", "b"]);
  await act(async () => button("确认应用所选建议").click());
  await waitFor(() => assert.equal(button("确认应用所选建议"), undefined));
  assert.deepEqual(calls, ["a", "b", "b"]);
});

test("organize failure renders the real incomplete dialog rather than a completion state", async () => {
  await mountKnowledge("/knowledge?document=source", async (_org, id) =>
    sourceDocument(id, "Test source", "Synthetic text"),
  );
  await waitFor(() => assert.ok(document.querySelector("article")));
  dom.window.__KNOWLEDGE_API__.organizeStream = async () => {
    throw new Error("Synthetic stream failure");
  };
  const start = [...document.querySelectorAll<HTMLButtonElement>("button")].find(
    (button) => button.textContent === "Start organize",
  )!;
  await act(async () => start.click());
  await waitFor(() =>
    assert.match(document.querySelector('[role="dialog"]')?.textContent ?? "", /整理未完成/),
  );
  const dialog = document.querySelector('[role="dialog"]')!;
  assert.match(
    dialog.querySelector('[role="status"]')?.textContent ?? "",
    /Synthetic stream failure/,
  );
  assert.doesNotMatch(dialog.textContent ?? "", /本轮整理完成|查看标题与合并建议|停止后续整理/);
  assert.equal(start.disabled, false);
});

test("organize dialog retains per-document results while a later document waits and heartbeat stays separate", async () => {
  await mountKnowledge("/knowledge?document=source", async (_org, id) =>
    sourceDocument(id, "Test source", "Synthetic text"),
  );
  await waitFor(() => assert.ok(document.querySelector("article")));
  let emit!: (event: unknown) => void;
  dom.window.__KNOWLEDGE_API__.organizeStream = (_org: string, listener: typeof emit) => {
    emit = listener;
    return new Promise(() => {});
  };
  await act(async () =>
    [...document.querySelectorAll<HTMLButtonElement>("button")]
      .find((button) => button.textContent === "Start organize")!
      .click(),
  );
  await act(async () =>
    emit({
      type: "progress",
      stage: "classifying",
      step: "completed",
      completed: 1,
      total: 215,
      outcome: "classified",
      message: "按合同内容归入商务",
      elapsed_seconds: 12,
      documents: [{ id: "done-1", title: "First completed contract" }],
      details: { category: "商务", labels: ["合同", "试点"], folder_name: "客户合同" },
    }),
  );
  await act(async () =>
    emit({
      type: "progress",
      stage: "classifying",
      step: "waiting_model",
      completed: 1,
      total: 215,
      message: "正在等待分类结果",
      documents: [{ id: "pending-2", title: "Second pending document" }],
    }),
  );
  await act(async () => emit({ type: "heartbeat", elapsed_seconds: 40, message: "连接正常" }));
  const dialog = document.querySelector('[role="dialog"]')!;
  assert.match(dialog.textContent ?? "", /First completed contract/);
  assert.match(dialog.textContent ?? "", /按合同内容归入商务|客户合同/);
  assert.match(dialog.textContent ?? "", /合同、试点/);
  assert.match(dialog.textContent ?? "", /Second pending document/);
  assert.match(dialog.textContent ?? "", /服务连接存活/);
  assert.match(dialog.textContent ?? "", /最近 2000 条/);
  const history = dialog.querySelector('[aria-label="本轮逐文档处理记录"]')!;
  assert.match(history.textContent ?? "", /最新优先/);
  assert.match(history.querySelector("li")?.textContent ?? "", /Second pending document/);
  assert.equal(dialog.querySelector("progress")?.value, 1);
  assert.doesNotMatch(dialog.textContent ?? "", /本轮整理完成/);
  await act(async () =>
    emit({
      type: "progress",
      stage: "titles",
      step: "done",
      message: "标题建议：原始名称 → 建议名称，待确认，未修改",
      documents: [{ id: "title-done", title: "Finished title analysis" }],
    }),
  );
  assert.match(history.querySelector("li")?.textContent ?? "", /Finished title analysis/);
  assert.match(history.querySelector("li")?.textContent ?? "", /本步骤完成/);
  assert.doesNotMatch(history.querySelector("li")?.textContent ?? "", /进行中|已自动分类/);
  await act(async () =>
    emit({
      type: "progress",
      stage: "classifying",
      step: "done",
      outcome: "skipped",
      documents: [{ id: "blocked", title: "Policy excluded document" }],
      details: { error_code: "policy_blocked" },
    }),
  );
  assert.match(history.querySelector("li")?.textContent ?? "", /策略拒绝/);
  assert.doesNotMatch(
    history.querySelector("li")?.textContent ?? "",
    /policy_blocked|模型服务不可用/,
  );
});

test("a live heartbeat after 30 seconds still exposes business waiting without advancing document progress", async (context) => {
  context.mock.timers.enable({ apis: ["Date", "setInterval"], now: 100_000 });
  await mountKnowledge("/knowledge?document=source", async (_org, id) =>
    sourceDocument(id, "Test source", "Synthetic text"),
  );
  await waitFor(() => assert.ok(document.querySelector("article")));
  let emit!: (event: unknown) => void;
  dom.window.__KNOWLEDGE_API__.organizeStream = (_org: string, listener: typeof emit) => {
    emit = listener;
    return new Promise(() => {});
  };
  await act(async () =>
    [...document.querySelectorAll<HTMLButtonElement>("button")]
      .find((button) => button.textContent === "Start organize")!
      .click(),
  );
  await act(async () =>
    emit({
      type: "progress",
      stage: "classifying",
      step: "model",
      completed: 0,
      total: 215,
      documents: [{ id: "waiting", title: "Still waiting document" }],
    }),
  );
  await act(async () => context.mock.timers.tick(31_000));
  await act(async () => emit({ type: "heartbeat", elapsed_seconds: 31 }));
  const dialog = document.querySelector('[role="dialog"]')!;
  assert.match(dialog.textContent ?? "", /31 秒无业务进展/);
  assert.match(dialog.textContent ?? "", /服务连接存活/);
  assert.match(dialog.textContent ?? "", /等待模型分类结果/);
  assert.equal(dialog.querySelector("progress")?.value, 0);
  assert.match(dialog.textContent ?? "", /停止后续整理/);
});
