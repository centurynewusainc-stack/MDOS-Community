/// <reference types="node" />

import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { after } from "node:test";
import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer, type Plugin } from "vite";

const { JSDOM } = createRequire(import.meta.url)("jsdom") as {
  JSDOM: new (html: string) => { window: { document: Document } };
};

const mocks: Plugin = {
  name: "continuity-route-test-boundaries",
  enforce: "pre",
  resolveId(source) {
    const ids: Record<string, string> = {
      "@tanstack/react-router": "\0continuity-router",
      "@/lib/auth/AuthProvider": "\0continuity-auth",
      "@/lib/api/client": "\0continuity-api",
      "@/components/os/Sidebar": "\0continuity-sidebar",
      "@/components/os/TopBar": "\0continuity-topbar",
      sonner: "\0continuity-sonner",
    };
    return ids[source];
  },
  load(id) {
    if (id === "\0continuity-router")
      return 'import React from "react"; export const createFileRoute = () => (config) => ({ ...config, useSearch: () => ({}) }); export const Link = ({to, search, children, ...props}) => React.createElement("a", {href: to + "?" + new URLSearchParams(search), ...props}, children);';
    if (id === "\0continuity-auth")
      return "export const useAuth = () => ({ user: null, org: null, loading: false });";
    if (id === "\0continuity-api")
      return "export const continuityAPI = {}; export const docAPI = {}; export const emailAPI = {}; export const calendarAPI = {};";
    if (id === "\0continuity-sidebar") return "export const Sidebar = () => null;";
    if (id === "\0continuity-topbar") return "export const TopBar = () => null;";
    if (id === "\0continuity-sonner") return "export const toast = { success() {}, error() {} };";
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
const module: Record<string, any> = await vite
  .ssrLoadModule("/src/routes/continuity.tsx")
  .catch(() => ({}));
after(async () => vite.close());

const thread = {
  id: "thread-1",
  title: "90 天企业试点",
  project_id: null,
  status: "candidate",
  visibility: "private",
  created_by: "user-1",
  confirmed_at: null,
  updated_at: "2026-08-27T12:00:00Z",
  allowed_user_ids: [],
  confirmed_by: null,
  archived_at: null,
  created_at: "2026-08-27T08:00:00Z",
  items: [
    {
      id: "item-1",
      source_kind: "document",
      occurred_at: "2026-08-20T09:00:00Z",
      evidence_status: "available",
      source_record_id: "document-1",
      document_id: "document-1",
      document_title: "试点合同",
      open_target: "/knowledge?document=document-1",
    },
    {
      id: "item-2",
      source_kind: "email",
      occurred_at: "2026-08-22T09:00:00Z",
      evidence_status: "evidence_unavailable",
      source_record_id: null,
      document_id: null,
      document_title: "CACHED SECRET TITLE",
      open_target: "/email?message=secret",
    },
    {
      id: "item-3",
      source_kind: "decision",
      occurred_at: "2026-08-27T09:00:00Z",
      evidence_status: "available",
      source_record_id: "decision-1",
      document_id: "document-3",
      document_title: "批准 90 天试点",
      open_target: "/decisions?decision=decision-1",
    },
  ],
};

test("continuity workspace uses one chronological evidence spine and explicit candidate controls", () => {
  const Workspace = module.ContinuityWorkspace;
  assert.equal(typeof Workspace, "function");
  const html = renderToStaticMarkup(
    React.createElement(Workspace, {
      threads: [thread],
      detail: thread,
      selectedId: "thread-1",
      status: "candidate",
      onStatusChange() {},
      onSelect() {},
      onConfirm() {},
      onReject() {},
      onLink() {},
      search: "试点",
      onSearchChange() {},
      onSearchSubmit() {},
      listHasNextPage: true,
      onLoadMoreThreads() {},
      timelineHasNextPage: true,
      onLoadMoreTimeline() {},
    }),
  );
  assert.match(html, /90 天企业试点/);
  assert.match(html, /试点合同/);
  assert.match(html, /批准 90 天试点/);
  assert.match(html, /确认关联/);
  assert.match(html, /拒绝候选/);
  assert.match(html, /手动关联/);
  assert.match(html, /搜索连续事项/);
  assert.match(html, /加载更多事项/);
  assert.match(html, /加载更多时间线/);
  assert.equal((html.match(/data-evidence-spine=/g) ?? []).length, 1);
  assert.doesNotMatch(html, /CACHED SECRET TITLE|message=secret/);
  assert.match(html, /证据不可用/);
});

test("continuity page append helpers deduplicate stale overlapping pages", () => {
  const merge = module.mergeContinuityThreadPage;
  assert.equal(typeof merge, "function");
  assert.deepEqual(
    merge(
      [
        { id: "one", title: "One" },
        { id: "two", title: "Old two" },
      ],
      [
        { id: "two", title: "New two" },
        { id: "three", title: "Three" },
      ],
    ).map((item: { id: string; title: string }) => [item.id, item.title]),
    [
      ["one", "One"],
      ["two", "New two"],
      ["three", "Three"],
    ],
  );
});

test("continuity search parser accepts only a typed UUID thread deep link", () => {
  const parse = module.parseContinuitySearch;
  assert.equal(typeof parse, "function");
  assert.deepEqual(parse({ thread: "ec71bf9c-ae2d-4ac8-a990-2f98c4c75101" }), {
    thread: "ec71bf9c-ae2d-4ac8-a990-2f98c4c75101",
  });
  assert.deepEqual(parse({ thread: "not-a-thread-id" }), { thread: undefined });
  assert.deepEqual(parse({}), { thread: undefined });
});

test("manual linking searches and paginates current ACL candidates without UUID prompts", () => {
  const Picker = module.ContinuityLinkPicker;
  assert.equal(typeof Picker, "function");
  const html = renderToStaticMarkup(
    React.createElement(Picker, {
      open: true,
      kind: "email",
      options: [
        {
          source_kind: "email",
          source_record_id: "e4ad76f5-d129-4833-8a31-d0f4ba7c048a",
          document_id: "02cf1a20-93dd-49d1-9a43-586fc5cf47d0",
          label: "董事会确认试点",
          occurred_at: "2026-08-27T02:00:00Z",
        },
      ],
      selectedKey: "",
      query: "董事会",
      loading: false,
      error: null,
      hasNextPage: true,
      onKindChange() {},
      onQueryChange() {},
      onSearch() {},
      onLoadMore() {},
      onSelect() {},
      onConfirm() {},
      onClose() {},
    }),
  );
  const document = new JSDOM(html).window.document;
  assert.equal(
    document.querySelector('[role="dialog"]')?.textContent?.includes("董事会确认试点"),
    true,
  );
  assert.equal(document.querySelectorAll('input[type="search"]').length, 1);
  assert.equal(document.querySelectorAll("select").length >= 1, true);
  assert.match(html, /关联当前可见证据/);
  assert.match(html, /搜索|加载更多/);
});

test("manual linking exposes bounded-query error and empty states", () => {
  const Picker = module.ContinuityLinkPicker;
  const html = renderToStaticMarkup(
    React.createElement(Picker, {
      open: true,
      kind: "document",
      options: [],
      selectedKey: "",
      query: "",
      loading: false,
      error: "无法读取候选证据",
      hasNextPage: false,
      onKindChange() {},
      onQueryChange() {},
      onSearch() {},
      onLoadMore() {},
      onSelect() {},
      onConfirm() {},
      onClose() {},
    }),
  );
  assert.match(html, /无法读取候选证据/);
  assert.match(html, /没有匹配的当前可见证据/);
});

test("manual linking exposes reminder evidence as a candidate without action completion controls", () => {
  const Picker = module.ContinuityLinkPicker;
  const html = renderToStaticMarkup(
    React.createElement(Picker, {
      open: true,
      kind: "reminder",
      options: [
        {
          source_kind: "reminder",
          source_record_id: "e4ad76f5-d129-4833-8a31-d0f4ba7c048a",
          document_id: "02cf1a20-93dd-49d1-9a43-586fc5cf47d0",
          label: "已完成：提交董事会材料",
          occurred_at: "2026-08-27T02:00:00Z",
        },
      ],
      selectedKey: "",
      query: "董事会",
      loading: false,
      error: null,
      hasNextPage: false,
      onKindChange() {},
      onQueryChange() {},
      onSearch() {},
      onLoadMore() {},
      onSelect() {},
      onConfirm() {},
      onClose() {},
    }),
  );
  assert.match(html, /提醒事项/);
  assert.match(html, /已完成：提交董事会材料/);
  assert.doesNotMatch(html, /完成内部行动|自动完成|type="checkbox"/);
});
