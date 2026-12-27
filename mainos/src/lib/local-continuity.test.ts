/// <reference types="node" />

import assert from "node:assert/strict";
import test from "node:test";

import {
  LOCAL_MAC_SOURCES,
  buildLocalScopeUpdate,
  localInitialSyncSince,
  resolveLocalInitialSyncSince,
  localPersistedRangeState,
  mergeLocalSyncJobs,
  localJobForSource,
  localJobAggregateForSource,
  localPollRetryDelay,
  replaceLocalTriggerBatch,
  localSourceFlow,
  localSourceJobSummary,
  reminderMayCompleteInternalAction,
  shouldShowLocalMacSources,
} from "./local-continuity.ts";

test("persisted 30, 365 and non-preset boundaries hydrate truthfully without changing timestamps", () => {
  const now = new Date("2026-08-29T12:00:00.000Z");
  assert.deepEqual(localPersistedRangeState("2026-07-30T12:00:00.000Z", now), {
    choice: "30",
    customDate: "",
  });
  assert.deepEqual(localPersistedRangeState("2025-08-29T12:00:00.000Z", now), {
    choice: "365",
    customDate: "",
  });
  assert.deepEqual(localPersistedRangeState("2026-06-17T03:24:55.123Z", now), {
    choice: "custom",
    customDate: "2026-06-17",
  });
  assert.equal(
    resolveLocalInitialSyncSince({
      persisted: "2026-06-17T03:24:55.123Z",
      dirty: false,
      choice: "custom",
      customDate: "2026-06-17",
      now,
    }),
    "2026-06-17T03:24:55.123Z",
  );
});

test("local sync jobs merge by id and retain concurrent source jobs", () => {
  const mail = { id: "mail-1", source_kind: "email", status: "running" } as const;
  const calendar = { id: "calendar-1", source_kind: "calendar", status: "queued" } as const;
  const nextMail = { ...mail, status: "succeeded" as const };
  const merged = mergeLocalSyncJobs([mail, calendar], [nextMail]);
  assert.deepEqual(merged, [nextMail, calendar]);
  assert.equal(localJobForSource(merged, "apple_mail")?.id, "mail-1");
  assert.equal(localJobForSource(merged, "macos_calendar")?.id, "calendar-1");
  assert.equal(localJobForSource(merged, "macos_reminder"), undefined);
  const sequential = mergeLocalSyncJobs(merged, [
    { id: "mail-2", source_kind: "email", status: "queued" },
    { id: "reminder-1", source_kind: "reminder", status: "running" },
  ]);
  assert.equal(localJobForSource(sequential, "apple_mail")?.id, "mail-2");
  assert.equal(localJobForSource(sequential, "macos_calendar")?.id, "calendar-1");
  assert.equal(localJobForSource(sequential, "macos_reminder")?.id, "reminder-1");
  const hydrated = mergeLocalSyncJobs(sequential, [{ id: "mail-2", status: "running" }]);
  assert.equal(localJobForSource(hydrated, "apple_mail")?.source_kind, "email");
  const duplicateIncoming = mergeLocalSyncJobs(
    [{ id: "duplicate", source_kind: "email", status: "queued" }],
    [
      { id: "duplicate", status: "running" },
      { id: "duplicate", status: "failed", failed_count: 2 },
    ],
  );
  assert.equal(duplicateIncoming.length, 1);
  assert.deepEqual(duplicateIncoming[0], {
    id: "duplicate",
    source_kind: "email",
    status: "failed",
    failed_count: 2,
  });
});

test("same-channel jobs aggregate deterministically without hiding active or failed siblings", () => {
  const jobs = [
    {
      id: "mail-ok",
      source_kind: "email",
      status: "succeeded",
      failed_count: 0,
      completed_at: "2026-08-29T09:00:00Z",
    },
    {
      id: "mail-live",
      source_kind: "email",
      status: "running",
      failed_count: 1,
      started_at: "2026-08-29T10:00:00Z",
    },
    {
      id: "mail-failed",
      source_kind: "email",
      status: "failed",
      failed_count: 2,
      completed_at: "2026-08-29T10:30:00Z",
    },
  ] as const;
  const aggregate = localJobAggregateForSource([...jobs], "apple_mail");
  assert.equal(aggregate?.status, "failed");
  assert.equal(aggregate?.failedCount, 3);
  assert.deepEqual(aggregate?.jobIds, ["mail-ok", "mail-live", "mail-failed"]);
  assert.equal(aggregate?.hasActive, true);
  assert.equal(aggregate?.startedAt, "2026-08-29T10:00:00Z");
  assert.equal(aggregate?.completedAt, "2026-08-29T10:30:00Z");
});

test("poll retry delay is bounded and supports fail-once sibling progress", () => {
  assert.equal(localPollRetryDelay(0), 1500);
  assert.equal(localPollRetryDelay(1), 3000);
  assert.equal(localPollRetryDelay(10), 15000);
  const current = [
    { id: "mail", source_kind: "email", status: "running" },
    { id: "calendar", source_kind: "calendar", status: "running" },
  ] as const;
  const afterFirstPoll = mergeLocalSyncJobs(
    [...current],
    [{ id: "calendar", source_kind: "calendar", status: "succeeded" }],
  );
  assert.equal(afterFirstPoll.find((job) => job.id === "mail")?.status, "running");
  assert.equal(afterFirstPoll.find((job) => job.id === "calendar")?.status, "succeeded");
  const afterRetry = mergeLocalSyncJobs(afterFirstPoll, [
    { id: "mail", source_kind: "email", status: "succeeded" },
  ]);
  assert.equal(
    afterRetry.every((job) => job.status === "succeeded"),
    true,
  );
});

test("new same-channel batch drops terminal history but retains genuinely active work", () => {
  const previous = [
    { id: "failed-old", source_kind: "email", status: "failed", local_batch_id: "mail:old" },
    { id: "active-old", source_kind: "email", status: "running", local_batch_id: "mail:active" },
    {
      id: "calendar",
      source_kind: "calendar",
      status: "succeeded",
      local_batch_id: "calendar:current",
    },
  ] as const;
  const next = replaceLocalTriggerBatch(
    [...previous],
    [{ id: "mail-new", source_kind: "email", status: "queued", local_batch_id: "mail:new" }],
    ["email"],
  );
  assert.deepEqual(
    next.map((job) => job.id),
    ["active-old", "calendar", "mail-new"],
  );
  assert.deepEqual(replaceLocalTriggerBatch(next, [], ["email", "calendar", "reminder"]), [
    next[0],
    next[2],
  ]);
});

test("local Mac sources are fixed to Mail, Calendar and Reminders", () => {
  assert.deepEqual(
    LOCAL_MAC_SOURCES.map((source) => [source.kind, source.channel, source.label]),
    [
      ["apple_mail", "email", "Apple Mail"],
      ["macos_calendar", "calendar", "macOS 日历"],
      ["macos_reminder", "reminder", "macOS 提醒事项"],
    ],
  );
});

test("local Mac UI fails closed outside an enabled desktop/development capability", () => {
  assert.equal(shouldShowLocalMacSources(true, "desktop"), true);
  assert.equal(shouldShowLocalMacSources(true, "development"), true);
  assert.equal(shouldShowLocalMacSources(true, "saas"), false);
  assert.equal(shouldShowLocalMacSources(false, "desktop"), false);
  assert.equal(shouldShowLocalMacSources(true, null), false);
});

test("first sync defaults to 90 days and supports bounded presets or a past custom day", () => {
  const now = new Date("2026-08-29T12:00:00.000Z");
  assert.equal(localInitialSyncSince("90", "", now), "2026-05-31T12:00:00.000Z");
  assert.equal(localInitialSyncSince("30", "", now), "2026-07-30T12:00:00.000Z");
  assert.equal(localInitialSyncSince("365", "", now), "2025-08-29T12:00:00.000Z");
  assert.equal(localInitialSyncSince("custom", "2026-01-15", now), "2026-01-15T00:00:00.000Z");
  assert.throws(() => localInitialSyncSince("custom", "2026-08-29", now), /past_date_required/);
});

test("persisted initial boundary is exact until the user explicitly changes range", () => {
  const persisted = "2026-05-31T08:17:43.123Z";
  const now = new Date("2026-08-29T12:00:00.000Z");
  assert.equal(
    resolveLocalInitialSyncSince({
      persisted,
      dirty: false,
      choice: "90",
      customDate: "",
      now,
    }),
    persisted,
  );
  assert.equal(
    resolveLocalInitialSyncSince({
      persisted,
      dirty: true,
      choice: "30",
      customDate: "",
      now,
    }),
    "2026-07-30T12:00:00.000Z",
  );
  assert.equal(
    resolveLocalInitialSyncSince({
      persisted,
      dirty: true,
      choice: "365",
      customDate: "",
      now,
    }),
    "2025-08-29T12:00:00.000Z",
  );
  assert.equal(
    resolveLocalInitialSyncSince({
      persisted,
      dirty: true,
      choice: "custom",
      customDate: "2026-02-03",
      now,
    }),
    "2026-02-03T00:00:00.000Z",
  );
});

test("flow rail reports real permission, scope, preview and sync state", () => {
  assert.deepEqual(
    localSourceFlow({
      permission: "authorized",
      selectedCollectionCount: 2,
      previewed: true,
      jobStatus: "running",
    }).map((step) => [step.id, step.state]),
    [
      ["permission", "complete"],
      ["scope", "complete"],
      ["preview", "complete"],
      ["sync", "active"],
    ],
  );
});

test("scope update keeps all three collection channels and explicit sync controls", () => {
  const update = buildLocalScopeUpdate({
    scopeVersion: "a".repeat(64),
    selected: {
      email: ["mail-inbox"],
      calendar: ["calendar-work"],
      reminder: ["reminders-today"],
    },
    initialSyncSince: "2026-05-31T12:00:00.000Z",
    autoSync: true,
  });
  assert.deepEqual(update.email_collection_ids, ["mail-inbox"]);
  assert.deepEqual(update.calendar_collection_ids, ["calendar-work"]);
  assert.deepEqual(update.reminder_collection_ids, ["reminders-today"]);
  assert.equal(update.analysis_enabled, false);
  assert.equal(update.auto_sync, true);
});

test("per-source status exposes persisted counts and failures without inventing history", () => {
  assert.deepEqual(
    localSourceJobSummary({
      source_kind: "macos_reminder",
      channel: "reminder",
      source_ids: ["source-1"],
      sync_enabled: true,
      record_count: 8,
      last_sync_at: "2026-08-29T10:00:00Z",
      latest_job: {
        id: "job-1",
        status: "partial",
        failed_count: 2,
        created_at: "2026-08-29T09:00:00Z",
        started_at: "2026-08-29T09:01:00Z",
        completed_at: "2026-08-29T10:00:00Z",
      },
    }),
    {
      status: "partial",
      recordCount: 8,
      failedCount: 2,
      lastSyncedAt: "2026-08-29T10:00:00Z",
    },
  );
  assert.deepEqual(localSourceJobSummary(undefined), {
    status: null,
    recordCount: null,
    failedCount: null,
    lastSyncedAt: null,
  });
});

test("an external completed reminder never auto-completes an internal action", () => {
  assert.equal(reminderMayCompleteInternalAction({ is_completed: true }), false);
  assert.equal(reminderMayCompleteInternalAction({ is_completed: false }), false);
});
