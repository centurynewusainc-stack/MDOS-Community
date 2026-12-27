/// <reference types="node" />

import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { after, afterEach, beforeEach } from "node:test";
import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { createServer, type Plugin } from "vite";

const { JSDOM } = createRequire(import.meta.url)("jsdom") as {
  JSDOM: new (...args: any[]) => any;
};
const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', {
  url: "http://localhost/daily",
  pretendToBeVisual: true,
});
Object.assign(globalThis, {
  window: dom.window,
  document: dom.window.document,
  HTMLElement: dom.window.HTMLElement,
  Event: dom.window.Event,
  MouseEvent: dom.window.MouseEvent,
  IS_REACT_ACT_ENVIRONMENT: true,
});
Object.defineProperty(globalThis, "navigator", {
  value: dom.window.navigator,
  configurable: true,
});

interface ResearchMocks {
  list: (...args: unknown[]) => Promise<unknown>;
  send: (...args: unknown[]) => Promise<unknown>;
  plan: (...args: unknown[]) => Promise<unknown>;
  confirm: (...args: unknown[]) => Promise<unknown>;
  startResearch: (...args: unknown[]) => Promise<unknown>;
  researchJobs: (...args: unknown[]) => Promise<unknown>;
  researchJob: (...args: unknown[]) => Promise<unknown>;
  runResearch: (...args: unknown[]) => Promise<unknown>;
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

declare global {
  var __researchMocks: ResearchMocks;
}

const mocks: Plugin = {
  name: "research-action-plan-boundaries",
  enforce: "pre",
  resolveId(source) {
    const ids: Record<string, string> = {
      "@tanstack/react-router": "\0research-router",
      "@/lib/api/client": "\0research-api",
      "@/components/ui/select": "\0research-select",
      "@/components/ui/Markdown": "\0research-markdown",
    };
    if (ids[source]) return ids[source];
    if (source.endsWith("/src/lib/api/client.ts")) return "\0research-api";
    if (source.endsWith("/src/components/ui/select.tsx")) return "\0research-select";
    if (source.endsWith("/src/components/ui/Markdown.tsx")) return "\0research-markdown";
    if (source === "virtual:research-api") return "\0research-api";
    if (source === "virtual:research-select") return "\0research-select";
    if (source === "virtual:research-markdown") return "\0research-markdown";
    if (source === "virtual:research-router") return "\0research-router";
  },
  load(id) {
    if (id === "\0research-router")
      return `
        import React from "react";
        export const Link = ({ to, search, children, ...props }) => React.createElement(
          "a",
          { href: to + (search?.document ? "?document=" + search.document : ""), ...props },
          children,
        );
      `;
    if (id === "\0research-api")
      return `
        export const chatAPI = {
          send: (...args) => globalThis.__researchMocks.send(...args),
          startResearch: (...args) => globalThis.__researchMocks.startResearch(...args),
          researchJobs: (...args) => globalThis.__researchMocks.researchJobs(...args),
          researchJob: (...args) => globalThis.__researchMocks.researchJob(...args),
          runResearch: (...args) => globalThis.__researchMocks.runResearch(...args),
        };
        export const workflowAPI = {
          list: (...args) => globalThis.__researchMocks.list(...args),
          textToTasks: (...args) => globalThis.__researchMocks.plan(...args),
          confirmCandidates: (...args) => globalThis.__researchMocks.confirm(...args),
        };
      `;
    if (id === "\0research-select")
      return `
        import React from "react";
        const collect = (node, values = [], labels = { value: "" }) => {
          React.Children.forEach(node, (child) => {
            if (!React.isValidElement(child)) return;
            if (child.props["aria-label"]) labels.value = child.props["aria-label"];
            if (typeof child.props.value === "string") {
              values.push({ value: child.props.value, label: child.props.children });
            }
            collect(child.props.children, values, labels);
          });
          return { values, labels };
        };
        export const Select = ({ value, onValueChange, children }) => {
          const { values, labels } = collect(children);
          return React.createElement(
            "select",
            { value, "aria-label": labels.value, onChange: (event) => onValueChange(event.target.value) },
            React.createElement("option", { value: "" }, "选择项目"),
            ...values.map((item) => React.createElement("option", { key: item.value, value: item.value }, item.label)),
          );
        };
        export const SelectContent = ({ children }) => children;
        export const SelectItem = ({ children }) => children;
        export const SelectTrigger = ({ children }) => children;
        export const SelectValue = () => null;
      `;
    if (id === "\0research-markdown")
      return `
        import React from "react";
        export const Markdown = ({ content, className }) => React.createElement("div", { className }, content);
      `;
  },
};

const rootDir = fileURLToPath(new URL("../../..", import.meta.url));
const vite = await createServer({
  root: rootDir,
  configFile: false,
  appType: "custom",
  logLevel: "silent",
  server: { middlewareMode: true, hmr: false, watch: null },
  resolve: {
    alias: [
      { find: "@tanstack/react-router", replacement: "virtual:research-router" },
      { find: "@/lib/api/client", replacement: "virtual:research-api" },
      { find: "@/components/ui/select", replacement: "virtual:research-select" },
      { find: "@/components/ui/Markdown", replacement: "virtual:research-markdown" },
      { find: "@", replacement: fileURLToPath(new URL("../../../src", import.meta.url)) },
    ],
  },
  plugins: [mocks, react()],
});
const { ResearchActionPlan } = await vite.ssrLoadModule(
  "/src/components/daily/ResearchActionPlan.tsx",
);

let mounted: Root | null = null;
const readyCapability = {
  mode: "local" as const,
  executable: true,
  reason: "ready",
  recovery_action: null,
  checked_at: "2026-09-06T00:00:00Z",
};
const projects = [
  {
    id: "project-1",
    organization_id: "org-1",
    code: "P1",
    name: "Alpha 项目",
    progress: 20,
    health: "on_track" as const,
  },
  {
    id: "project-2",
    organization_id: "org-1",
    code: "P2",
    name: "Beta 项目",
    progress: 40,
    health: "at_risk" as const,
  },
];

function candidateRun(id: string, summary: string, title = "待确认任务") {
  return {
    id,
    organization_id: "org-1",
    project_id: "project-1",
    workflow_type: "research_to_tasks",
    status: "awaiting_confirmation",
    result_summary: summary,
    input_payload: { purpose: "daily_secretary" as const, project_name: "Alpha 项目" },
    task_candidates: [
      {
        id: `${id}-candidate`,
        status: "candidate" as const,
        title,
        priority: "P1",
        tags: [],
        blocked_by_constraint_ids: [],
      },
    ],
  };
}

async function flush() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

async function renderPlan(overrides: Record<string, unknown> = {}) {
  const container = document.getElementById("root")!;
  await act(async () => {
    mounted = createRoot(container);
    mounted.render(
      React.createElement(ResearchActionPlan, {
        orgId: "org-1",
        userId: "user-1",
        projects,
        capability: readyCapability,
        capabilityStatus: "ready",
        ...overrides,
      }),
    );
  });
  await flush();
}

async function rerenderPlan(overrides: Record<string, unknown>) {
  assert.ok(mounted);
  await act(async () => {
    mounted!.render(
      React.createElement(ResearchActionPlan, {
        orgId: "org-1",
        userId: "user-1",
        projects,
        capability: readyCapability,
        capabilityStatus: "ready",
        ...overrides,
      }),
    );
  });
  await flush();
}

async function chooseProject(projectId: string) {
  const select = document.querySelector<HTMLSelectElement>('select[aria-label="目标项目"]')!;
  select.value = projectId;
  await act(async () => select.dispatchEvent(new Event("change", { bubbles: true })));
}

function buttonNamed(name: string): HTMLButtonElement {
  const button = [...document.querySelectorAll<HTMLButtonElement>("button")].find((item) =>
    item.textContent?.includes(name),
  );
  assert.ok(button, `missing button: ${name}`);
  return button;
}

beforeEach(() => {
  globalThis.__researchMocks = {
    list: async () => [],
    send: async () => ({
      conversation_id: "conversation-1",
      message_id: "message-1",
      content: "研究完成",
      model: "local-model",
      sources: [],
    }),
    plan: async () => ({
      id: "run-1",
      organization_id: "org-1",
      project_id: "project-2",
      workflow_type: "research_to_tasks",
      status: "awaiting_confirmation",
      task_candidates: [],
      result_summary: "计划完成",
    }),
    confirm: async () => {
      throw new Error("unexpected confirm");
    },
    startResearch: async (_org, body) =>
      researchJob({ project_id: (body as { project_id: string }).project_id }),
    researchJobs: async () => [],
    researchJob: async () => researchJob(),
    runResearch: async (...args) => globalThis.__researchMocks.send(...args),
  };
});

afterEach(async () => {
  if (mounted) await act(async () => mounted?.unmount());
  mounted = null;
  document.body.innerHTML = '<div id="root"></div>';
});

after(async () => {
  await vite.close();
  dom.window.close();
});

test("a selected project runs research before planning the returned server message", async () => {
  const calls: Array<{ name: string; args: unknown[] }> = [];
  globalThis.__researchMocks.startResearch = async (org, body) => {
    const payload = body as { request_id: string; message: string; project_id: string };
    assert.match(payload.request_id, /^[a-f\d-]{36}$/);
    calls.push({ name: "start", args: [org, payload.message, payload.project_id] });
    return researchJob({ project_id: payload.project_id });
  };
  globalThis.__researchMocks.send = async (...args) => {
    calls.push({ name: "research", args });
    return {
      conversation_id: "conversation-1",
      message_id: "message-1",
      content: "研究完成",
      model: "local-model",
      sources: [],
    };
  };
  globalThis.__researchMocks.plan = async (...args) => {
    calls.push({ name: "plan", args });
    return {
      id: "run-1",
      organization_id: "org-1",
      project_id: "project-2",
      workflow_type: "research_to_tasks",
      status: "awaiting_confirmation",
      task_candidates: [],
      result_summary: "计划完成",
    };
  };

  await renderPlan();
  await chooseProject("project-2");
  const question = document.querySelector<HTMLTextAreaElement>(
    'textarea[aria-label="工作问题（可选）"]',
  )!;
  const setTextareaValue = Object.getOwnPropertyDescriptor(
    dom.window.HTMLTextAreaElement.prototype,
    "value",
  )!.set!;
  setTextareaValue.call(question, "本周最需要推进什么？");
  await act(async () => {
    question.dispatchEvent(new Event("input", { bubbles: true }));
    question.dispatchEvent(new Event("change", { bubbles: true }));
  });
  const generate = buttonNamed("生成研究任务方案");
  await act(async () => generate.click());
  await flush();

  assert.deepEqual(calls, [
    { name: "start", args: ["org-1", "本周最需要推进什么？", "project-2"] },
    {
      name: "research",
      args: ["org-1", "research-job-1"],
    },
    {
      name: "plan",
      args: [
        "org-1",
        {
          project_id: "project-2",
          conversation_id: "conversation-1",
          message_id: "message-1",
          purpose: "daily_secretary",
        },
      ],
    },
  ]);
});

function researchJob(overrides: Record<string, unknown> = {}) {
  return {
    id: "research-job-1",
    organization_id: "org-1",
    user_id: "user-1",
    conversation_id: "saved-research-conversation",
    project_id: "project-1",
    question: "已保存的研究问题",
    status: "retryable",
    stage: "final_audit",
    started_at: "2026-09-07T00:00:00Z",
    updated_at: "2026-09-07T00:04:00Z",
    elapsed_seconds: 240,
    retryable: true,
    error_code: "research_retry_required",
    message_id: null,
    ...overrides,
  };
}

test("refresh restores research stage and active elapsed without invoking model", async () => {
  let modelCalls = 0;
  globalThis.__researchMocks.researchJobs = async () => [researchJob()];
  globalThis.__researchMocks.runResearch = async () => {
    modelCalls++;
    throw new Error("unexpected model");
  };
  await renderPlan();
  assert.match(document.body.textContent ?? "", /已保存的研究问题/);
  assert.match(document.body.textContent ?? "", /最终审计/);
  assert.match(document.body.textContent ?? "", /4 分 0 秒/);
  assert.ok(buttonNamed("继续研究"));
  assert.equal(modelCalls, 0);
});

test("explicit research recovery uses existing job then verified response for task planning", async () => {
  const calls: unknown[][] = [];
  globalThis.__researchMocks.researchJobs = async () => [
    researchJob({ status: "completed", message_id: "saved-message", retryable: false }),
  ];
  globalThis.__researchMocks.startResearch = async () => {
    throw new Error("must not create new research");
  };
  globalThis.__researchMocks.runResearch = async (...args) => {
    calls.push(args);
    return {
      conversation_id: "saved-research-conversation",
      message_id: "saved-message",
      content: "verified answer",
      model: "local",
      sources: [],
    };
  };
  globalThis.__researchMocks.plan = async (...args) => {
    calls.push(args);
    return candidateRun("from-saved-research", "完成任务规划");
  };
  await renderPlan();
  await act(async () => buttonNamed("继续任务规划").click());
  await flush();
  assert.deepEqual(calls, [
    ["org-1", "research-job-1"],
    [
      "org-1",
      {
        project_id: "project-1",
        conversation_id: "saved-research-conversation",
        message_id: "saved-message",
        purpose: "daily_secretary",
      },
    ],
  ]);
});

test("editing the question fences a pending research response before task planning", async () => {
  const response = deferred<unknown>();
  let planned = 0;
  globalThis.__researchMocks.runResearch = async () => response.promise;
  globalThis.__researchMocks.plan = async () => {
    planned++;
    return candidateRun("wrong", "wrong");
  };
  await renderPlan();
  await chooseProject("project-1");
  await act(async () => buttonNamed("生成研究任务方案").click());
  const textarea = document.querySelector<HTMLTextAreaElement>(
    'textarea[aria-label="工作问题（可选）"]',
  )!;
  const setter = Object.getOwnPropertyDescriptor(
    dom.window.HTMLTextAreaElement.prototype,
    "value",
  )!.set!;
  setter.call(textarea, "另一个研究问题");
  await act(async () => textarea.dispatchEvent(new Event("input", { bubbles: true })));
  await act(async () =>
    response.resolve({ conversation_id: "old", message_id: "old", content: "old", sources: [] }),
  );
  await flush();
  assert.equal(planned, 0);
});

function captureIntervals() {
  const originalSet = window.setInterval;
  const originalClear = window.clearInterval;
  const timers = new Map<number, { callback: () => void; milliseconds: number }>();
  let id = 0;
  window.setInterval = ((callback: () => void, milliseconds: number) => {
    timers.set(++id, { callback, milliseconds });
    return id;
  }) as typeof window.setInterval;
  window.clearInterval = ((timerId: number) => {
    timers.delete(timerId);
  }) as typeof window.clearInterval;
  return {
    timers,
    restore: () => {
      window.setInterval = originalSet;
      window.clearInterval = originalClear;
    },
    tick: async (milliseconds: number) => {
      const timer = [...timers.values()].find((timer) => timer.milliseconds === milliseconds);
      assert.ok(timer, `missing ${milliseconds}ms timer`);
      await act(async () => timer.callback());
      await flush();
    },
  };
}

test("running research polls GET only, displays active elapsed, and stops on completion", async () => {
  const intervals = captureIntervals();
  const originalNow = Date.now;
  let now = originalNow();
  Date.now = () => now;
  let job = researchJob({ status: "running", stage: "retrieving", retryable: false });
  let modelCalls = 0;
  globalThis.__researchMocks.researchJobs = async () => [job];
  globalThis.__researchMocks.runResearch = async () => {
    modelCalls++;
    throw new Error("automatic model call forbidden");
  };
  try {
    await renderPlan();
    assert.match(document.body.textContent ?? "", /检索证据 · 累计执行 4 分 0 秒/);
    now += 7_000;
    await intervals.tick(1_000);
    assert.match(document.body.textContent ?? "", /4 分 7 秒/);
    job = researchJob({
      status: "completed",
      stage: "completed",
      elapsed_seconds: 249,
      retryable: false,
    });
    await intervals.tick(5_000);
    assert.match(document.body.textContent ?? "", /研究完成 · 累计执行 4 分 9 秒/);
    assert.equal(
      [...intervals.timers.values()].some(
        (timer) => timer.milliseconds === 5_000 || timer.milliseconds === 1_000,
      ),
      false,
    );
    assert.equal(modelCalls, 0);
  } finally {
    Date.now = originalNow;
    intervals.restore();
  }
});

test("hidden page pauses research timers and ignores the old poll result", async () => {
  const intervals = captureIntervals();
  const pending = deferred<unknown>();
  globalThis.__researchMocks.researchJobs = async () => [researchJob({ status: "running" })];
  try {
    await renderPlan();
    globalThis.__researchMocks.researchJobs = async () => pending.promise;
    const poll = [...intervals.timers.values()].find((timer) => timer.milliseconds === 5_000)!;
    await act(async () => poll.callback());
    Object.defineProperty(document, "visibilityState", { value: "hidden", configurable: true });
    await act(async () => document.dispatchEvent(new Event("visibilitychange")));
    assert.equal(
      [...intervals.timers.values()].some(
        (timer) => timer.milliseconds === 5_000 || timer.milliseconds === 1_000,
      ),
      false,
    );
    await act(async () => pending.resolve([researchJob({ question: "OLD HIDDEN POLL" })]));
    await flush();
    assert.doesNotMatch(document.body.textContent ?? "", /OLD HIDDEN POLL/);
  } finally {
    Reflect.deleteProperty(document, "visibilityState");
    intervals.restore();
  }
});

test("running research status checks have a finite budget and never retry inference", async () => {
  const intervals = captureIntervals();
  let reads = 0,
    inference = 0;
  globalThis.__researchMocks.researchJobs = async () => {
    reads++;
    return [researchJob({ status: "running" })];
  };
  globalThis.__researchMocks.runResearch = async () => {
    inference++;
    throw new Error("forbidden");
  };
  try {
    await renderPlan();
    for (let tick = 0; tick < 121; tick++) await intervals.tick(5_000);
    assert.equal(reads, 121); // initial read plus 120 status-only polls
    assert.match(document.body.textContent ?? "", /已暂停自动状态检查/);
    assert.equal(
      [...intervals.timers.values()].some((timer) => timer.milliseconds === 5_000),
      false,
    );
    assert.equal(inference, 0);
  } finally {
    intervals.restore();
  }
});

test("a start response for the wrong project fails closed before running the job", async () => {
  let calls = 0;
  globalThis.__researchMocks.startResearch = async () => researchJob({ project_id: "project-2" });
  globalThis.__researchMocks.runResearch = async () => {
    calls++;
    return { conversation_id: "wrong", message_id: "wrong" };
  };
  await renderPlan();
  await chooseProject("project-1");
  await act(async () => buttonNamed("生成研究任务方案").click());
  await flush();
  assert.equal(calls, 0);
  assert.match(document.body.textContent ?? "", /研究记录与当前范围不匹配/);
});

test("research execution failure reads the durable stage and never auto-retries", async () => {
  let runs = 0,
    reads = 0;
  globalThis.__researchMocks.runResearch = async () => {
    runs++;
    throw Object.assign(new Error("模型暂不可用，研究进度已保存"), {
      retryable: true,
      researchJobId: "research-job-1",
    });
  };
  globalThis.__researchMocks.researchJob = async (...args) => {
    reads++;
    assert.deepEqual(args, ["org-1", "research-job-1"]);
    return researchJob({ stage: "auditing", elapsed_seconds: 95 });
  };
  await renderPlan();
  await chooseProject("project-1");
  await act(async () => buttonNamed("生成研究任务方案").click());
  await flush();
  assert.equal(runs, 1);
  assert.equal(reads, 1);
  assert.match(document.body.textContent ?? "", /证据审计 · 累计执行 1 分 35 秒/);
  assert.equal(buttonNamed("继续研究").disabled, false);
});

test("completed research stops its timers while task planning is still pending", async () => {
  const intervals = captureIntervals();
  const planning = deferred<unknown>();
  globalThis.__researchMocks.researchJob = async () =>
    researchJob({ status: "completed", stage: "completed", retryable: false });
  globalThis.__researchMocks.plan = async () => planning.promise;
  try {
    await renderPlan();
    await chooseProject("project-1");
    await act(async () => buttonNamed("生成研究任务方案").click());
    await flush();
    assert.match(document.body.textContent ?? "", /正在规划/);
    assert.equal(
      [...intervals.timers.values()].some(
        (timer) => timer.milliseconds === 5_000 || timer.milliseconds === 1_000,
      ),
      false,
    );
    await act(async () => planning.resolve(candidateRun("done", "done")));
  } finally {
    intervals.restore();
  }
});

test("render and persisted polling never start AI inference", async () => {
  const calls = { list: 0, send: 0, plan: 0 };
  let poll: (() => void) | null = null;
  const originalSetInterval = window.setInterval;
  const originalClearInterval = window.clearInterval;
  window.setInterval = ((handler: TimerHandler, timeout?: number) => {
    assert.equal(timeout, 60_000);
    poll = handler as () => void;
    return 77;
  }) as typeof window.setInterval;
  window.clearInterval = (() => {}) as typeof window.clearInterval;
  globalThis.__researchMocks.list = async (...args) => {
    calls.list += 1;
    assert.deepEqual(args, ["org-1", "daily_secretary"]);
    return [];
  };
  globalThis.__researchMocks.send = async () => {
    calls.send += 1;
    throw new Error("unexpected research");
  };
  globalThis.__researchMocks.plan = async () => {
    calls.plan += 1;
    throw new Error("unexpected planning");
  };

  try {
    await renderPlan();
    assert.equal(calls.list, 1);
    assert.ok(poll);
    await act(async () => poll?.());
    await flush();
    assert.deepEqual(calls, { list: 2, send: 0, plan: 0 });
  } finally {
    window.setInterval = originalSetInterval;
    window.clearInterval = originalClearInterval;
  }
});

test("research failure prevents planning and shows the server error", async () => {
  let planCalls = 0;
  globalThis.__researchMocks.send = async () => {
    throw new Error("内部资料不足，无法完成研究");
  };
  globalThis.__researchMocks.plan = async () => {
    planCalls += 1;
    throw new Error("unexpected planning");
  };

  await renderPlan();
  await chooseProject("project-1");
  await act(async () => buttonNamed("生成研究任务方案").click());
  await flush();

  assert.equal(planCalls, 0);
  assert.match(document.body.textContent ?? "", /内部资料不足，无法完成研究/);
});

test("planning retry reuses the successful research message identity", async () => {
  let researchCalls = 0;
  const planCalls: unknown[][] = [];
  globalThis.__researchMocks.send = async () => {
    researchCalls += 1;
    return {
      conversation_id: "stable-conversation",
      message_id: "stable-message",
      content: "研究成功",
      model: "local-model",
      sources: [],
    };
  };
  globalThis.__researchMocks.plan = async (...args) => {
    planCalls.push(args);
    if (planCalls.length === 1) {
      throw Object.assign(new Error("研究任务规划未通过证据或约束校验"), { status: 502 });
    }
    return {
      id: "retry-run",
      organization_id: "org-1",
      project_id: "project-1",
      workflow_type: "research_to_tasks",
      status: "awaiting_confirmation",
      result_summary: "重试成功",
      task_candidates: [],
    };
  };

  await renderPlan();
  await chooseProject("project-1");
  await act(async () => buttonNamed("生成研究任务方案").click());
  await flush();
  assert.match(document.body.textContent ?? "", /研究任务规划未通过证据或约束校验/);

  await act(async () => buttonNamed("重试任务规划").click());
  await flush();

  assert.equal(researchCalls, 1);
  assert.equal(planCalls.length, 2);
  assert.deepEqual(planCalls[1], [
    "org-1",
    {
      project_id: "project-1",
      conversation_id: "stable-conversation",
      message_id: "stable-message",
      purpose: "daily_secretary",
    },
  ]);
});

test("a stale planning response requires an explicit new research run", async () => {
  let researchCalls = 0;
  let planCalls = 0;
  globalThis.__researchMocks.send = async () => {
    researchCalls += 1;
    return {
      conversation_id: `conversation-${researchCalls}`,
      message_id: `message-${researchCalls}`,
      content: "研究成功",
      model: "local-model",
      sources: [],
    };
  };
  globalThis.__researchMocks.plan = async () => {
    planCalls += 1;
    if (planCalls === 1) {
      throw Object.assign(new Error("研究来源已变化，请重新运行研究"), { status: 409 });
    }
    return {
      id: "fresh-run",
      organization_id: "org-1",
      project_id: "project-1",
      workflow_type: "research_to_tasks",
      status: "awaiting_confirmation",
      result_summary: "新研究已规划",
      task_candidates: [],
    };
  };

  await renderPlan();
  await chooseProject("project-1");
  await act(async () => buttonNamed("生成研究任务方案").click());
  await flush();
  assert.match(document.body.textContent ?? "", /研究来源已变化，请重新运行研究/);

  await act(async () => buttonNamed("重新研究").click());
  await flush();
  assert.equal(researchCalls, 2);
  assert.equal(planCalls, 2);
});

function pendingRun(status = "research_retryable") {
  return {
    ...candidateRun("pending-run", "不应展示的私有草稿摘要", "不应展示的私有草稿任务"),
    triggered_by: "user-1",
    status,
    input_payload: {
      purpose: "daily_secretary",
      conversation_id: "saved-conversation",
      message_id: "saved-message",
      project_name: "Alpha 项目",
    },
  };
}

test("persisted retryable planning resumes saved research without research or confirmation", async () => {
  let researchCalls = 0;
  const planCalls: unknown[][] = [];
  globalThis.__researchMocks.list = async () => [pendingRun()];
  globalThis.__researchMocks.send = async () => {
    researchCalls++;
    throw new Error("must not restart research");
  };
  globalThis.__researchMocks.plan = async (...args) => {
    planCalls.push(args);
    return pendingRun("research_planning");
  };
  await renderPlan();
  assert.match(document.body.textContent ?? "", /任务规划可重试/);
  assert.doesNotMatch(document.body.textContent ?? "", /不应展示的私有草稿/);
  assert.equal(document.querySelectorAll('input[type="checkbox"]').length, 0);
  await act(async () => buttonNamed("继续任务规划").click());
  await flush();
  assert.equal(researchCalls, 0);
  assert.deepEqual(planCalls, [
    [
      "org-1",
      {
        project_id: "project-1",
        conversation_id: "saved-conversation",
        message_id: "saved-message",
        purpose: "daily_secretary",
      },
    ],
  ]);
});

test("persisted in-progress planning is not marked awaiting confirmation", async () => {
  globalThis.__researchMocks.list = async () => [pendingRun("research_planning")];
  await renderPlan();
  assert.match(document.body.textContent ?? "", /任务规划中/);
  assert.doesNotMatch(document.body.textContent ?? "", /待确认|不应展示的私有草稿/);
});

test("structured busy planning conflict keeps the same-message retry instead of re-research", async () => {
  globalThis.__researchMocks.plan = async () => {
    throw Object.assign(new Error("研究任务仍在处理中，请稍后继续。"), {
      status: 409,
      code: "research_task_in_progress",
      retryable: true,
      workflowId: "run-1",
    });
  };
  await renderPlan();
  await chooseProject("project-1");
  await act(async () => buttonNamed("生成研究任务方案").click());
  await flush();
  assert.match(document.body.textContent ?? "", /研究任务仍在处理中/);
  assert.ok(buttonNamed("重试任务规划"));
  assert.doesNotMatch(document.body.textContent ?? "", /重新研究/);
});

test("capacity rejection asks for a smaller research question rather than repeating the same plan", async () => {
  globalThis.__researchMocks.plan = async () => {
    throw Object.assign(new Error("需要 7 个阶段，上限为 6，请拆分研究问题。"), {
      status: 422,
      code: "research_task_capacity_requires_split",
    });
  };
  await renderPlan();
  await chooseProject("project-1");
  await act(async () => buttonNamed("生成研究任务方案").click());
  await flush();
  assert.match(document.body.textContent ?? "", /7.*6.*拆分研究问题/);
  assert.ok(buttonNamed("生成研究任务方案"));
  assert.doesNotMatch(document.body.textContent ?? "", /重试任务规划/);
});

test("late persisted recovery cannot expose its result after changing user scope", async () => {
  const response = deferred<unknown>();
  globalThis.__researchMocks.list = async () => [pendingRun()];
  globalThis.__researchMocks.plan = async () => await response.promise;
  await renderPlan();
  await act(async () => buttonNamed("继续任务规划").click());
  globalThis.__researchMocks.list = async () => [];
  await rerenderPlan({ userId: "user-2" });
  await act(async () =>
    response.resolve(candidateRun("old-recovery", "OLD RECOVERY MUST STAY HIDDEN")),
  );
  await flush();
  assert.doesNotMatch(document.body.textContent ?? "", /OLD RECOVERY MUST STAY HIDDEN/);
});

test("a nonretryable checkpoint rejection disables recovery of that saved run", async () => {
  globalThis.__researchMocks.list = async () => [pendingRun()];
  globalThis.__researchMocks.plan = async () => {
    throw Object.assign(new Error("恢复检查点不匹配，请重新运行研究。"), {
      status: 409,
      code: "research_task_checkpoint_invalid",
      workflowId: "pending-run",
      retryable: false,
    });
  };
  await renderPlan();
  await act(async () => buttonNamed("继续任务规划").click());
  await flush();
  assert.equal(buttonNamed("继续任务规划").disabled, true);
  assert.ok(buttonNamed("重新研究"));
});

test("persisted recovery remains blocked by capability and identity scope", async () => {
  let planCalls = 0;
  globalThis.__researchMocks.list = async () => [pendingRun()];
  globalThis.__researchMocks.plan = async () => {
    planCalls++;
    return pendingRun();
  };
  await renderPlan({ capability: { ...readyCapability, executable: false, reason: "AI 已禁用" } });
  assert.equal(buttonNamed("继续任务规划").disabled, true);
  await act(async () => buttonNamed("继续任务规划").click());
  assert.equal(planCalls, 0);
  await rerenderPlan({ userId: "user-2" });
  // Even an incorrectly scoped persisted response must not become a recovery request.
  const recovery = [...document.querySelectorAll<HTMLButtonElement>("button")].find((button) =>
    button.textContent?.includes("继续任务规划"),
  );
  assert.ok(!recovery || recovery.disabled);
  assert.equal(planCalls, 0);
});

test("late research results cannot cross organization, user, or project scope", async () => {
  let resolveResearch: ((value: unknown) => void) | null = null;
  let planCalls = 0;
  globalThis.__researchMocks.send = async () =>
    await new Promise((resolve) => {
      resolveResearch = resolve;
    });
  globalThis.__researchMocks.plan = async () => {
    planCalls += 1;
    throw new Error("old scope must not plan");
  };

  await renderPlan();
  await chooseProject("project-1");
  await act(async () => buttonNamed("生成研究任务方案").click());
  await flush();

  await rerenderPlan({
    orgId: "org-2",
    userId: "user-2",
    projects: [{ ...projects[1], id: "project-3", organization_id: "org-2" }],
  });
  await act(async () => {
    resolveResearch?.({
      conversation_id: "old-conversation",
      message_id: "old-message",
      content: "旧范围研究",
      model: "local-model",
      sources: [],
    });
  });
  await flush();

  assert.equal(planCalls, 0);
  assert.doesNotMatch(document.body.textContent ?? "", /旧范围研究|old scope/);
});

test("persisted plans render constraints, dependency closure and live task truth", async () => {
  const run = {
    id: "run-visible",
    organization_id: "org-1",
    project_id: "project-1",
    workflow_type: "research_to_tasks",
    status: "awaiting_confirmation",
    result_summary: "优先协调后再发布",
    input_payload: {
      purpose: "daily_secretary",
      project_name: "Alpha 项目",
      report: {
        conclusion: "发布存在时间冲突",
        conclusion_citation_ids: ["S1"],
        findings: [{ statement: "发布清单已建立", citation_ids: ["S1"] }],
        conflicts: [],
        inferences: [],
        missing_information: [],
        recommended_actions: [],
      },
      research_constraints: [
        {
          id: "C1",
          kind: "conflict",
          text: "两个会议时间重叠",
          uncertainty: null,
          allowed_citation_ids: ["S1", "S2"],
        },
        {
          id: "C2",
          kind: "missing_information",
          text: "尚未确认审批人",
          uncertainty: null,
          allowed_citation_ids: [],
        },
      ],
      unresolved_constraint_ids: ["C2"],
    },
    task_candidates: [
      {
        id: "dependency",
        status: "candidate",
        title: "协调会议",
        description: "先确定不冲突时段",
        priority: "P0",
        tags: ["协调"],
        objective: "解除会议冲突",
        next_step: "联系两位参会人",
        suggested_owner: "项目经理",
        due_date: "2026-09-08",
        estimated_minutes: 30,
        dependency_candidate_ids: [],
        acceptance_criteria: ["新时段已确认"],
        addresses_constraint_ids: ["C1"],
        blocked_by_constraint_ids: [],
        evidence: {
          source_quote: "周一下午三点召开评审会",
          sources: [{ citation_id: "S1", document_id: "doc-1", document_title: "会议安排" }],
        },
      },
      {
        id: "dependent",
        status: "candidate",
        title: "发布清单",
        priority: "P1",
        tags: [],
        objective: "准备发布",
        next_step: "核对清单",
        suggested_owner: null,
        due_date: null,
        estimated_minutes: null,
        dependency_candidate_ids: ["dependency"],
        acceptance_criteria: ["清单已复核"],
        addresses_constraint_ids: [],
        blocked_by_constraint_ids: [],
        evidence: { source_quote: "发布前核对清单" },
      },
      {
        id: "blocked",
        status: "candidate",
        title: "等待审批后发布",
        priority: "P1",
        tags: [],
        blocked_by_constraint_ids: ["C2"],
      },
      {
        id: "done",
        status: "confirmed",
        title: "已完成任务",
        priority: "P1",
        tags: [],
        task_id: "historical-done",
        project_task_id: "task-done",
        task_status: "done",
      },
      {
        id: "unavailable",
        status: "confirmed",
        title: "已删除任务",
        priority: "P2",
        tags: [],
        task_id: "historical-missing",
        project_task_id: null,
        task_status: null,
      },
    ],
  };
  const confirmCalls: unknown[][] = [];
  globalThis.__researchMocks.list = async () => [run];
  globalThis.__researchMocks.confirm = async (...args) => {
    confirmCalls.push(args);
    return { ...run, status: "completed", task_candidates: [] };
  };

  await renderPlan();
  const text = document.body.textContent ?? "";
  assert.match(text, /发布存在时间冲突/);
  assert.match(text, /两个会议时间重叠/);
  assert.match(text, /尚未确认审批人/);
  assert.match(text, /联系两位参会人/);
  assert.match(text, /AI 建议截止：2026-09-08/);
  assert.match(text, /AI 建议工时：30 分钟/);
  assert.match(text, /建议负责人（未分配）：项目经理/);
  assert.match(text, /周一下午三点召开评审会/);
  assert.match(text, /前置任务：协调会议/);
  assert.match(text, /任务状态：已完成/);
  assert.match(text, /关联任务不可用/);
  assert.equal(document.querySelector('a[href="/projects"]')?.textContent?.trim(), "查看项目任务");
  assert.equal(
    document.querySelector('a[href="/knowledge?document=doc-1"]')?.textContent,
    "会议安排",
  );

  const blocked = document.querySelector<HTMLInputElement>(
    'input[aria-label="选择候选任务 等待审批后发布"]',
  )!;
  assert.equal(blocked.disabled, true);
  const dependent = document.querySelector<HTMLInputElement>(
    'input[aria-label="选择候选任务 发布清单"]',
  )!;
  await act(async () => dependent.click());
  const dependency = document.querySelector<HTMLInputElement>(
    'input[aria-label="选择候选任务 协调会议"]',
  )!;
  assert.equal(dependency.checked, true);
  assert.equal(dependent.checked, true);

  await act(async () => buttonNamed("确认所选任务").click());
  await flush();
  assert.deepEqual(confirmCalls, [["org-1", "run-visible", ["dependency", "dependent"]]]);
});

test("private publication and stale persisted plans expose blockers without confirmation", async () => {
  globalThis.__researchMocks.list = async () => [
    {
      id: "private-run",
      organization_id: "org-1",
      project_id: "project-1",
      workflow_type: "research_to_tasks",
      status: "awaiting_confirmation",
      publication_blocker: "私有证据不能发布为组织任务",
      task_candidates: [
        { id: "private-task", status: "candidate", title: "私有任务", priority: "P1", tags: [] },
      ],
    },
    {
      id: "stale-run",
      organization_id: "org-1",
      project_id: "project-1",
      workflow_type: "research_to_tasks",
      status: "stale",
      stale_message: "来源已变化，请重新运行研究",
      input_payload: { purpose: "daily_secretary", server_day: "2026-09-06" },
      task_candidates: [],
    },
  ];

  await renderPlan();
  assert.match(document.body.textContent ?? "", /私有证据不能发布为组织任务/);
  assert.match(document.body.textContent ?? "", /来源已变化，请重新运行研究/);
  assert.equal(
    document.querySelector<HTMLInputElement>('input[aria-label="选择候选任务 私有任务"]')?.disabled,
    true,
  );
  assert.equal(
    [...document.querySelectorAll("button")].some((button) =>
      button.textContent?.includes("确认所选任务"),
    ),
    false,
  );
});

test("scope switch and a forbidden reload hide the previous user's persisted research", async () => {
  const privateText = "只属于 org-1/user-1 的敏感研究";
  globalThis.__researchMocks.list = async (orgId) => {
    if (orgId === "org-1") return [candidateRun("old-scope", privateText)];
    throw Object.assign(new Error("当前用户无权读取研究方案"), { status: 403 });
  };

  await renderPlan();
  assert.match(document.body.textContent ?? "", new RegExp(privateText));

  await rerenderPlan({ orgId: "org-2", userId: "user-2", projects: [] });
  const text = document.body.textContent ?? "";
  assert.doesNotMatch(text, new RegExp(privateText));
  assert.match(text, /当前用户无权读取研究方案/);
});

test("a forbidden poll clears already rendered research in the same scope", async () => {
  const privateText = "权限撤销前可见的研究";
  let listCalls = 0;
  let poll: (() => void) | null = null;
  const originalSetInterval = window.setInterval;
  const originalClearInterval = window.clearInterval;
  window.setInterval = ((handler: TimerHandler) => {
    poll = handler as () => void;
    return 79;
  }) as typeof window.setInterval;
  window.clearInterval = (() => {}) as typeof window.clearInterval;
  globalThis.__researchMocks.list = async () => {
    listCalls += 1;
    if (listCalls === 1) return [candidateRun("revoked", privateText)];
    throw Object.assign(new Error("研究方案访问权限已撤销"), { status: 403 });
  };

  try {
    await renderPlan();
    assert.match(document.body.textContent ?? "", new RegExp(privateText));
    await act(async () => poll?.());
    await flush();
    assert.doesNotMatch(document.body.textContent ?? "", new RegExp(privateText));
    assert.match(document.body.textContent ?? "", /研究方案访问权限已撤销/);
  } finally {
    window.setInterval = originalSetInterval;
    window.clearInterval = originalClearInterval;
  }
});

test("late confirmation success and failure cannot enter a new identity scope", async () => {
  const run = candidateRun("confirm-scope", "原作用域方案");
  const firstConfirm = deferred<unknown>();
  const secondConfirm = deferred<unknown>();
  let confirmAttempt = 0;
  globalThis.__researchMocks.list = async (orgId) => (orgId === "org-1" ? [run] : []);
  globalThis.__researchMocks.confirm = async () => {
    confirmAttempt += 1;
    if (confirmAttempt === 1) return await firstConfirm.promise;
    return await secondConfirm.promise;
  };

  await renderPlan();
  await act(async () =>
    document
      .querySelector<HTMLInputElement>('input[aria-label="选择候选任务 待确认任务"]')!
      .click(),
  );
  await act(async () => buttonNamed("确认所选任务").click());
  await flush();
  await rerenderPlan({ orgId: "org-2", userId: "user-2", projects: [] });
  firstConfirm.resolve({ ...run, result_summary: "旧确认结果不应出现", status: "completed" });
  await flush();
  assert.doesNotMatch(document.body.textContent ?? "", /旧确认结果不应出现/);

  await rerenderPlan({ orgId: "org-1", userId: "user-1", projects });
  await act(async () =>
    document
      .querySelector<HTMLInputElement>('input[aria-label="选择候选任务 待确认任务"]')!
      .click(),
  );
  await act(async () => buttonNamed("确认所选任务").click());
  await rerenderPlan({ orgId: "org-2", userId: "user-2", projects: [] });
  secondConfirm.reject(new Error("旧作用域确认错误"));
  await flush();
  assert.doesNotMatch(document.body.textContent ?? "", /旧作用域确认错误/);
});

test("disabled AI and dashboard busy state block stale re-research in UI and handler", async () => {
  let researchCalls = 0;
  globalThis.__researchMocks.list = async () => [
    {
      id: "stale-rerun",
      organization_id: "org-1",
      project_id: "project-1",
      workflow_type: "research_to_tasks",
      status: "stale",
      stale_message: "来源变化",
      task_candidates: [],
    },
  ];
  globalThis.__researchMocks.send = async () => {
    researchCalls += 1;
    throw new Error("must not call research");
  };

  await renderPlan({
    capability: { ...readyCapability, executable: false, reason: "ai_disabled" },
  });
  const unavailableButton = buttonNamed("重新研究");
  assert.equal(unavailableButton.disabled, true);
  await act(async () => unavailableButton.click());
  assert.equal(researchCalls, 0);
  assert.match(document.body.textContent ?? "", /ai_disabled/);

  await rerenderPlan({ busy: true });
  const busyButton = buttonNamed("重新研究");
  assert.equal(busyButton.disabled, true);
  await act(async () => busyButton.click());
  assert.equal(researchCalls, 0);
  assert.match(document.body.textContent ?? "", /其他每日操作正在进行/);
});

test("a current unavailable or busy state stops planning after long research completes", async () => {
  const researchResults = [deferred<unknown>(), deferred<unknown>()];
  let researchCalls = 0;
  let planCalls = 0;
  globalThis.__researchMocks.send = async () => {
    const result = researchResults[researchCalls];
    researchCalls += 1;
    return await result.promise;
  };
  globalThis.__researchMocks.plan = async () => {
    planCalls += 1;
    throw new Error("planning must not start after eligibility changes");
  };

  await renderPlan();
  await chooseProject("project-1");
  await act(async () => buttonNamed("生成研究任务方案").click());
  await rerenderPlan({
    capability: { ...readyCapability, executable: false, reason: "ai_became_unavailable" },
  });
  researchResults[0].resolve({
    conversation_id: "unavailable-conversation",
    message_id: "unavailable-message",
    content: "研究完成但能力已不可用",
    model: "local-model",
    sources: [],
  });
  await flush();
  assert.equal(planCalls, 0);
  assert.match(document.body.textContent ?? "", /ai_became_unavailable/);

  await rerenderPlan({});
  await chooseProject("project-2");
  await act(async () => buttonNamed("生成研究任务方案").click());
  await rerenderPlan({ busy: true });
  researchResults[1].resolve({
    conversation_id: "busy-conversation",
    message_id: "busy-message",
    content: "研究完成但每日面板已忙碌",
    model: "local-model",
    sources: [],
  });
  await flush();
  assert.equal(planCalls, 0);
  assert.match(document.body.textContent ?? "", /其他每日操作正在进行/);
});

test("project ABA rejects old research and planning continuations", async () => {
  const oldResearch = deferred<unknown>();
  const oldPlan = deferred<unknown>();
  const stalePlan = candidateRun("aba-plan", "ABA 前启动的规划不应注入");
  let researchCalls = 0;
  let planCalls = 0;
  let listCalls = 0;
  globalThis.__researchMocks.list = async () => {
    listCalls += 1;
    return listCalls === 1 ? [] : [stalePlan];
  };
  globalThis.__researchMocks.send = async () => {
    researchCalls += 1;
    if (researchCalls === 1) return await oldResearch.promise;
    return {
      conversation_id: "aba-plan-conversation",
      message_id: "aba-plan-message",
      content: "第二次研究完成",
      model: "local-model",
      sources: [],
    };
  };
  globalThis.__researchMocks.plan = async () => {
    planCalls += 1;
    return await oldPlan.promise;
  };

  await renderPlan();
  await chooseProject("project-1");
  await act(async () => buttonNamed("生成研究任务方案").click());
  await chooseProject("project-2");
  await chooseProject("project-1");
  oldResearch.resolve({
    conversation_id: "aba-research-conversation",
    message_id: "aba-research-message",
    content: "ABA 前启动的研究",
    model: "local-model",
    sources: [],
  });
  await flush();
  assert.equal(planCalls, 0);

  await act(async () => buttonNamed("生成研究任务方案").click());
  await flush();
  assert.equal(planCalls, 1);
  await chooseProject("project-2");
  await chooseProject("project-1");
  oldPlan.resolve(stalePlan);
  await flush();

  assert.equal(listCalls, 1, "an old planning continuation must not refresh persisted runs");
  assert.doesNotMatch(document.body.textContent ?? "", /ABA 前启动的规划不应注入/);
});

test("a list started before planning cannot overwrite the new server plan", async () => {
  const oldList = deferred<unknown>();
  const oldRun = candidateRun("old-plan", "旧列表方案");
  const newRun = candidateRun("new-plan", "新规划方案");
  let listCalls = 0;
  globalThis.__researchMocks.list = async () => {
    listCalls += 1;
    if (listCalls === 1) return await oldList.promise;
    return [newRun];
  };
  globalThis.__researchMocks.plan = async () => newRun;

  await renderPlan();
  await chooseProject("project-1");
  await act(async () => buttonNamed("生成研究任务方案").click());
  await flush();
  oldList.resolve([oldRun]);
  await flush();

  assert.ok(listCalls >= 2, "planning completion must reload server truth");
  assert.match(document.body.textContent ?? "", /新规划方案/);
  assert.doesNotMatch(document.body.textContent ?? "", /旧列表方案/);
});

test("a list started before confirmation cannot roll back confirmed task truth", async () => {
  const oldList = deferred<unknown>();
  const run = candidateRun("confirm-order", "待确认方案");
  const confirmed = {
    ...run,
    status: "completed",
    result_summary: "确认后的服务器方案",
    task_candidates: [
      {
        ...run.task_candidates[0],
        status: "confirmed" as const,
        project_task_id: "task-live",
        task_status: "done" as const,
      },
    ],
  };
  let listCalls = 0;
  let poll: (() => void) | null = null;
  const originalSetInterval = window.setInterval;
  const originalClearInterval = window.clearInterval;
  window.setInterval = ((handler: TimerHandler) => {
    poll = handler as () => void;
    return 88;
  }) as typeof window.setInterval;
  window.clearInterval = (() => {}) as typeof window.clearInterval;
  globalThis.__researchMocks.list = async () => {
    listCalls += 1;
    if (listCalls === 1) return [run];
    if (listCalls === 2) return await oldList.promise;
    return [confirmed];
  };
  globalThis.__researchMocks.confirm = async () => confirmed;

  try {
    await renderPlan();
    await act(async () => poll?.());
    await act(async () =>
      document
        .querySelector<HTMLInputElement>('input[aria-label="选择候选任务 待确认任务"]')!
        .click(),
    );
    await act(async () => buttonNamed("确认所选任务").click());
    await flush();
    oldList.resolve([run]);
    await flush();

    assert.ok(listCalls >= 3, "confirmation completion must reload server truth");
    assert.match(document.body.textContent ?? "", /确认后的服务器方案/);
    assert.match(document.body.textContent ?? "", /任务状态：已完成/);
    assert.doesNotMatch(document.body.textContent ?? "", /待确认方案/);
  } finally {
    window.setInterval = originalSetInterval;
    window.clearInterval = originalClearInterval;
  }
});
