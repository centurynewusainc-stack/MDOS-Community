/// <reference types="node" />

import assert from "node:assert/strict";
import test, { after } from "node:test";
import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer, type Plugin } from "vite";

const mocks: Plugin = {
  name: "calendar-route-test-boundaries",
  enforce: "pre",
  resolveId(source) {
    const ids: Record<string, string> = {
      "@tanstack/react-router": "\0calendar-router",
      "@/lib/auth/AuthProvider": "\0calendar-auth",
      "@/lib/api/client": "\0calendar-api",
      "@/components/os/Sidebar": "\0calendar-sidebar",
      "@/components/os/TopBar": "\0calendar-topbar",
      sonner: "\0calendar-sonner",
    };
    return ids[source];
  },
  load(id) {
    if (id === "\0calendar-router")
      return "export const createFileRoute = () => (config) => config;";
    if (id === "\0calendar-auth")
      return "export const useAuth = () => ({ user: null, org: null, loading: false });";
    if (id === "\0calendar-api")
      return "export const calendarAPI = {}; export const continuityAPI = {};";
    if (id === "\0calendar-sidebar") return "export const Sidebar = () => null;";
    if (id === "\0calendar-topbar") return "export const TopBar = () => null;";
    if (id === "\0calendar-sonner") return "export const toast = { success() {}, error() {} };";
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
const module = await vite.ssrLoadModule("/src/routes/calendar.tsx");
after(async () => vite.close());

const event = {
  id: "event-1",
  calendar_source_id: "calendar-source-1",
  account_id: "account-1",
  external_id: "external-1",
  title: "董事会试点复盘",
  start_time: "2026-08-28T02:00:00Z",
  end_time: "2026-08-28T03:00:00Z",
  start_time_zone: "Asia/Shanghai",
  end_time_zone: "Asia/Shanghai",
  all_day: false,
  location: "12F 战略室",
  status: "confirmed",
  cancellation_state: "scheduled",
  related_project: "90 天试点",
  evidence_status: "available",
  web_url: "https://outlook.office.com/calendar/item/external-1",
};

const detail = {
  ...event,
  description: "对照试点结果与原始假设。",
  organizer: { email: "chair@example.com", name: "Chair", response_status: "accepted" },
  attendees: [{ email: "ceo@example.com", name: "CEO", response_status: "accepted" }],
  recurrence: {
    master_external_id: "series-1",
    original_start_time: "2026-08-28T02:00:00Z",
    original_start_time_zone: "Asia/Shanghai",
    is_instance: true,
  },
  source: {
    account_id: "account-1",
    calendar_id: "calendar-source-1",
    calendar_name: "董事会",
    provider: "microsoft_graph",
    provider_collection_id: "calendar-1",
    provider_external_id: "external-1",
    provider_etag: "etag-1",
    provider_updated_at: "2026-08-27T10:00:00Z",
    web_url: "https://outlook.office.com/calendar/item/external-1",
  },
  document_id: "document-1",
  content_hash: "hash-1",
  document_version: 1,
  index_generation: "generation-1",
  related_memories: [
    { id: "memory-1", title: "试点目标", memory_type: "fact", status: "confirmed" },
  ],
  continuity_items: [
    { id: "item-1", thread_id: "thread-1", thread_title: "90 天试点", thread_status: "confirmed" },
  ],
  pre_meeting_candidates: [
    { document_id: "document-2", title: "试点周报", evidence_status: "available" },
  ],
};

test("calendar detail drawer shows source, recurrence, people and evidence without provider writes", () => {
  const Drawer = module.CalendarEventDrawer;
  assert.equal(typeof Drawer, "function");
  const html = renderToStaticMarkup(
    React.createElement(Drawer, { detail, onClose() {}, onAnalyze() {} }),
  );
  assert.match(html, /对照试点结果与原始假设/);
  assert.match(html, /Chair/);
  assert.match(html, /CEO/);
  assert.match(html, /重复会议实例/);
  assert.match(html, /试点目标/);
  assert.match(html, /90 天试点/);
  assert.match(html, /试点周报/);
  assert.match(html, /在 Outlook 中查看来源/);
  assert.match(html, /生成候选分析/);
  assert.doesNotMatch(html, /新建事件|修改事件|取消会议|接受邀请|拒绝邀请/);
});

test("cancelled unavailable event remains visible but redacts stale details", () => {
  const Drawer = module.CalendarEventDrawer;
  assert.equal(typeof Drawer, "function");
  const html = renderToStaticMarkup(
    React.createElement(Drawer, {
      detail: {
        ...detail,
        cancellation_state: "cancelled",
        evidence_status: "evidence_unavailable",
        description: "CONFIDENTIAL STALE DESCRIPTION",
      },
      onClose() {},
      onAnalyze() {},
    }),
  );
  assert.match(html, /已取消/);
  assert.match(html, /证据不可用/);
  assert.doesNotMatch(html, /CONFIDENTIAL|董事会试点复盘|12F 战略室|2026-08-28/);
  assert.doesNotMatch(html, /Chair|CEO|Outlook/);
});

test("calendar filter submits only the local CalendarSource UUID", () => {
  const Filters = module.CalendarFilterControls;
  assert.equal(typeof Filters, "function");
  const html = renderToStaticMarkup(
    React.createElement(Filters, {
      accounts: [],
      collections: [
        {
          account_id: "account-1",
          id: "opaque-graph-calendar-id",
          local_source_id: "1c96f2d3-8e77-4c69-befa-d77f68ce31e2",
          name: "董事会",
          channel: "calendar",
          web_url: null,
        },
      ],
      accountId: "",
      calendarId: "",
      viewMode: "week",
      onAccountChange() {},
      onCalendarChange() {},
      onViewModeChange() {},
      onNavigate() {},
      onToday() {},
    }),
  );
  assert.match(html, /value="1c96f2d3-8e77-4c69-befa-d77f68ce31e2"/);
  assert.doesNotMatch(html, /value="opaque-graph-calendar-id"/);
});

test("calendar collections stay under the selected account", () => {
  const selectForAccount = module.calendarCollectionsForAccount;
  assert.equal(typeof selectForAccount, "function");
  const collections = [
    { account_id: "account-1", id: "a", local_source_id: "local-a", channel: "calendar" },
    { account_id: "account-2", id: "b", local_source_id: "local-b", channel: "calendar" },
  ];
  assert.deepEqual(
    selectForAccount(collections, "account-1").map((row: any) => row.id),
    ["a"],
  );
  assert.deepEqual(
    selectForAccount(collections, "").map((row: any) => row.id),
    ["a", "b"],
  );

  const changes: string[] = [];
  module.applyCalendarAccountChange(
    "account-2",
    (value: string) => changes.push(`account:${value}`),
    (value: string) => changes.push(`calendar:${value}`),
  );
  assert.deepEqual(changes, ["account:account-2", "calendar:"]);
});

test("calendar analysis never claims success without a candidate thread", () => {
  const Drawer = module.CalendarEventDrawer;
  assert.equal(typeof Drawer, "function");
  const html = renderToStaticMarkup(
    React.createElement(Drawer, {
      detail,
      analysis: {
        status: "content_policy_blocked",
        memory_ids: [],
        continuity_thread_id: null,
        error_code: "cloud_export_forbidden",
      },
      onClose() {},
      onAnalyze() {},
    }),
  );
  assert.match(html, /内容策略阻止分析/);
  assert.doesNotMatch(html, /候选已生成|确认关联/);
});
