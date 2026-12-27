import assert from "node:assert/strict";
import test, { after } from "node:test";
import { fileURLToPath } from "node:url";

import { createServer } from "vite";

const rootDir = fileURLToPath(new URL("../..", import.meta.url));
const vite = await createServer({
  root: rootDir,
  configFile: false,
  appType: "custom",
  logLevel: "silent",
  server: { middlewareMode: true, hmr: false, watch: null },
  resolve: { alias: { "@": fileURLToPath(new URL("../../src", import.meta.url)) } },
});
const apiClient = await vite.ssrLoadModule("/src/lib/api/client.ts");
const continuity = await vite.ssrLoadModule("/src/lib/continuity.ts").catch(() => ({}));
after(async () => vite.close());

test("Stage E client exposes reads and candidate analysis but no provider writes", () => {
  const emailAPI = (apiClient as Record<string, any>).emailAPI;
  const calendarAPI = (apiClient as Record<string, any>).calendarAPI;
  const continuityAPI = (apiClient as Record<string, any>).continuityAPI;

  assert.equal(typeof emailAPI?.listMessages, "function");
  assert.equal(typeof emailAPI?.getMessage, "function");
  assert.equal(typeof emailAPI?.getThread, "function");
  assert.equal(typeof emailAPI?.analyzeMessage, "function");
  assert.equal(emailAPI?.send, undefined);
  assert.equal(emailAPI?.reply, undefined);
  assert.equal(emailAPI?.archive, undefined);
  assert.equal(emailAPI?.deleteMessage, undefined);
  assert.equal(emailAPI?.markRead, undefined);
  assert.equal(emailAPI?.move, undefined);

  assert.equal(typeof calendarAPI?.listEvents, "function");
  assert.equal(typeof calendarAPI?.getEvent, "function");
  assert.equal(typeof calendarAPI?.analyzeEvent, "function");
  assert.equal(calendarAPI?.createEvent, undefined);
  assert.equal(calendarAPI?.updateEvent, undefined);
  assert.equal(calendarAPI?.cancelEvent, undefined);
  assert.equal(calendarAPI?.acceptEvent, undefined);
  assert.equal(calendarAPI?.declineEvent, undefined);

  assert.equal(typeof continuityAPI?.listProviders, "function");
  assert.equal(typeof continuityAPI?.listThreads, "function");
  assert.equal(typeof continuityAPI?.listLinkCandidates, "function");
  assert.equal(typeof continuityAPI?.confirmThread, "function");
  assert.equal(typeof continuityAPI?.rejectThread, "function");
});

test("continuity thread client sends bounded list and timeline cursors", async () => {
  const continuityAPI = (apiClient as Record<string, any>).continuityAPI;
  const originalFetch = globalThis.fetch;
  const urls: string[] = [];
  globalThis.fetch = (async (input: string | URL | Request) => {
    urls.push(String(input));
    return new Response(JSON.stringify({ items: [], next_cursor: null, page_size: 25 }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;
  try {
    await continuityAPI.listThreads("org-1", "confirmed", {
      search: "board",
      cursor: "thread-cursor",
      page_size: 25,
    });
    await continuityAPI.getThread("org-1", "thread-1", {
      cursor: "timeline-cursor",
      page_size: 25,
    });
  } finally {
    globalThis.fetch = originalFetch;
  }

  const list = new URL(urls[0]);
  assert.equal(list.pathname, "/api/v1/continuity/threads");
  assert.equal(list.searchParams.get("status"), "confirmed");
  assert.equal(list.searchParams.get("search"), "board");
  assert.equal(list.searchParams.get("cursor"), "thread-cursor");
  assert.equal(list.searchParams.get("page_size"), "25");
  const detail = new URL(urls[1]);
  assert.equal(detail.pathname, "/api/v1/continuity/threads/thread-1");
  assert.equal(detail.searchParams.get("cursor"), "timeline-cursor");
  assert.equal(detail.searchParams.get("page_size"), "25");
});

test("OAuth callback presentation is bounded, truthful, and never exposes account ids", () => {
  const present = (continuity as Record<string, any>).continuityOAuthCallbackNotice;
  assert.equal(typeof present, "function");
  assert.deepEqual(present("?continuity_connected=10d70a1a-8b3e-4c19-8127-026fb9ba7e52&keep=1"), {
    kind: "success",
    message: "Microsoft Outlook / Microsoft 365 已连接。请在设置中确认读取范围后再开始同步。",
    cleanedSearch: "?keep=1",
  });
  assert.deepEqual(present("?continuity_error=consent_denied"), {
    kind: "error",
    message: "Microsoft 授权未完成。你可以返回设置后重新授权。",
    cleanedSearch: "",
  });
  assert.deepEqual(present("?continuity_error=unknown_provider_payload"), {
    kind: "error",
    message: "Microsoft 连接未完成。请返回设置检查连接后重试。",
    cleanedSearch: "",
  });
  assert.deepEqual(present("?continuity_connected=not-a-uuid&keep=1"), {
    kind: "error",
    message: "Microsoft 连接未完成。请返回设置检查连接后重试。",
    cleanedSearch: "?keep=1",
  });
  assert.deepEqual(
    present(
      "?continuity_connected=10d70a1a-8b3e-4c19-8127-026fb9ba7e52&continuity_connected=second&keep=1",
    ),
    {
      kind: "error",
      message: "Microsoft 连接未完成。请返回设置检查连接后重试。",
      cleanedSearch: "?keep=1",
    },
  );
  assert.deepEqual(
    present("?continuity_connected=10d70a1a-8b3e-4c19-8127-026fb9ba7e52&continuity_error=&keep=1"),
    {
      kind: "error",
      message: "Microsoft 连接未完成。请返回设置检查连接后重试。",
      cleanedSearch: "?keep=1",
    },
  );
  assert.equal(present("?keep=1"), null);
});

test("root callback effect replaces history once and emits one bounded toast", () => {
  const apply = (continuity as Record<string, any>).applyContinuityOAuthCallbackFeedback;
  assert.equal(typeof apply, "function");
  const calls: Array<Record<string, unknown>> = [];
  const handled = apply({
    search: "?continuity_error=attacker-secret&continuity_error=consent_denied&keep=1",
    pathname: "/settings",
    hash: "#connections",
    historyState: { key: "state" },
    replaceState: (state: unknown, title: string, url: string) =>
      calls.push({ type: "history", state, title, url }),
    notify: (kind: string, message: string) => calls.push({ type: "toast", kind, message }),
  });

  assert.equal(handled, true);
  assert.deepEqual(calls, [
    {
      type: "toast",
      kind: "error",
      message: "Microsoft 连接未完成。请返回设置检查连接后重试。",
    },
    {
      type: "history",
      state: { key: "state" },
      title: "",
      url: "/settings?keep=1#connections",
    },
  ]);
});

test("sync job presentation distinguishes every user-actionable state", () => {
  const present = (continuity as Record<string, any>).continuityJobPresentation;
  assert.equal(typeof present, "function");
  assert.deepEqual(present({ status: "queued" }), {
    tone: "neutral",
    title: "等待同步",
    detail: "任务已进入队列，可以离开此页面。",
  });
  assert.equal(present({ status: "running" }).title, "正在同步");
  assert.equal(
    present({ status: "queued", error_code: "rate_limited" }).title,
    "服务限流，稍后继续",
  );
  assert.equal(
    present({ status: "failed", error_code: "reauthorization_required" }).action,
    "reauthorize",
  );
  assert.equal(present({ status: "failed" }).title, "同步未完成");
  assert.equal(present({ status: "succeeded" }).title, "同步完成");
});

test("multi-channel sync stays incomplete and preserves a successful channel beside failure", () => {
  const present = (continuity as Record<string, any>).continuityJobBatchPresentation;
  assert.equal(typeof present, "function");
  const running = present([
    { id: "email-job", source_kind: "email", status: "succeeded" },
    {
      id: "calendar-job",
      source_kind: "calendar",
      status: "queued",
      error_code: "provider_rate_limited",
    },
  ]);
  assert.equal(running.complete, false);
  assert.match(running.title, /同步仍在进行/);
  assert.match(running.detail, /1\/2/);
  assert.match(running.detail, /限流/);

  const divergent = present([
    { id: "email-job", source_kind: "email", status: "succeeded" },
    {
      id: "calendar-job",
      source_kind: "calendar",
      status: "failed",
      error_code: "reauthorization_required",
    },
  ]);
  assert.equal(divergent.complete, false);
  assert.match(divergent.title, /部分渠道未完成/);
  assert.match(divergent.detail, /1 个成功/);
  assert.match(divergent.detail, /1 个失败/);
  assert.equal(divergent.action, "reauthorize");
});

test("multi-job polling tracks every id through divergent outcomes with a bounded end", async () => {
  const poll = (continuity as Record<string, any>).pollContinuityJobBatch;
  assert.equal(typeof poll, "function");
  const attempts = new Map<string, number>();
  const snapshots: Array<Array<Record<string, unknown>>> = [];
  const result = await poll(
    [
      { id: "email-job", status: "queued" },
      { id: "calendar-job", status: "queued" },
    ],
    {
      load: async (jobId: string) => {
        const attempt = (attempts.get(jobId) ?? 0) + 1;
        attempts.set(jobId, attempt);
        if (jobId === "email-job") {
          return { id: jobId, source_kind: "email", status: "succeeded" };
        }
        return attempt === 1
          ? {
              id: jobId,
              source_kind: "calendar",
              status: "queued",
              error_code: "provider_rate_limited",
            }
          : {
              id: jobId,
              source_kind: "calendar",
              status: "failed",
              error_code: "reauthorization_required",
            };
      },
      wait: async () => {},
      onUpdate: (jobs: Array<Record<string, unknown>>) =>
        snapshots.push(jobs.map((job) => ({ ...job }))),
      maxRounds: 3,
    },
  );

  assert.equal(attempts.get("email-job"), 1);
  assert.equal(attempts.get("calendar-job"), 2);
  assert.equal(snapshots[0].find((job) => job.id === "email-job")?.status, "succeeded");
  assert.equal(snapshots[0].find((job) => job.id === "calendar-job")?.status, "queued");
  assert.equal(result.find((job: any) => job.id === "email-job")?.status, "succeeded");
  assert.equal(result.find((job: any) => job.id === "calendar-job")?.status, "failed");
});

test("multi-job polling ignores late responses after unmount cancellation", async () => {
  const poll = (continuity as Record<string, any>).pollContinuityJobBatch;
  assert.equal(typeof poll, "function");
  const controller = new AbortController();
  const updates: unknown[] = [];
  let release!: () => void;
  const blocked = new Promise<void>((resolve) => (release = resolve));
  const running = poll([{ id: "email-job", status: "queued" }], {
    load: async () => {
      await blocked;
      return { id: "email-job", source_kind: "email", status: "succeeded" };
    },
    wait: async () => {},
    onUpdate: (jobs: unknown) => updates.push(jobs),
    signal: controller.signal,
    maxRounds: 2,
  });
  controller.abort();
  release();
  await running;
  assert.deepEqual(updates, []);
});

test("unavailable evidence is always redacted and retention previews stay distinct", () => {
  const presentEvidence = (continuity as Record<string, any>).evidencePresentation;
  const presentRetention = (continuity as Record<string, any>).retentionPresentation;
  assert.equal(typeof presentEvidence, "function");
  assert.deepEqual(presentEvidence("evidence_unavailable"), {
    available: false,
    label: "证据不可用",
    detail: "来源已删除、撤权或超出当前访问范围。历史正文不会显示。",
  });
  assert.equal(presentEvidence("source_deleted").available, false);

  assert.deepEqual(presentRetention("keep_imported"), {
    title: "保留已导入证据",
    detail: "停止同步并清除连接凭据；当前本地来源快照和证据继续保留。",
    destructive: false,
  });
  assert.deepEqual(presentRetention("delete_imported"), {
    title: "移除已导入来源",
    detail: "停止同步并清除凭据；来源文档会被软删除，仅保留标记为证据不可用的已确认记忆。",
    destructive: true,
  });
});

test("first sync defaults to 90 days and validates a custom past date", () => {
  const resolve = (continuity as Record<string, any>).resolveInitialSyncSince;
  assert.equal(typeof resolve, "function");
  const now = new Date("2026-08-27T12:00:00.000Z");
  assert.equal(resolve("90", undefined, now), "2026-05-29T12:00:00.000Z");
  assert.equal(resolve("custom", "2026-01-15", now), "2026-01-15T00:00:00.000Z");
  assert.throws(() => resolve("custom", "2027-01-01", now), /past_date_required/);
});

test("custom sync start rejects today by calendar date and exposes yesterday for the input", () => {
  const resolve = (continuity as Record<string, any>).resolveInitialSyncSince;
  const yesterday = (continuity as Record<string, any>).yesterdayCalendarDate;
  const now = new Date(2026, 7, 27, 23, 30, 0);
  assert.throws(() => resolve("custom", "2026-08-27", now), /past_date_required/);
  assert.equal(yesterday(now), "2026-08-26");
  assert.equal(resolve("custom", "2026-08-26", now), "2026-08-26T00:00:00.000Z");
});

test("analysis presentation distinguishes candidates, policy blocks, failures and stale evidence", () => {
  const present = (continuity as Record<string, any>).continuityAnalysisPresentation;
  assert.equal(typeof present, "function");
  assert.deepEqual(
    present({
      status: "completed",
      memory_ids: ["memory-1"],
      continuity_thread_id: "thread-1",
      error_code: null,
    }),
    {
      tone: "green",
      title: "候选已生成",
      detail: "1 条记忆候选，并形成连续事项候选。",
      candidateReady: true,
    },
  );
  assert.equal(
    present({ status: "completed", memory_ids: [], continuity_thread_id: null, error_code: null })
      .candidateReady,
    false,
  );
  assert.equal(
    present({ status: "ai_disabled", memory_ids: [], continuity_thread_id: null, error_code: null })
      .title,
    "AI 已关闭",
  );
  assert.equal(
    present({
      status: "content_policy_blocked",
      memory_ids: [],
      continuity_thread_id: null,
      error_code: "cloud_export_forbidden",
    }).title,
    "内容策略阻止分析",
  );
  assert.equal(
    present({
      status: "failed",
      memory_ids: [],
      continuity_thread_id: null,
      error_code: "analysis_provider_failed",
    }).title,
    "分析未完成",
  );
  assert.equal(
    present({
      status: "stale",
      memory_ids: [],
      continuity_thread_id: null,
      error_code: "analysis_source_changed",
    }).title,
    "来源已经变化",
  );
});

test("latest request controller ignores a late A response after B", async () => {
  const createController = (continuity as Record<string, any>).createLatestRequestController;
  assert.equal(typeof createController, "function");
  const controller = createController();
  const applied: string[] = [];
  let resolveA!: (value: string) => void;
  let resolveB!: (value: string) => void;
  const requestA = new Promise<string>((resolve) => (resolveA = resolve));
  const requestB = new Promise<string>((resolve) => (resolveB = resolve));
  const runA = controller.run(
    () => requestA,
    (value: string) => applied.push(value),
  );
  const runB = controller.run(
    () => requestB,
    (value: string) => applied.push(value),
  );
  resolveB("B");
  await runB;
  resolveA("A");
  await runA;
  assert.deepEqual(applied, ["B"]);
});

test("bounded calendar loader consumes multiple pages and deduplicates over one hundred events", async () => {
  const collect = (continuity as Record<string, any>).collectCalendarRange;
  assert.equal(typeof collect, "function");
  const first = Array.from({ length: 100 }, (_, index) => ({ id: `event-${index}` }));
  const second = Array.from({ length: 31 }, (_, index) => ({ id: `event-${index + 99}` }));
  const cursors: Array<string | undefined> = [];
  const result = await collect(async (cursor: string | undefined) => {
    cursors.push(cursor);
    return cursor
      ? { items: second, next_cursor: null, page_size: 100 }
      : { items: first, next_cursor: "page-2", page_size: 100 };
  });
  assert.deepEqual(cursors, [undefined, "page-2"]);
  assert.equal(result.items.length, 130);
  assert.equal(result.incomplete, false);
});

test("email end date becomes the next exclusive midnight", () => {
  const exclusiveEnd = (continuity as Record<string, any>).exclusiveEndDate;
  assert.equal(typeof exclusiveEnd, "function");
  assert.equal(exclusiveEnd("2026-08-27"), "2026-08-28T00:00:00.000Z");
  assert.equal(exclusiveEnd(""), undefined);
});
