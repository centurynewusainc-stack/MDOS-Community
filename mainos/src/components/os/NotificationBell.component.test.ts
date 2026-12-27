/// <reference types="node" />
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { after } from "node:test";
import { fileURLToPath } from "node:url";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import react from "@vitejs/plugin-react";
import { createServer } from "vite";

const { JSDOM } = createRequire(import.meta.url)("jsdom");
const vite = await createServer({
  root: fileURLToPath(new URL("../../..", import.meta.url)),
  configFile: false,
  appType: "custom",
  logLevel: "silent",
  server: { middlewareMode: true, hmr: false, watch: null },
  ssr: { noExternal: ["@tanstack/react-router"] },
  resolve: { alias: { "@": fileURLToPath(new URL("../../../src", import.meta.url)) } },
  plugins: [
    {
      name: "notification-boundaries",
      enforce: "pre",
      resolveId(source) {
        if (source === "@tanstack/react-router") return "\0notification-router";
        if (source === "@/lib/api/client" || /\/src\/lib\/api\/client(\.ts)?$/.test(source))
          return "\0notification-api";
      },
      load(id) {
        if (id === "\0notification-router")
          return "export const useRouter = () => window.__notificationRouter;";
        if (id === "\0notification-api")
          return "export const notificationAPI = {list: (...args) => window.__notificationAPI.list(...args), streamTicket: (...args) => window.__notificationAPI.streamTicket(...args), markRead: (...args) => window.__notificationAPI.markRead(...args)}; export const API_BASE = '/api/v1';";
      },
    },
    react(),
  ],
});
after(() => vite.close());
const { NotificationBell } = await vite.ssrLoadModule("/src/components/os/NotificationBell.tsx");

for (const [link, destination] of [
  ["/daily", "/daily"],
  ["/daily?tab=actions", "/daily"],
  ["/knowledge?document=doc", "/knowledge"],
  ["/projects/one", "/projects"],
  ["/agents", "/agents"],
  ["https://outside.example/daily", "/"],
  ["/daily-untrusted", "/"],
]) {
  test(`clicking notification ${link} navigates to controlled route ${destination}`, async () => {
    const dom = new JSDOM("<div id='root'></div>", { url: "http://localhost" });
    const globals = globalThis as unknown as Record<string, unknown>;
    const previous = {
      window: globals.window,
      document: globals.document,
      IS_REACT_ACT_ENVIRONMENT: globals.IS_REACT_ACT_ENVIRONMENT,
    };
    Object.assign(globals, {
      window: dom.window,
      document: dom.window.document,
      IS_REACT_ACT_ENVIRONMENT: true,
    });
    const navigations: unknown[] = [];
    const read: string[][] = [];
    dom.window.__notificationRouter = { navigate: (options: unknown) => navigations.push(options) };
    dom.window.__notificationAPI = {
      list: async () => ({
        unread: 1,
        items: [
          {
            id: "notice-1",
            type: "action_reminder",
            title: "行动今日到期",
            body: "",
            link,
            is_read: false,
          },
        ],
      }),
      streamTicket: async () => {
        throw new Error("stream unavailable in test");
      },
      markRead: async (...args: string[]) => {
        read.push(args);
      },
    };
    const root = createRoot(dom.window.document.getElementById("root")!);
    try {
      await act(async () => root.render(React.createElement(NotificationBell, { orgId: "org-1" })));
      await act(async () => dom.window.document.querySelector("button").click());
      const notice = Array.from(dom.window.document.querySelectorAll("button")).find((button) =>
        (button as HTMLButtonElement).textContent?.includes("行动今日到期"),
      ) as HTMLButtonElement;
      assert.ok(notice, dom.window.document.body.innerHTML);
      await act(async () => notice.click());
      assert.deepEqual(navigations, [
        link.startsWith("/knowledge?")
          ? { to: "/knowledge", search: { document: "doc" } }
          : { to: destination },
      ]);
      assert.deepEqual(read, [["org-1", "notice-1"]]);
      assert.equal(
        dom.window.document.querySelector("button").getAttribute("aria-label"),
        "通知中心",
      );
    } finally {
      await act(async () => root.unmount());
      Object.assign(globals, previous);
      dom.window.close();
    }
  });
}
