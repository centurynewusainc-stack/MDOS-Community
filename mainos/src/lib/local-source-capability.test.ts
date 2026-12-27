/// <reference types="node" />

import assert from "node:assert/strict";
import test from "node:test";

import {
  AI_EXECUTION_MODES,
  aiExecutionFormReducer,
  beginOrRecoverSourceSync,
  contentPolicyBadge,
  createIngestionPollingRegistry,
  createLocalSourceRefreshCoordinator,
  createLocalSourceRefreshHandler,
  confirmedAIExecutionMode,
  currentSourceFailureCount,
  ingestionJobPresentation,
  localSourceControls,
  localSourcePresentation,
  localSourceTrace,
  pollIngestionJob,
  pollIngestionJobAndRefresh,
  type AIExecutionFormState,
  type LocalSourceCapability,
} from "./local-source-capability.ts";

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((next) => {
    resolve = next;
  });
  return { promise, resolve };
}

test("SaaS presentation promotes the local download without enabling a browser path control", () => {
  const capability: LocalSourceCapability = {
    available: false,
    reason: "saas_forbidden",
    status: "unavailable_in_saas",
    agentOnline: false,
  };

  assert.deepEqual(localSourcePresentation(capability), {
    title: "本地下载版支持电脑文档索引",
    actionEnabled: false,
    detail: "当前 SaaS 不读取电脑路径；请在本地下载版通过 Agent 或 CLI 配置授权目录。",
  });
});

test("local presentation distinguishes an offline Agent from an online Agent", () => {
  assert.equal(
    localSourcePresentation({
      available: true,
      reason: "development_profile",
      status: "available",
      agentOnline: false,
    }).title,
    "本地 Agent 离线",
  );
  assert.deepEqual(
    localSourcePresentation({
      available: true,
      reason: "development_profile",
      status: "available",
      agentOnline: true,
    }),
    {
      title: "电脑文档索引可用",
      actionEnabled: true,
      detail: "授权目录由本地 Agent 或 CLI 配置；网页只显示状态并触发同步。",
    },
  );
});

test("unavailable capability statuses explain the actual operator action", () => {
  assert.deepEqual(
    [
      ["disabled", "电脑文档索引已关闭"],
      ["safe_traversal_unavailable", "当前系统不支持安全目录扫描"],
      ["needs_authorized_root", "尚未授权电脑目录"],
      ["unknown_deployment_profile", "无法确认电脑文档索引能力"],
    ].map(([status, expectedTitle]) => [
      status,
      localSourcePresentation({
        available: false,
        reason: status === "unknown_deployment_profile" ? "saas_forbidden" : "private_profile",
        status,
        agentOnline: false,
      } as LocalSourceCapability).title,
      expectedTitle,
    ]),
    [
      ["disabled", "电脑文档索引已关闭", "电脑文档索引已关闭"],
      ["safe_traversal_unavailable", "当前系统不支持安全目录扫描", "当前系统不支持安全目录扫描"],
      ["needs_authorized_root", "尚未授权电脑目录", "尚未授权电脑目录"],
      ["unknown_deployment_profile", "无法确认电脑文档索引能力", "无法确认电脑文档索引能力"],
    ],
  );
});

test("capability trace does not call disabled or unsupported connectors offline Agents", () => {
  const values = (
    [
      ["disabled", "已关闭"],
      ["safe_traversal_unavailable", "不支持"],
      ["needs_authorized_root", "待授权"],
      ["unknown_deployment_profile", "不可用"],
    ] as const
  ).map(([status, expected]) => [
    status,
    localSourceTrace({
      capability: {
        available: false,
        reason: status === "unknown_deployment_profile" ? "saas_forbidden" : "private_profile",
        status,
        agentOnline: false,
      } as LocalSourceCapability,
      fileCount: 0,
      failedCount: 0,
    })[1].value,
    expected,
  ]);
  assert.deepEqual(values, [
    ["disabled", "已关闭", "已关闭"],
    ["safe_traversal_unavailable", "不支持", "不支持"],
    ["needs_authorized_root", "待授权", "待授权"],
    ["unknown_deployment_profile", "不可用", "不可用"],
  ]);
  assert.equal(
    localSourceTrace({
      capability: {
        available: false,
        reason: "saas_forbidden",
        status: "unknown_deployment_profile",
        agentOnline: false,
      },
      fileCount: 0,
      failedCount: 0,
    })[0].value,
    "未知部署",
  );
});

test("capability trace reports environment, heartbeat, scan, and real file failures", () => {
  assert.deepEqual(
    localSourceTrace({
      capability: {
        available: true,
        reason: "private_profile",
        status: "available",
        agentOnline: true,
      },
      lastHeartbeatAt: "2026-08-15T08:00:00.000Z",
      lastScanAt: "2026-08-15T07:55:00.000Z",
      fileCount: 12,
      failedCount: 2,
      locale: "zh-CN",
      timeZone: "Asia/Shanghai",
    }).map(({ label, value, tone }) => ({ label, value, tone })),
    [
      { label: "运行环境", value: "私有部署", tone: "neutral" },
      { label: "本地 Agent", value: "在线", tone: "success" },
      { label: "最近扫描", value: "2026/8/15 15:55", tone: "neutral" },
      { label: "文件 / 失败", value: "12 / 2", tone: "warning" },
    ],
  );
});

test("explicit and inherited local_only policies have distinct truthful badges", () => {
  assert.equal(contentPolicyBadge("local_only", "local_only"), "永不外发");
  assert.equal(contentPolicyBadge("inherit", "local_only"), "继承：永不外发");
  assert.equal(contentPolicyBadge("allow_cloud", "local_only"), "继承：永不外发");
  assert.equal(contentPolicyBadge("inherit", "inherit"), null);
});

test("a recovered source file does not stay in the current failure trace", () => {
  assert.equal(
    currentSourceFailureCount([
      { status: "error", last_error: { message: "failed" }, failure_count: 1 },
      { status: "active", last_error: null, failure_count: 4 },
    ]),
    1,
  );
  assert.equal(
    currentSourceFailureCount([{ status: "active", last_error: null, failure_count: 4 }]),
    0,
  );
});

test("job presentation never turns queued, running, completed, or failed into the same state", () => {
  assert.deepEqual(
    ["queued", "running", "completed", "failed"].map((status) => ingestionJobPresentation(status)),
    [
      { label: "等待同步", tone: "neutral", active: true },
      { label: "正在同步", tone: "neutral", active: true },
      { label: "同步完成", tone: "success", active: false },
      { label: "同步失败", tone: "danger", active: false },
    ],
  );
});

test("settings exposes exactly the three server-supported AI execution modes", () => {
  assert.deepEqual(
    AI_EXECUTION_MODES.map(({ value }) => value),
    ["mdos_cloud", "local", "disabled"],
  );
});

test("AI mode stays unchanged until the user confirms the switch", () => {
  assert.equal(confirmedAIExecutionMode("disabled", "mdos_cloud", false), "disabled");
  assert.equal(confirmedAIExecutionMode("disabled", "mdos_cloud", true), "mdos_cloud");
});

test("the Settings form reducer covers confirm accept, cancel, and save rejection", () => {
  const saved: AIExecutionFormState = {
    saved: {
      mode: "disabled",
      localBaseUrl: "http://127.0.0.1:11434/v1",
      localModel: "saved-model",
      localKey: "saved-key",
      localKeyConfigured: true,
    },
    draft: {
      mode: "disabled",
      localBaseUrl: "http://127.0.0.1:11434/v1",
      localModel: "saved-model",
      localKey: "saved-key",
      localKeyConfigured: true,
    },
  };
  const cancelled = aiExecutionFormReducer(saved, {
    type: "confirm_mode",
    nextMode: "local",
    confirmed: false,
  });
  assert.equal(cancelled.draft.mode, "disabled");
  const accepted = aiExecutionFormReducer(saved, {
    type: "confirm_mode",
    nextMode: "local",
    confirmed: true,
  });
  assert.equal(accepted.draft.mode, "local");
  const edited = {
    ...accepted,
    draft: {
      ...accepted.draft,
      localBaseUrl: "http://127.0.0.1:9999/v1",
      localModel: "unsaved-model",
      localKey: "unsaved-key",
    },
  };
  assert.deepEqual(aiExecutionFormReducer(edited, { type: "save_rejected" }).draft, saved.saved);
});

test("409 sync recovery fetches the persisted current job", async () => {
  const requests: string[] = [];
  const job = await beginOrRecoverSourceSync({
    start: async () => {
      requests.push("start");
      throw Object.assign(new Error("conflict"), { status: 409 });
    },
    latest: async () => {
      requests.push("latest");
      return { id: "running-job", status: "running" };
    },
  });
  assert.deepEqual(requests, ["start", "latest"]);
  assert.deepEqual(job, { id: "running-job", status: "running" });
});

test("non-active historical jobs never replace a current 409 rejection", async () => {
  for (const status of ["completed", "completed_with_errors", "failed"]) {
    const conflict = Object.assign(new Error(`sync rejected: ${status}`), { status: 409 });
    await assert.rejects(
      beginOrRecoverSourceSync({
        start: async () => {
          throw conflict;
        },
        latest: async () => ({ id: `historical-${status}`, status }),
      }),
      conflict,
    );
  }
});

test("an already-aborted poll emits no update and performs no request", async () => {
  const controller = new AbortController();
  controller.abort();
  let updates = 0;
  let requests = 0;

  await assert.rejects(
    pollIngestionJob(
      { id: "cancelled-job", status: "queued" },
      async () => {
        requests += 1;
        return { id: "cancelled-job", status: "running" };
      },
      {
        signal: controller.signal,
        wait: async () => undefined,
        onUpdate: () => {
          updates += 1;
        },
      },
    ),
    (error: unknown) => error instanceof DOMException && error.name === "AbortError",
  );
  assert.equal(updates, 0);
  assert.equal(requests, 0);
});

test("reopening restores and polls queued/running jobs with injected fake timers", async () => {
  const requests: string[] = [];
  const statuses = ["running", "completed"];
  const updates: string[] = [];
  const result = await pollIngestionJob(
    { id: "persisted-job", status: "queued" },
    async (jobId) => {
      requests.push(jobId);
      return { id: jobId, status: statuses.shift() ?? "completed" };
    },
    {
      wait: async () => undefined,
      onUpdate: (job) => updates.push(job.status),
    },
  );
  assert.equal(result.status, "completed");
  assert.deepEqual(requests, ["persisted-job", "persisted-job"]);
  assert.deepEqual(updates, ["queued", "running", "completed"]);
});

test("a restored job refreshes source files, source rows, and documents only at terminal state", async () => {
  const events: string[] = [];
  const result = await pollIngestionJobAndRefresh(
    { id: "restored-job", status: "running" },
    async () => ({ id: "restored-job", status: "completed" }),
    async (job) => {
      events.push(`refresh:${job.status}:files,sources,documents`);
    },
    {
      wait: async () => undefined,
      onUpdate: (job) => events.push(`job:${job.status}`),
    },
  );

  assert.equal(result.status, "completed");
  assert.deepEqual(events, [
    "job:running",
    "job:completed",
    "refresh:completed:files,sources,documents",
  ]);
});

test("an active polling timeout never refreshes stale source state", async () => {
  let refreshes = 0;
  const result = await pollIngestionJobAndRefresh(
    { id: "slow-job", status: "running" },
    async () => ({ id: "slow-job", status: "running" }),
    async () => {
      refreshes += 1;
    },
    { maxPolls: 0 },
  );

  assert.equal(result.status, "running");
  assert.equal(refreshes, 0);
});

test("cancelling on the terminal update prevents terminal refresh requests", async () => {
  const controller = new AbortController();
  let refreshes = 0;

  await assert.rejects(
    pollIngestionJobAndRefresh(
      { id: "closing-job", status: "running" },
      async () => ({ id: "closing-job", status: "completed" }),
      async () => {
        refreshes += 1;
      },
      {
        signal: controller.signal,
        wait: async () => undefined,
        onUpdate: (job) => {
          if (job.status === "completed") controller.abort();
        },
      },
    ),
    (error: unknown) => error instanceof DOMException && error.name === "AbortError",
  );
  assert.equal(refreshes, 0);
});

test("poll registry aborts replaced and closed dialog jobs without leftover timers", async () => {
  const registry = createIngestionPollingRegistry();
  const aborted: string[] = [];
  const pending = (label: string) => (signal: AbortSignal) =>
    new Promise<void>((resolve) => {
      signal.addEventListener(
        "abort",
        () => {
          aborted.push(label);
          resolve();
        },
        { once: true },
      );
    });
  const first = registry.run("source-a", pending("first"));
  const replacement = registry.run("source-a", pending("replacement"));
  await first;
  assert.deepEqual(aborted, ["first"]);
  assert.equal(registry.activeCount(), 1);
  registry.cancelAll();
  await replacement;
  assert.deepEqual(aborted, ["first", "replacement"]);
  assert.equal(registry.activeCount(), 0);
});

test("the component refresh handler commits only the newest full snapshot while preserving per-source files", async () => {
  type SourceRow = { id: string; status: "ready" };
  type DocumentRow = { id: string; source_id: string };
  type FileRow = { id: string; source_id: string; status: "active" };
  type Snapshot = { sources: SourceRow[]; documents: DocumentRow[] };

  const snapshots = {
    "source-a": deferred<Snapshot>(),
    "source-b": deferred<Snapshot>(),
  };
  const fileCommits: Array<[string, FileRow[]]> = [];
  const snapshotCommits: Snapshot[] = [];
  const dialogGeneration = 7;
  const coordinator = createLocalSourceRefreshCoordinator();
  const refresh = createLocalSourceRefreshHandler({
    coordinator,
    currentDialogGeneration: () => dialogGeneration,
    loadFiles: async (sourceId: "source-a" | "source-b") => [
      { id: `file-${sourceId}`, source_id: sourceId, status: "active" as const },
    ],
    loadSnapshot: (sourceId: "source-a" | "source-b") => snapshots[sourceId].promise,
    commitFiles: (sourceId, files) => fileCommits.push([sourceId, files]),
    commitSnapshot: (snapshot) => snapshotCommits.push(snapshot),
  });

  const refreshA = refresh("source-a", dialogGeneration, new AbortController().signal);
  const refreshB = refresh("source-b", dialogGeneration, new AbortController().signal);
  const snapshotB: Snapshot = {
    sources: [{ id: "source-b", status: "ready" }],
    documents: [{ id: "document-b", source_id: "source-b" }],
  };
  snapshots["source-b"].resolve(snapshotB);
  await refreshB;
  snapshots["source-a"].resolve({
    sources: [{ id: "source-a", status: "ready" }],
    documents: [{ id: "document-a", source_id: "source-a" }],
  });
  await refreshA;

  assert.deepEqual(fileCommits.map(([sourceId]) => sourceId).sort(), ["source-a", "source-b"]);
  assert.deepEqual(snapshotCommits, [snapshotB]);
});

test("the component refresh handler commits nothing after dialog close and abort", async () => {
  const files = deferred<Array<{ id: string }>>();
  const snapshot = deferred<{ sources: Array<{ id: string }>; documents: Array<{ id: string }> }>();
  const commits: string[] = [];
  let dialogGeneration = 3;
  const controller = new AbortController();
  const coordinator = createLocalSourceRefreshCoordinator();
  const refresh = createLocalSourceRefreshHandler({
    coordinator,
    currentDialogGeneration: () => dialogGeneration,
    loadFiles: async () => files.promise,
    loadSnapshot: async () => snapshot.promise,
    commitFiles: () => commits.push("files"),
    commitSnapshot: () => commits.push("snapshot"),
  });

  const pending = refresh("source-a", dialogGeneration, controller.signal);
  dialogGeneration += 1;
  coordinator.invalidate();
  controller.abort();
  files.resolve([{ id: "file-a" }]);
  snapshot.resolve({ sources: [{ id: "source-a" }], documents: [{ id: "document-a" }] });

  await assert.rejects(
    pending,
    (error: unknown) => error instanceof DOMException && error.name === "AbortError",
  );
  assert.deepEqual(commits, []);
});

test("local source controls expose only the native picker in the desktop profile", () => {
  assert.deepEqual(
    localSourceControls({
      available: false,
      reason: "saas_forbidden",
      status: "unavailable_in_saas",
      agentOnline: false,
    }),
    { showPathInput: false, showNativeFolderPicker: false, showManualSync: false },
  );
  assert.deepEqual(
    localSourceControls({
      available: true,
      reason: "desktop_profile",
      status: "available",
      agentOnline: true,
    }),
    { showPathInput: false, showNativeFolderPicker: true, showManualSync: true },
  );
  assert.deepEqual(
    localSourceControls({
      available: false,
      reason: "desktop_profile",
      status: "needs_authorized_root",
      agentOnline: false,
    }),
    { showPathInput: false, showNativeFolderPicker: true, showManualSync: true },
  );
});
