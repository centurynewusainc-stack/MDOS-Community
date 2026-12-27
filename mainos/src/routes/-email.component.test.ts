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
  name: "email-route-test-boundaries",
  enforce: "pre",
  resolveId(source) {
    const ids: Record<string, string> = {
      "@tanstack/react-router": "\0email-router",
      "@/lib/auth/AuthProvider": "\0email-auth",
      "@/lib/api/client": "\0email-api",
      "@/components/os/Sidebar": "\0email-sidebar",
      "@/components/os/TopBar": "\0email-topbar",
      sonner: "\0email-sonner",
    };
    return ids[source];
  },
  load(id) {
    if (id === "\0email-router") return "export const createFileRoute = () => (config) => config;";
    if (id === "\0email-auth")
      return "export const useAuth = () => ({ user: null, org: null, loading: false });";
    if (id === "\0email-api") return "export const emailAPI = {}; export const continuityAPI = {};";
    if (id === "\0email-sidebar") return "export const Sidebar = () => null;";
    if (id === "\0email-topbar") return "export const TopBar = () => null;";
    if (id === "\0email-sonner") return "export const toast = { success() {}, error() {} };";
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
const module = await vite.ssrLoadModule("/src/routes/email.tsx");
after(async () => vite.close());

const summary = {
  id: "message-1",
  email_source_id: "source-1",
  account_id: "account-1",
  provider_message_id: "provider-1",
  conversation_id: "thread-1",
  subject: "董事会确认试点",
  from_address: "chair@example.com",
  sent_at: "2026-08-27T02:00:00Z",
  received_at: "2026-08-27T02:01:00Z",
  direction: "inbound",
  folder: "Inbox",
  category: "decision",
  awaiting_party: "self",
  evidence_status: "available",
  web_url: "https://outlook.office.com/mail/id/provider-1",
};

const detail = {
  ...summary,
  internet_message_id: "<provider-1@example.com>",
  to_addresses: ["ceo@example.com"],
  cc_addresses: [],
  markdown: "# 已确认\n\n董事会批准先做 90 天试点。\n\n<script>steal()</script>",
  content_hash: "hash-1",
  attachments: [
    {
      id: "attachment-1",
      provider_attachment_id: "provider-attachment-1",
      name: "试点范围.docx",
      mime_type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
      size_bytes: 2048,
      is_inline: false,
      status: "completed",
      document_id: "document-2",
      evidence_status: "available",
    },
  ],
};

const thread = {
  email_source_id: "source-1",
  conversation_id: "thread-1",
  awaiting_party: "self",
  latest_message_id: "message-1",
  messages: [
    {
      id: "message-1",
      provider_message_id: "provider-1",
      subject: "董事会确认试点",
      from_address: "chair@example.com",
      sent_at: "2026-08-27T02:00:00Z",
      direction: "inbound",
      evidence_status: "available",
      markdown: "董事会批准先做 90 天试点。",
      document_id: "document-1",
    },
  ],
};

test("email filters expose every server-backed review dimension", () => {
  const Filters = module.EmailFilterControls;
  assert.equal(typeof Filters, "function");
  const html = renderToStaticMarkup(
    React.createElement(Filters, {
      accounts: [],
      query: "",
      accountId: "",
      folder: "",
      category: "",
      dateFrom: "",
      dateTo: "",
      awaiting: "",
      onQueryChange() {},
      onAccountChange() {},
      onFolderChange() {},
      onCategoryChange() {},
      onDateFromChange() {},
      onDateToChange() {},
      onAwaitingChange() {},
      onSubmit() {},
    }),
  );
  const rendered = new JSDOM(html);
  const form = rendered.window.document.querySelector("form");
  assert.ok(form);
  for (const label of ["搜索邮件", "账号", "文件夹", "分类", "开始日期", "结束日期", "等待状态"]) {
    assert.ok(form.querySelector(`[aria-label="${label}"]`), `${label} filter is missing`);
  }
});

test("email workbench renders fetched detail, thread, attachment and candidate-only controls", () => {
  const Workbench = module.EmailEvidenceWorkbench;
  assert.equal(typeof Workbench, "function");
  const html = renderToStaticMarkup(
    React.createElement(Workbench, {
      messages: [summary],
      detail,
      thread,
      selectedId: "message-1",
      hasNextPage: true,
      onSelect() {},
      onNextPage() {},
      onAnalyze() {},
    }),
  );
  assert.match(html, /董事会批准先做 90 天试点/);
  assert.match(html, /试点范围\.docx/);
  assert.match(html, /完整会话/);
  assert.match(html, /等待我回复/);
  assert.match(html, /生成候选分析/);
  assert.match(html, /在 Outlook 中查看来源/);
  assert.doesNotMatch(html, /<script/);
  const rendered = new JSDOM(html);
  const buttonCopy = [...rendered.window.document.querySelectorAll("button")]
    .map((button) => button.textContent || "")
    .join(" ");
  assert.doesNotMatch(buttonCopy, /回复邮件|归档邮件|删除邮件|移动邮件|标记已读|发送邮件/);
});

test("unavailable email detail ignores cached body and exposes no source link", () => {
  const Workbench = module.EmailEvidenceWorkbench;
  assert.equal(typeof Workbench, "function");
  const html = renderToStaticMarkup(
    React.createElement(Workbench, {
      messages: [{ ...summary, evidence_status: "evidence_unavailable", web_url: null }],
      detail: {
        ...detail,
        evidence_status: "evidence_unavailable",
        web_url: null,
        markdown: "TOP SECRET SHOULD NEVER RENDER",
      },
      thread: null,
      selectedId: "message-1",
      hasNextPage: false,
      onSelect() {},
      onNextPage() {},
      onAnalyze() {},
    }),
  );
  assert.match(html, /证据不可用/);
  assert.doesNotMatch(html, /TOP SECRET/);
  assert.doesNotMatch(html, /Outlook/);
});

test("email analysis status does not expose candidate controls without a candidate thread", () => {
  const Workbench = module.EmailEvidenceWorkbench;
  assert.equal(typeof Workbench, "function");
  const html = renderToStaticMarkup(
    React.createElement(Workbench, {
      messages: [summary],
      detail,
      thread,
      selectedId: "message-1",
      hasNextPage: false,
      analysis: {
        status: "ai_disabled",
        memory_ids: [],
        continuity_thread_id: null,
        error_code: null,
      },
      onSelect() {},
      onNextPage() {},
      onAnalyze() {},
      onConfirmCandidate() {},
      onRejectCandidate() {},
    }),
  );
  assert.match(html, /AI 已关闭/);
  assert.doesNotMatch(html, /候选已生成|>确认<|>拒绝</);
});
