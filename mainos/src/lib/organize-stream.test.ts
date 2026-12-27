import assert from "node:assert/strict";
import test from "node:test";
import { readOrganizeStream } from "./organize-stream.ts";
import * as activity from "./organize-stream.ts";

test("split UTF-8 progress frames arrive before the final result", async () => {
  const text = new TextEncoder().encode(
    JSON.stringify({ type: "progress", message: "整理文档" }) +
      "\n" +
      JSON.stringify({
        type: "complete",
        plan: { groups: [], title_suggestions: [], summary: "完成" },
        stats: { classified: 1 },
      }) +
      "\n",
  );
  const events: any[] = [];
  const result = await readOrganizeStream(
    new Response(
      new ReadableStream({
        start(c) {
          for (let i = 0; i < text.length; i += 7) c.enqueue(text.slice(i, i + 7));
          c.close();
        },
      }),
    ),
    (e) => events.push(e),
  );
  assert.equal(events[0].message, "整理文档");
  assert.equal(result.stats.classified, 1);
  assert.equal(result.plan.summary, "完成");
});
test("truncated stream is not silently treated as completed", async () => {
  await assert.rejects(
    readOrganizeStream(new Response('{"type":"heartbeat"}\n'), () => {}),
    /中断/,
  );
});
test("server terminal error reaches the user without returning a plan", async () => {
  await assert.rejects(
    readOrganizeStream(new Response('{"type":"error","message":"模型超时"}\n'), () => {}),
    /模型超时/,
  );
});

test("heartbeats and duplicate elapsed updates cannot reset business waiting time or overwrite the active document", () => {
  let state = activity.createOrganizeActivity(1000);
  state = activity.recordOrganizeProgress(
    state,
    {
      type: "progress",
      step: "waiting_model",
      documents: [{ id: "one", title: "Document one" }],
      completed: 0,
      total: 215,
    },
    2000,
  );
  state = activity.recordOrganizeProgress(state, { type: "heartbeat", elapsed_seconds: 45 }, 46000);
  assert.equal(state.lastBusinessAt, 2000);
  assert.equal(state.lastHeartbeatAt, 46000);
  assert.equal(state.current?.documents?.[0].id, "one");
  assert.equal(state.current?.completed, 0);
  assert.equal(state.history.length, 1);
  state = activity.recordOrganizeProgress(state, { ...state.current!, elapsed_seconds: 50 }, 51000);
  assert.equal(state.lastBusinessAt, 2000);
  assert.equal(state.history.length, 1);
});

test("document history keeps the latest 2000 actual events without inventing outcomes", () => {
  let state = activity.createOrganizeActivity(0);
  for (let index = 0; index < 2005; index++)
    state = activity.recordOrganizeProgress(
      state,
      {
        type: "progress",
        documents: [{ id: `doc-${index}`, title: `Document ${index}` }],
        step: "waiting_model",
      },
      index * 1000,
    );
  assert.equal(state.history.length, 2000);
  assert.equal(state.historyCount, 2005);
  assert.equal(state.history[0].document.id, "doc-5");
  assert.equal(state.history[1999].document.id, "doc-2004");
  assert.equal(state.history[1999].event.outcome, undefined);
});
