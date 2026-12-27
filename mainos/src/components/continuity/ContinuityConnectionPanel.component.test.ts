/// <reference types="node" />

import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { after } from "node:test";
import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

const { JSDOM } = createRequire(import.meta.url)("jsdom") as {
  JSDOM: new (html: string) => { window: { document: Document } };
};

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
  .ssrLoadModule("/src/components/continuity/ContinuityConnectionPanel.tsx")
  .catch(() => ({}));

after(async () => vite.close());

test("provider choices enable only a truthfully available configured Microsoft provider", () => {
  const Choices = module.ContinuityProviderChoices;
  assert.equal(typeof Choices, "function");
  const html = renderToStaticMarkup(
    React.createElement(Choices, {
      providers: [
        {
          provider: "microsoft_graph",
          channels: ["email", "calendar"],
          availability: "available",
          configured: true,
        },
      ],
      deploymentProfile: "saas",
      onConnect() {},
    }),
  );
  assert.match(html, /Microsoft Outlook \/ Microsoft 365/);
  assert.match(html, /Google Workspace/);
  assert.match(html, /后续接入/);
  assert.doesNotMatch(html, /IMAP|CalDAV/);
  assert.equal((html.match(/data-provider-action=/g) ?? []).length, 2);
  assert.match(html, /data-provider-action="microsoft_graph"[^>]*>/);
  assert.match(html, /data-provider-action="google_workspace"[^>]*disabled/);
});

test("missing backend availability fails closed and legacy connectors follow profile", () => {
  const Choices = module.ContinuityProviderChoices;
  assert.equal(typeof Choices, "function");
  const html = renderToStaticMarkup(
    React.createElement(Choices, {
      providers: [{ provider: "microsoft_graph", channels: ["email", "calendar"] }],
      deploymentProfile: "local_legacy",
      onConnect() {},
    }),
  );
  assert.match(html, /当前不可连接/);
  assert.match(html, /IMAP/);
  assert.match(html, /CalDAV/);
  assert.match(html, /data-provider-action="microsoft_graph"[^>]*disabled/);
});

test("scope editor exposes bounded first-sync options and explicit opt-in toggles", () => {
  const Scope = module.ContinuityScopeEditor;
  assert.equal(typeof Scope, "function");
  const html = renderToStaticMarkup(
    React.createElement(Scope, {
      account: {
        id: "account-1",
        provider: "microsoft_graph",
        primary_email: "ceo@example.com",
        display_name: "CEO",
        channels: ["email", "calendar"],
        status: "connected",
        connected_at: "2026-08-27T00:00:00Z",
      },
      collections: [],
      scope: null,
      hydrating: false,
      onSave: async () => {},
      onSync: async () => {},
      onReauthorize: async () => {},
    }),
  );
  assert.match(html, /30 天/);
  assert.match(html, /90 天/);
  assert.match(html, /365 天/);
  assert.match(html, /自定义日期/);
  assert.match(html, /自动分析候选/);
  assert.match(html, /自动同步/);
  assert.match(html, /立即同步/);
});

test("disconnected account cannot enqueue manual sync before reauthorization", () => {
  const Scope = module.ContinuityScopeEditor;
  const html = renderToStaticMarkup(
    React.createElement(Scope, {
      account: {
        id: "account-1",
        provider: "microsoft_graph",
        primary_email: "ceo@example.com",
        display_name: "CEO",
        channels: ["email"],
        status: "disconnected",
        connected_at: "2026-08-27T00:00:00Z",
      },
      collections: [],
      scope: null,
      hydrating: false,
      onSave: async () => {},
      onSync: async () => {},
      onReauthorize: async () => {},
    }),
  );
  const document = new JSDOM(html).window.document;
  assert.ok(document.querySelector("[data-manual-sync][disabled]"));
  assert.match(html, /重新授权后才能同步/);
});

test("failed disconnect cleanup is truthful and retries without a new retention dialog", () => {
  const Lifecycle = module.ContinuityDisconnectLifecycleStatus;
  assert.equal(typeof Lifecycle, "function");
  const html = renderToStaticMarkup(
    React.createElement(Lifecycle, {
      account: {
        id: "account-1",
        provider: "microsoft_graph",
        primary_email: "ceo@example.com",
        display_name: "CEO",
        channels: ["email"],
        status: "disconnected",
        connected_at: "2026-08-27T00:00:00Z",
        disconnect_policy: "delete_imported",
        disconnect_cleanup_status: "failed",
        disconnect_cleanup_error_code: "cleanup_failed",
        provider_revoke_status: "unsupported",
        provider_revoke_error_code: null,
      },
      busy: false,
      onRetry() {},
    }),
  );
  const document = new JSDOM(html).window.document;
  assert.match(html, /本地连接已断开/);
  assert.match(html, /清理未完成/);
  assert.match(html, /服务不支持远端撤销/);
  assert.ok(document.querySelector("[data-retry-disconnect-cleanup]"));
  assert.doesNotMatch(html, /确认断开|保留已导入|删除已导入/);
});

test("stale cleanup and provider authorization guidance remain safely actionable", () => {
  const Lifecycle = module.ContinuityDisconnectLifecycleStatus;
  assert.equal(typeof Lifecycle, "function");
  const account = {
    id: "account-stale-cleanup",
    provider: "microsoft_graph",
    primary_email: "owner@example.test",
    display_name: "Owner",
    channels: ["email"],
    status: "disconnected",
    connected_at: null,
    disconnect_policy: "delete_imported",
    disconnect_cleanup_status: "running",
    disconnect_cleanup_retryable: true,
    disconnect_cleanup_error_code: null,
    provider_revoke_status: "needs_user_action",
    provider_revoke_error_code: "revoke_requires_user_action",
    provider_authorization_management_url: "https://myaccount.microsoft.com/consent",
  };
  const markup = renderToStaticMarkup(
    React.createElement(Lifecycle, {
      account,
      onRetry: () => undefined,
    }),
  );
  const document = new JSDOM(markup).window.document;

  assert.ok(document.querySelector("[data-retry-disconnect-cleanup]"));
  const link = document.querySelector("[data-provider-authorization-management]");
  assert.equal(link?.getAttribute("href"), "https://myaccount.microsoft.com/consent");
  assert.equal(link?.getAttribute("target"), "_blank");
  assert.match(document.body.textContent ?? "", /本地连接已断开/);
  assert.match(document.body.textContent ?? "", /Microsoft/);
});

test("scope editor hydrates exact persisted scope before allowing a replacement", () => {
  const Scope = module.ContinuityScopeEditor;
  assert.equal(typeof Scope, "function");
  const html = renderToStaticMarkup(
    React.createElement(Scope, {
      account: {
        id: "account-1",
        provider: "microsoft_graph",
        primary_email: "ceo@example.com",
        display_name: "CEO",
        channels: ["email", "calendar"],
        status: "connected",
        connected_at: "2026-08-27T00:00:00Z",
      },
      collections: [
        {
          id: "provider-inbox",
          name: "Inbox",
          channel: "email",
          web_url: null,
          local_source_id: "email-source-1",
        },
        {
          id: "provider-calendar",
          name: "Board",
          channel: "calendar",
          web_url: null,
          local_source_id: "calendar-source-1",
        },
      ],
      scope: {
        email_collection_ids: ["provider-inbox"],
        calendar_collection_ids: ["provider-calendar"],
        initial_sync_since: "2026-05-29T03:14:15Z",
        sync_until: null,
        include_contacts: ["alice@example.com"],
        exclude_contacts: ["bulk@example.com"],
        include_domains: ["trusted.example"],
        exclude_domains: ["bulk.example"],
        analysis_enabled: true,
        auto_sync: true,
        sync_interval_minutes: 240,
        scope_version: "a".repeat(64),
      },
      hydrating: false,
      onSave: async () => {},
      onSync: async () => {},
      onReauthorize: async () => {},
    }),
  );
  const document = new JSDOM(html).window.document;
  assert.equal(document.querySelectorAll("[data-collection-id][checked]").length, 2);
  assert.equal(
    (document.querySelector('[aria-label="包含联系人"]') as HTMLTextAreaElement).value,
    "alice@example.com",
  );
  assert.equal(
    (document.querySelector('[aria-label="排除联系人"]') as HTMLTextAreaElement).value,
    "bulk@example.com",
  );
  assert.equal(
    (document.querySelector('[aria-label="包含域名"]') as HTMLTextAreaElement).value,
    "trusted.example",
  );
  assert.equal(
    (document.querySelector('[aria-label="排除域名"]') as HTMLTextAreaElement).value,
    "bulk.example",
  );
  assert.equal(
    (document.querySelector('[aria-label="自动分析候选"]') as HTMLInputElement).checked,
    true,
  );
  assert.equal(
    (document.querySelector('[aria-label="自动同步"]') as HTMLInputElement).checked,
    true,
  );
  assert.ok(
    document.querySelector("[data-scope-save][disabled]"),
    "unchanged hydrated scope must not be submitted",
  );
  assert.match(html, /2026-05-29/);
  assert.match(
    (document.querySelector('[aria-label="首次同步开始日期"]') as HTMLInputElement).max,
    /^\d{4}-\d{2}-\d{2}$/,
  );
});

test("disconnect dialog requires a real impact preview and an explicit retention choice", () => {
  const Dialog = module.ContinuityDisconnectDialog;
  assert.equal(typeof Dialog, "function");
  const account = {
    id: "account-1",
    provider: "microsoft_graph",
    primary_email: "ceo@example.test",
    display_name: "CEO",
    channels: ["email", "calendar"],
    status: "connected",
    connected_at: "2026-08-27T00:00:00Z",
  };
  const preview = {
    source_documents: 12,
    candidate_memories: 3,
    confirmed_memories: 2,
    actions: 4,
    decisions: 1,
    continuity_items: 5,
    active_jobs: 1,
  };
  const html = renderToStaticMarkup(
    React.createElement(Dialog, {
      account,
      preview,
      policy: null,
      busy: false,
      onPolicyChange() {},
      onCancel() {},
      onConfirm() {},
    }),
  );
  const document = new JSDOM(html).window.document;
  assert.match(html, /12 个来源文档/);
  assert.match(html, /3 条候选记忆/);
  assert.match(html, /2 条已确认记忆/);
  assert.match(html, /4 个行动/);
  assert.match(html, /1 条决策/);
  assert.match(html, /5 个连续事项条目/);
  assert.ok(document.querySelector("[data-disconnect-confirm][disabled]"));
  assert.equal(document.querySelectorAll('input[name="disconnect-policy"]:checked').length, 0);

  const chosen = renderToStaticMarkup(
    React.createElement(Dialog, {
      account,
      preview,
      policy: "keep_imported",
      busy: false,
      onPolicyChange() {},
      onCancel() {},
      onConfirm() {},
    }),
  );
  const chosenDocument = new JSDOM(chosen).window.document;
  assert.equal(
    chosenDocument.querySelectorAll('input[name="disconnect-policy"]:checked').length,
    1,
  );
  assert.ok(chosenDocument.querySelector("[data-disconnect-confirm]:not([disabled])"));
});

test("sync batch renders each channel outcome without claiming false completion", () => {
  const Status = module.ContinuityJobBatchStatus;
  assert.equal(typeof Status, "function");
  const html = renderToStaticMarkup(
    React.createElement(Status, {
      jobs: [
        { id: "email-job", source_kind: "email", status: "succeeded" },
        {
          id: "calendar-job",
          source_kind: "calendar",
          status: "failed",
          error_code: "reauthorization_required",
        },
      ],
    }),
  );
  assert.match(html, /部分渠道未完成/);
  assert.match(html, /邮件.*同步完成/s);
  assert.match(html, /日历.*需要重新授权/s);
  assert.doesNotMatch(html, /全部同步完成/);
});

test("E1 and E2 coexist without rendering or mutating local accounts in Microsoft UI", () => {
  const filterAccounts = module.microsoftContinuityAccounts;
  const preserveScope = module.microsoftScopeCommand;
  assert.equal(typeof filterAccounts, "function");
  assert.equal(typeof preserveScope, "function");
  const microsoft = {
    id: "microsoft-account",
    provider: "microsoft_graph",
    channels: ["email", "calendar"],
  };
  const local = {
    id: "local-account",
    provider: "macos_local",
    channels: ["email", "calendar", "reminder"],
  };
  assert.deepEqual(filterAccounts([local, microsoft]), [microsoft]);
  const command = preserveScope(
    {
      expected_scope_version: "a".repeat(64),
      email_collection_ids: ["inbox"],
      calendar_collection_ids: ["calendar"],
      initial_sync_since: "2026-05-29T03:14:15Z",
      analysis_enabled: false,
      auto_sync: true,
      sync_interval_minutes: 60,
    },
    {
      reminder_collection_ids: ["local-reminders"],
    },
  );
  assert.deepEqual(command.reminder_collection_ids, ["local-reminders"]);
});
