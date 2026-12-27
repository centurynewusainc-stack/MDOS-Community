/// <reference types="node" />

import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { after, afterEach } from "node:test";
import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { createServer } from "vite";
import { validateKnowledgeSearch } from "../lib/document-navigation.ts";

import type { DecisionAnalysis, DecisionEvidence } from "../lib/api/client";

const { JSDOM } = createRequire(import.meta.url)("jsdom") as { JSDOM: new (...args: any[]) => any };
const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', {
  url: "http://localhost/decisions",
});
Object.assign(globalThis, {
  window: dom.window,
  self: dom.window,
  scrollTo: () => {},
  document: dom.window.document,
  HTMLElement: dom.window.HTMLElement,
  Event: dom.window.Event,
  MouseEvent: dom.window.MouseEvent,
  IS_REACT_ACT_ENVIRONMENT: true,
});
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });

const rootDir = fileURLToPath(new URL("../..", import.meta.url));
const vite = await createServer({
  root: rootDir,
  configFile: false,
  appType: "custom",
  logLevel: "silent",
  server: { middlewareMode: true, hmr: false, watch: null },
  ssr: { noExternal: ["@tanstack/react-router", "@tanstack/router-core"] },
  resolve: { alias: { "@": fileURLToPath(new URL("../../src", import.meta.url)) } },
  plugins: [react()],
});
const {
  createHashHistory,
  createBrowserHistory,
  createRootRoute,
  createRoute,
  createRouter,
  RouterProvider,
} = await vite.ssrLoadModule("@tanstack/react-router");
const { EvidenceCard, DecisionEvidencePanel } = await vite.ssrLoadModule(
  "/src/components/decisions/DecisionEvidencePanel.tsx",
);
const { DecisionCanvas } = await vite.ssrLoadModule("/src/components/decisions/DecisionCanvas.tsx");
const { DecisionRetrospectiveForm } = await vite.ssrLoadModule(
  "/src/components/decisions/DecisionRetrospectiveForm.tsx",
);
let mounted: Root | null = null;

async function render(element: React.ReactNode) {
  const container = document.getElementById("root")!;
  await act(async () => {
    mounted = createRoot(container);
    mounted.render(element);
  });
}

afterEach(async () => {
  if (mounted) await act(async () => mounted?.unmount());
  mounted = null;
  document.body.innerHTML = '<div id="root"></div>';
});
after(async () => {
  await vite.close();
  dom.window.close();
});

for (const desktop of [false, true]) {
  test(`verified decision evidence keeps its document in ${desktop ? "desktop hash" : "web"} navigation`, async () => {
    dom.reconfigure({
      url: desktop ? "http://localhost/desktop.html#/decisions" : "http://localhost/decisions",
    });
    const rootRoute = createRootRoute();
    const sourceRoute = createRoute({
      getParentRoute: () => rootRoute,
      path: "/decisions",
      component: () =>
        React.createElement(EvidenceCard, {
          evidence: {
            id: "e-1",
            stance: "support",
            provenance_status: "verified",
            current: true,
            title: "Verified source",
            document_id: "doc-17",
            document_title: "Original source",
            open_target: "/knowledge?document=doc-17&position=L17",
          },
        }),
    });
    const knowledgeRoute = createRoute({
      getParentRoute: () => rootRoute,
      path: "/knowledge",
      validateSearch: validateKnowledgeSearch,
    });
    const history = desktop
      ? createHashHistory({ window: dom.window })
      : createBrowserHistory({ window: dom.window });
    const router = createRouter({
      routeTree: rootRoute.addChildren([sourceRoute, knowledgeRoute]),
      history,
      isServer: false,
    });
    await router.load();
    await render(React.createElement(RouterProvider, { router }));
    const link = document.querySelector<HTMLAnchorElement>("a")!;
    assert.ok(link);
    await act(async () => {
      link.click();
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    assert.equal(router.state.location.pathname, "/knowledge");
    assert.equal(router.state.location.search.document, "doc-17");
    assert.equal(router.state.location.search.position, "L17");
    if (desktop) assert.equal(window.location.pathname, "/desktop.html");
    history.destroy();
  });
}

test("revoked evidence renders fixed redaction and no document link", async () => {
  const revoked: DecisionEvidence = {
    id: "e-1",
    stance: "support",
    provenance_status: "verified",
    current: false,
    invalidation_reason: "evidence_revoked",
    title: "来源已不可访问",
    content: null,
    source_quote: null,
    document_title: null,
    open_target: null,
  };
  await render(React.createElement(EvidenceCard, { evidence: revoked }));
  const text = document.body.textContent ?? "";
  assert.match(text, /来源已不可访问/);
  assert.match(text, /访问权已变化/);
  assert.equal(document.querySelectorAll("a").length, 0);
  assert.doesNotMatch(text, /机密原文/);
});

test("AI output is labelled draft and contains no final-choice control", async () => {
  const analysis: DecisionAnalysis = {
    id: "a-1",
    decision_version: 2,
    stale: false,
    execution_mode: "local",
    provider: "local",
    model: "qwen",
    evidence_summary: "证据支持试点",
    option_tradeoffs: [],
    counterargument: "样本可能偏小",
    missing_information: ["预算"],
    citation_ids: ["e-1"],
    created_at: null,
  };
  await render(
    React.createElement(DecisionEvidencePanel, {
      evidence: [],
      assumptions: [],
      analyses: [analysis],
    }),
  );
  const text = document.body.textContent ?? "";
  assert.match(text, /AI 分析草稿/);
  assert.match(text, /最强反方/);
  assert.doesNotMatch(text, /最终选择|替你决定|确认决定/);
  assert.equal(document.querySelectorAll("button").length, 0);
});

test("open evidence and assumptions expose the reversible review controls", async () => {
  let detached = "";
  let resolved = "";
  await render(
    React.createElement(DecisionEvidencePanel, {
      evidence: [
        {
          id: "e-current",
          stance: "support",
          provenance_status: "verified",
          current: true,
          title: "当前证据",
          source_quote: "已核对的原文",
        },
      ],
      assumptions: [
        {
          id: "assumption-open",
          kind: "assumption",
          content: "客户会接受试点",
          status: "open",
        },
      ],
      analyses: [],
      editable: true,
      busy: false,
      onDetachEvidence: (id: string) => {
        detached = id;
      },
      onResolveAssumption: (id: string, status: string) => {
        resolved = `${id}:${status}`;
      },
    }),
  );

  const buttons = [...document.querySelectorAll("button")];
  const detachButton = buttons.find((button) => button.textContent?.includes("移除"));
  const confirmButton = buttons.find((button) => button.textContent?.includes("确认"));
  assert.ok(detachButton);
  assert.ok(confirmButton);
  await act(async () => detachButton.click());
  await act(async () => confirmButton.click());
  assert.equal(detached, "e-current");
  assert.equal(resolved, "assumption-open:confirmed");
});

test("pending follow-up can be completed from the decision canvas", async () => {
  let completed = "";
  await render(
    React.createElement(DecisionCanvas, {
      detail: {
        decision: {
          id: "d-1",
          organization_id: "org-1",
          title: "是否扩大试点",
          question: "是否扩大试点？",
          status: "decided",
          visibility: "private",
          allowed_user_ids: [],
          version: 4,
          created_by: "u-1",
          can_manage: true,
          decision: "扩大到两个团队",
        },
        evidence: [],
        options: [],
        assumptions: [],
        follow_ups: [
          {
            id: "follow-1",
            title: "确认负责人",
            owner_id: "u-1",
            status: "pending",
          },
        ],
        retrospectives: [],
        lesson_candidates: [],
        analyses: [],
        timeline: [],
        needs_reassessment: false,
        reassessment_reasons: [],
      },
      selectedOptionId: null,
      busy: false,
      onSelectOption: () => undefined,
      onAddOption: () => undefined,
      onEditDecision: () => undefined,
      onEditOption: () => undefined,
      onAnalyze: () => undefined,
      onDecide: () => undefined,
      onReview: () => undefined,
      onArchive: () => undefined,
      onCompleteFollowUp: (id: string) => {
        completed = id;
      },
    }),
  );

  const button = [...document.querySelectorAll("button")].find((candidate) =>
    candidate.textContent?.includes("标记完成"),
  );
  assert.ok(button);
  await act(async () => button.click());
  assert.equal(completed, "follow-1");
});

test("decision canvas distinguishes the latest review window from total history", async () => {
  await render(
    React.createElement(DecisionCanvas, {
      detail: {
        decision: {
          id: "d-history",
          organization_id: "org-1",
          title: "长期复盘",
          question: "复盘口径是否真实？",
          status: "retrospected",
          visibility: "private",
          allowed_user_ids: [],
          version: 103,
          created_by: "u-1",
          can_manage: true,
        },
        evidence: [],
        options: [],
        assumptions: [],
        follow_ups: [],
        retrospectives: Array.from({ length: 100 }, (_, index) => ({
          id: `review-${index + 1}`,
          actual_outcome: `结果 ${index + 1}`,
          result: "as_expected" as const,
          assumptions_confirmed: [],
          assumptions_refuted: [],
          lessons_learned: `经验 ${index + 1}`,
        })),
        lesson_candidates: Array.from({ length: 100 }, (_, index) => ({
          id: `lesson-${index + 1}`,
          artifact_type: "decision_lesson_candidate" as const,
          is_memory: false as const,
          decision_id: "d-history",
          retrospective_id: `review-${index + 1}`,
          lesson: `经验 ${index + 1}`,
        })),
        analyses: [],
        timeline: [],
        needs_reassessment: false,
        reassessment_reasons: [],
        history_counts: {
          retrospectives: 101,
          lesson_candidates: 101,
          retrospectives_truncated: true,
        },
        history_limits: { timeline: 200, analyses: 20, retrospectives: 100 },
      },
      selectedOptionId: null,
      busy: false,
      onSelectOption: () => undefined,
      onAddOption: () => undefined,
      onEditDecision: () => undefined,
      onEditOption: () => undefined,
      onAnalyze: () => undefined,
      onDecide: () => undefined,
      onReview: () => undefined,
      onArchive: () => undefined,
      onCompleteFollowUp: () => undefined,
    }),
  );

  const text = document.body.textContent ?? "";
  assert.match(text, /最近 100 \/ 共 101 次复盘/);
  assert.match(text, /最近 100 \/ 共 101 条经验候选/);
  assert.doesNotMatch(text, /已追加 1 次复盘/);
});

test("decision canvas reports the actual count when review history is not truncated", async () => {
  await render(
    React.createElement(DecisionCanvas, {
      detail: {
        decision: {
          id: "d-short-history",
          organization_id: "org-1",
          title: "首次复盘",
          question: "未截断数量是否真实？",
          status: "retrospected",
          visibility: "private",
          allowed_user_ids: [],
          version: 3,
          created_by: "u-1",
          can_manage: true,
        },
        evidence: [],
        options: [],
        assumptions: [],
        follow_ups: [],
        retrospectives: [
          {
            id: "review-only",
            actual_outcome: "首次结果",
            result: "as_expected",
            assumptions_confirmed: [],
            assumptions_refuted: [],
            lessons_learned: "首次经验",
          },
        ],
        lesson_candidates: [
          {
            id: "lesson-only",
            artifact_type: "decision_lesson_candidate",
            is_memory: false,
            decision_id: "d-short-history",
            retrospective_id: "review-only",
            lesson: "首次经验",
          },
        ],
        analyses: [],
        timeline: [],
        needs_reassessment: false,
        reassessment_reasons: [],
        history_counts: {
          retrospectives: 1,
          lesson_candidates: 1,
          retrospectives_truncated: false,
        },
        history_limits: { timeline: 200, analyses: 20, retrospectives: 100 },
      },
      selectedOptionId: null,
      busy: false,
      onSelectOption: () => undefined,
      onAddOption: () => undefined,
      onEditDecision: () => undefined,
      onEditOption: () => undefined,
      onAnalyze: () => undefined,
      onDecide: () => undefined,
      onReview: () => undefined,
      onArchive: () => undefined,
      onCompleteFollowUp: () => undefined,
    }),
  );

  const text = document.body.textContent ?? "";
  assert.match(text, /最近 1 \/ 共 1 次复盘/);
  assert.match(text, /最近 1 \/ 共 1 条经验候选/);
  assert.doesNotMatch(text, /最近 100 \/ 共 1/);
});

test("retrospective form exposes assumption outcomes and lesson context", async () => {
  await render(
    React.createElement(DecisionRetrospectiveForm, {
      busy: false,
      assumptions: [
        {
          id: "assumption-1",
          kind: "assumption",
          content: "客户会接受年度订阅",
          status: "open",
        },
      ],
      onSave: () => undefined,
      onCancel: () => undefined,
    }),
  );
  const text = document.body.textContent ?? "";
  assert.match(text, /本次假设结论/);
  assert.match(text, /已确认/);
  assert.match(text, /已推翻/);
  assert.ok(document.querySelector('textarea[placeholder="这条经验适用于什么场景？"]'));
  assert.ok(document.querySelector('textarea[placeholder="应避免重复的反模式是什么？"]'));
  assert.ok(document.querySelector('input[type="date"]'));
});
