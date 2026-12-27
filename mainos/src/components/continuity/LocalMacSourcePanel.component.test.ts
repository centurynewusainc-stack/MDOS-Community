/// <reference types="node" />

import assert from "node:assert/strict";
import test, { after } from "node:test";
import { fileURLToPath } from "node:url";
import { readFileSync } from "node:fs";

import react from "@vitejs/plugin-react";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

const rootDir = fileURLToPath(new URL("../../..", import.meta.url));
const vite = await createServer({
  root: rootDir,
  configFile: false,
  appType: "custom",
  logLevel: "silent",
  server: { middlewareMode: true, hmr: false, watch: null },
  resolve: { alias: { "@": fileURLToPath(new URL("../../../src", import.meta.url)) } },
  plugins: [react()],
});
const module: Record<string, any> = await vite
  .ssrLoadModule("/src/components/continuity/LocalMacSourcePanel.tsx")
  .catch(() => ({}));

after(async () => vite.close());

test("terminal polling hands final channel refresh to an independent account generation effect", () => {
  const source = readFileSync(
    fileURLToPath(new URL("./LocalMacSourcePanel.tsx", import.meta.url)),
    "utf8",
  );
  const enqueue = source.indexOf("setPendingFinalRefresh({");
  const publish = source.indexOf("setJobs((current)", enqueue);
  assert.ok(
    enqueue >= 0 && publish > enqueue,
    "final refresh token must be queued before terminal jobs publish",
  );
  assert.match(source, /\}, \[account\?\.id, orgId, pendingFinalRefresh\]\);/);
  assert.doesNotMatch(source, /\[account\?\.id, activeJobKey, orgId, pendingFinalRefresh\]/);
});

const status = {
  bridge_available: true,
  error_code: null,
  sources: [
    { source_kind: "apple_mail", channel: "email", permission: "authorized", available: true },
    {
      source_kind: "macos_calendar",
      channel: "calendar",
      permission: "authorized",
      available: true,
    },
    {
      source_kind: "macos_reminder",
      channel: "reminder",
      permission: "authorized",
      available: true,
    },
  ],
};

test("experience shows exactly three read-only local Mac sources and a truthful flow rail", () => {
  const Experience = module.LocalMacSourceExperience;
  assert.equal(typeof Experience, "function");
  const html = renderToStaticMarkup(
    React.createElement(Experience, {
      status,
      account: null,
      collections: [],
      scope: null,
      preview: null,
      jobs: [],
      busy: false,
      initialChoice: "90",
      customDate: "",
      selected: { email: [], calendar: [], reminder: [] },
      onRefreshPermissions() {},
      onConnect() {},
      onInitialChoiceChange() {},
      onCustomDateChange() {},
      onToggleCollection() {},
      onPreview() {},
      onConfirmSync() {},
      onScan() {},
      onTogglePause() {},
      onDisconnect() {},
    }),
  );
  assert.equal((html.match(/data-local-source-card=/g) ?? []).length, 3);
  assert.match(html, /Apple Mail/);
  assert.match(html, /macOS 日历/);
  assert.match(html, /macOS 提醒事项/);
  assert.match(html, /只读取/);
  assert.match(html, /系统授予完整访问，MDOS 本阶段只读取/);
  assert.match(html, /权限/);
  assert.match(html, /范围/);
  assert.match(html, /预览/);
  assert.match(html, /同步/);
  assert.doesNotMatch(html, /Google|Microsoft|聊天|附件/);
});

test("connected experience exposes multiselect, bounded ranges, preview confirmation and lifecycle controls", () => {
  const Experience = module.LocalMacSourceExperience;
  const html = renderToStaticMarkup(
    React.createElement(Experience, {
      status,
      account: {
        id: "account-1",
        provider: "macos_local",
        primary_email: null,
        display_name: "这台 Mac",
        channels: ["email", "calendar", "reminder"],
        status: "connected",
        connected_at: "2026-08-29T08:00:00Z",
      },
      collections: [
        { account_id: "account-1", id: "inbox", name: "收件箱", channel: "email" },
        { account_id: "account-1", id: "work", name: "工作", channel: "calendar" },
        { account_id: "account-1", id: "today", name: "今天", channel: "reminder" },
      ],
      scope: {
        email_collection_ids: ["inbox"],
        calendar_collection_ids: ["work"],
        reminder_collection_ids: ["today"],
        initial_sync_since: "2026-05-31T08:00:00Z",
        sync_until: null,
        include_contacts: [],
        exclude_contacts: [],
        include_domains: [],
        exclude_domains: [],
        analysis_enabled: false,
        auto_sync: true,
        sync_interval_minutes: 60,
        scope_version: "a".repeat(64),
      },
      preview: {
        account_id: "account-1",
        initial_sync_since: "2026-05-31T08:00:00Z",
        collections: [
          { id: "inbox", name: "收件箱", channel: "email", estimated_count: 42 },
          { id: "work", name: "工作", channel: "calendar", estimated_count: 15 },
          { id: "today", name: "今天", channel: "reminder", estimated_count: null },
        ],
      },
      jobs: [
        {
          id: "job-r",
          source_kind: "reminder",
          status: "partial",
          discovered_count: 7,
          created_count: 4,
          updated_count: 1,
          failed_count: 2,
          completed_at: "2026-08-29T10:00:00Z",
        },
      ],
      channelAccountStatus: {
        account_id: "account-1",
        provider: "macos_local",
        status: "connected",
        cleanup_status: null,
        cleanup_error_code: null,
        cleanup_retryable: false,
        channels: [
          {
            source_kind: "apple_mail",
            channel: "email",
            source_ids: ["inbox"],
            sync_enabled: true,
            last_sync_at: null,
            record_count: null,
            latest_job: null,
          },
          {
            source_kind: "macos_calendar",
            channel: "calendar",
            source_ids: ["work"],
            sync_enabled: true,
            last_sync_at: null,
            record_count: null,
            latest_job: null,
          },
          {
            source_kind: "macos_reminder",
            channel: "reminder",
            source_ids: ["today"],
            sync_enabled: true,
            last_sync_at: "2026-08-29T10:00:00Z",
            record_count: 5,
            latest_job: {
              id: "job-r",
              status: "partial",
              failed_count: 2,
              created_at: null,
              started_at: null,
              completed_at: "2026-08-29T10:00:00Z",
            },
          },
        ],
      },
      busy: false,
      initialChoice: "90",
      customDate: "",
      selected: { email: ["inbox"], calendar: ["work"], reminder: ["today"] },
      onRefreshPermissions() {},
      onConnect() {},
      onInitialChoiceChange() {},
      onCustomDateChange() {},
      onToggleCollection() {},
      onPreview() {},
      onConfirmSync() {},
      onScan() {},
      onTogglePause() {},
      onDisconnect() {},
    }),
  );
  assert.match(html, /30 天/);
  assert.match(html, /90 天/);
  assert.match(html, /365 天/);
  assert.match(html, /自定义/);
  assert.equal((html.match(/type="checkbox"/g) ?? []).length, 3);
  assert.match(html, /预览读取范围/);
  assert.match(html, /确认并开始首次同步/);
  assert.match(html, /暂停自动同步/);
  assert.match(html, /立即扫描/);
  assert.match(html, /调整范围/);
  assert.match(html, /断开/);
  assert.match(html, /失败[\s\S]*?text-danger[^>]*>2</);
});

test("unconfirmed system permission cannot advance into connection or preview", () => {
  const Experience = module.LocalMacSourceExperience;
  const html = renderToStaticMarkup(
    React.createElement(Experience, {
      status: {
        ...status,
        sources: status.sources.map((source) =>
          source.source_kind === "macos_reminder"
            ? { ...source, permission: "not_determined", available: false }
            : source,
        ),
      },
      account: null,
      collections: [],
      scope: null,
      preview: null,
      jobs: [],
      busy: false,
      initialChoice: "90",
      customDate: "",
      selected: { email: [], calendar: [], reminder: [] },
      onRefreshPermissions() {},
      onConnect() {},
      onInitialChoiceChange() {},
      onCustomDateChange() {},
      onToggleCollection() {},
      onPreview() {},
      onConfirmSync() {},
      onScan() {},
      onTogglePause() {},
      onDisconnect() {},
    }),
  );
  assert.match(html, /重新检查权限/);
  assert.match(html, /不会假装已经授权/);
  assert.match(html, /连接这台 Mac/);
  assert.match(html, /连接这台 Mac<\/button>/);
  assert.match(html, /disabled=""[^>]*>[\s\S]*连接这台 Mac/);
  assert.doesNotMatch(html, /预览读取范围|确认并开始首次同步/);
});

test("capability boundary returns no local controls for SaaS or disabled builds", () => {
  const Boundary = module.LocalMacSourceBoundary;
  assert.equal(typeof Boundary, "function");
  assert.equal(
    renderToStaticMarkup(React.createElement(Boundary, { enabled: true, profile: "saas" })),
    "",
  );
  assert.equal(
    renderToStaticMarkup(React.createElement(Boundary, { enabled: false, profile: "desktop" })),
    "",
  );
});

test("permission actions are explicit per source and Apple Mail never claims a system prompt", () => {
  const Experience = module.LocalMacSourceExperience;
  const deniedStatus = {
    ...status,
    sources: status.sources.map((source) => ({
      ...source,
      permission: "not_determined",
      available: false,
    })),
  };
  const html = renderToStaticMarkup(
    React.createElement(Experience, {
      status: deniedStatus,
      account: null,
      collections: [],
      scope: null,
      preview: null,
      jobs: [],
      channelAccountStatus: null,
      permissionActions: { apple_mail: "open_mail_and_retry" },
      busy: false,
      permissionBusySource: null,
      initialChoice: "90",
      customDate: "",
      selected: { email: [], calendar: [], reminder: [] },
      onRefreshPermissions() {},
      onRequestPermission() {},
      onConnect() {},
      onInitialChoiceChange() {},
      onCustomDateChange() {},
      onToggleCollection() {},
      onPreview() {},
      onConfirmSync() {},
      onRescanChannel() {},
      onToggleChannel() {},
      onDisconnect() {},
      onRetryCleanup() {},
    }),
  );
  assert.equal((html.match(/data-permission-request=/g) ?? []).length, 3);
  assert.match(html, /请求日历权限/);
  assert.match(html, /请求提醒事项权限/);
  assert.match(html, /请先打开 Apple Mail，然后重新检查/);
  assert.doesNotMatch(html, /Apple Mail.*已弹出|已请求 Apple Mail 系统权限/s);
  assert.match(html, /disabled=""[^>]*>[\s\S]*连接这台 Mac/);
});

test("persisted channel status drives independent controls and never fabricates null history", () => {
  const Experience = module.LocalMacSourceExperience;
  const html = renderToStaticMarkup(
    React.createElement(Experience, {
      status,
      account: {
        id: "account-1",
        provider: "macos_local",
        primary_email: null,
        display_name: "这台 Mac",
        channels: ["email", "calendar", "reminder"],
        status: "connected",
        connected_at: "2026-08-29T08:00:00Z",
      },
      collections: [],
      scope: null,
      preview: null,
      jobs: [
        { id: "mail-live", source_kind: "email", status: "running" },
        { id: "mail-failed", source_kind: "email", status: "failed", failed_count: 3 },
      ],
      channelAccountStatus: {
        account_id: "account-1",
        provider: "macos_local",
        status: "connected",
        cleanup_status: null,
        cleanup_error_code: null,
        cleanup_retryable: false,
        channels: [
          {
            source_kind: "apple_mail",
            channel: "email",
            source_ids: ["mail-source"],
            sync_enabled: false,
            last_sync_at: "2026-08-28T08:00:00Z",
            record_count: 42,
            latest_job: {
              id: "mail-job",
              status: "partial",
              failed_count: 3,
              created_at: "2026-08-28T07:00:00Z",
              started_at: "2026-08-28T07:01:00Z",
              completed_at: "2026-08-28T08:00:00Z",
            },
          },
          {
            source_kind: "macos_calendar",
            channel: "calendar",
            source_ids: [],
            sync_enabled: null,
            last_sync_at: null,
            record_count: null,
            latest_job: null,
          },
          {
            source_kind: "macos_reminder",
            channel: "reminder",
            source_ids: ["reminder-source"],
            sync_enabled: true,
            last_sync_at: null,
            record_count: null,
            latest_job: null,
          },
        ],
      },
      permissionActions: {},
      busy: false,
      permissionBusySource: null,
      initialChoice: "90",
      customDate: "",
      selected: { email: [], calendar: [], reminder: [] },
      onRefreshPermissions() {},
      onRequestPermission() {},
      onConnect() {},
      onInitialChoiceChange() {},
      onCustomDateChange() {},
      onToggleCollection() {},
      onPreview() {},
      onConfirmSync() {},
      onRescanChannel() {},
      onToggleChannel() {},
      onDisconnect() {},
      onRetryCleanup() {},
    }),
  );
  assert.match(html, /记录总数[\s\S]*42/);
  assert.match(html, /失败[\s\S]*3/);
  assert.match(html, /同步失败/);
  assert.match(html, /mail-live · mail-failed · 仍有任务进行中/);
  assert.match(html, /恢复自动同步/);
  assert.match(html, /暂停自动同步/);
  assert.equal((html.match(/data-channel-rescan=/g) ?? []).length, 3);
  assert.match(html, /暂无或未知/);
  assert.doesNotMatch(html, /尚未同步[\s\S]*本次记录[\s\S]*0/);
});

test("disconnected cleanup failure remains visible with a reachable retry", () => {
  const Experience = module.LocalMacSourceExperience;
  const html = renderToStaticMarkup(
    React.createElement(Experience, {
      status,
      account: {
        id: "account-1",
        provider: "macos_local",
        primary_email: null,
        display_name: "这台 Mac",
        channels: ["email", "calendar", "reminder"],
        status: "disconnected",
        connected_at: null,
        disconnect_policy: "delete_imported",
      },
      collections: [],
      scope: null,
      preview: null,
      jobs: [],
      channelAccountStatus: {
        account_id: "account-1",
        provider: "macos_local",
        status: "disconnected",
        cleanup_status: "failed",
        cleanup_error_code: "cleanup_failed",
        cleanup_retryable: true,
        channels: [],
      },
      permissionActions: {},
      busy: false,
      permissionBusySource: null,
      initialChoice: "90",
      customDate: "",
      selected: { email: [], calendar: [], reminder: [] },
      onRefreshPermissions() {},
      onRequestPermission() {},
      onConnect() {},
      onInitialChoiceChange() {},
      onCustomDateChange() {},
      onToggleCollection() {},
      onPreview() {},
      onConfirmSync() {},
      onRescanChannel() {},
      onToggleChannel() {},
      onDisconnect() {},
      onRetryCleanup() {},
    }),
  );
  assert.match(html, /本地连接已断开/);
  assert.match(html, /清理未完成/);
  assert.match(html, /cleanup_failed/);
  assert.match(html, /data-retry-local-cleanup/);
});
