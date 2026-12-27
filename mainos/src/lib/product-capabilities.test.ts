import assert from "node:assert/strict";
import test from "node:test";

import {
  capabilityForPathname,
  visibleNavigationItems,
  type ProductCapabilities,
  type ProductNavigationItem,
} from "./product-capabilities.ts";

const nav = [
  { label: "驾驶舱", to: "/", capability: "dashboard" },
  { label: "知识库", to: "/knowledge", capability: "documents" },
  { label: "AI Agent", to: "/agents", capability: "agents" },
  { label: "项目空间", to: "/projects", capability: "projects" },
  { label: "工作流", to: "/workflows", capability: "workflows" },
  { label: "连续记忆", to: "/memories", capability: "memories" },
  { label: "每日行动", to: "/daily", capability: "daily_actions" },
  { label: "决策空间", to: "/decisions", capability: "decisions" },
  { label: "邮件中心", to: "/email", capability: "email" },
  { label: "日历", to: "/calendar", capability: "calendar" },
  { label: "会议纪要", to: "/meetings", capability: "meetings" },
  { label: "执行中心", to: "/executions", capability: "executions" },
  { label: "成长仪表盘", to: "/growth", capability: "growth" },
  { label: "高管仪表盘", to: "/executive", capability: "executive" },
  { label: "时间线", to: "/timeline", capability: "timeline" },
  { label: "数据分析", to: "/analytics", capability: "analytics" },
  { label: "团队协作", to: "/team", capability: "organizations" },
  { label: "设置中心", to: "/settings", capability: "organization_settings" },
] satisfies ProductNavigationItem[];

const stableCapabilities: ProductCapabilities = Object.fromEntries(
  nav.map((item) => [
    item.capability,
    {
      stage: "A",
      status: [
        "email",
        "calendar",
        "meetings",
        "executions",
        "growth",
        "executive",
        "timeline",
      ].includes(item.capability)
        ? "unaccepted"
        : "stable",
      enabled: ![
        "email",
        "calendar",
        "meetings",
        "executions",
        "growth",
        "executive",
        "timeline",
      ].includes(item.capability),
      reason: "Stage A capability state",
    },
  ]),
);

stableCapabilities.daily_actions = {
  stage: "C",
  status: "stable",
  enabled: true,
  reason: "default runtime capability enabled",
};

stableCapabilities.decisions = {
  stage: "D",
  status: "stable",
  enabled: true,
  reason: "default runtime capability enabled",
};

test("visibleNavigationItems retains accepted Stage A through D navigation", () => {
  assert.deepEqual(
    visibleNavigationItems(nav, stableCapabilities).map((item) => item.to),
    [
      "/",
      "/knowledge",
      "/agents",
      "/projects",
      "/workflows",
      "/memories",
      "/daily",
      "/decisions",
      "/analytics",
      "/team",
      "/settings",
    ],
  );
});

test("visibleNavigationItems fails closed when capability loading fails", () => {
  assert.deepEqual(
    visibleNavigationItems(nav, {}).map((item) => item.to),
    [],
  );
});

test("visibleNavigationItems exposes accepted memories and decisions without Stage E", () => {
  const stageBOnly: ProductCapabilities = {
    ...stableCapabilities,
    memories: {
      stage: "B",
      status: "stable",
      enabled: true,
      reason: "default runtime capability enabled",
    },
  };

  assert.deepEqual(
    visibleNavigationItems(nav, stageBOnly).map((item) => item.to),
    [
      "/",
      "/knowledge",
      "/agents",
      "/projects",
      "/workflows",
      "/memories",
      "/daily",
      "/decisions",
      "/analytics",
      "/team",
      "/settings",
    ],
  );
});

test("visibleNavigationItems keeps accepted Stage D independent from Stage E", () => {
  const stageCOnly: ProductCapabilities = {
    ...stableCapabilities,
    daily_actions: {
      stage: "C",
      status: "stable",
      enabled: true,
      reason: "default runtime capability enabled",
    },
  };

  const visible = visibleNavigationItems(nav, stageCOnly).map((item) => item.to);
  assert.ok(visible.includes("/daily"));
  assert.ok(!visible.includes("/email"));
  assert.ok(visible.includes("/decisions"));
});

test("continuity route observes the dedicated continuity capability", () => {
  assert.equal(capabilityForPathname("/continuity"), "continuity");
  assert.equal(capabilityForPathname("/continuity/timeline"), "continuity");
});
