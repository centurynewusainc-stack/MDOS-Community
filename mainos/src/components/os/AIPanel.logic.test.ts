/// <reference types="node" />

import assert from "node:assert/strict";
import test from "node:test";

import {
  aiExecutionPresentation,
  buildChatSendPayload,
  conversationIdFromSearch,
  selectedAgentForConversation,
} from "./AIPanel.logic.ts";

test("conversation query selects an explicitly created empty conversation", () => {
  assert.equal(conversationIdFromSearch("?conversation=conversation-1"), "conversation-1");
  assert.equal(conversationIdFromSearch("?other=value"), null);
});

const agents = [
  { id: "agent-first", name: "First" },
  { id: "agent-second", name: "Second" },
];

test("restoring a non-first agent conversation aligns the selected agent", () => {
  assert.equal(
    selectedAgentForConversation(agents, {
      id: "conversation-1",
      agent_id: "agent-second",
    })?.id,
    "agent-second",
  );

  const payload = buildChatSendPayload("continue", "conversation-1", "agent-first");
  assert.deepEqual(payload, {
    message: "continue",
    conversation_id: "conversation-1",
  });
  assert.equal(Object.hasOwn(payload, "agent_id"), false);
});

test("restoring a general conversation keeps a null agent and omits agent_id", () => {
  assert.equal(
    selectedAgentForConversation(agents, {
      id: "conversation-general",
      agent_id: null,
    }),
    null,
  );

  const payload = buildChatSendPayload("continue", "conversation-general", "agent-second");
  assert.deepEqual(payload, {
    message: "continue",
    conversation_id: "conversation-general",
  });
  assert.equal(Object.hasOwn(payload, "agent_id"), false);
});

test("a new conversation carries the explicitly selected agent", () => {
  assert.deepEqual(buildChatSendPayload("start", null, "agent-second"), {
    message: "start",
    agent_id: "agent-second",
  });
});

test("deep research mode reaches new and existing conversations without changing agent binding", () => {
  assert.deepEqual(buildChatSendPayload("research", null, "agent-second", "research"), {
    message: "research",
    agent_id: "agent-second",
    analysis_mode: "research",
  });
  assert.deepEqual(
    buildChatSendPayload("continue research", "conversation-1", "agent-first", "research"),
    {
      message: "continue research",
      conversation_id: "conversation-1",
      analysis_mode: "research",
    },
  );
});

test("AI execution modes are presented truthfully and never claim a provider brand", () => {
  assert.deepEqual(aiExecutionPresentation("disabled"), {
    label: "AI 已禁用 · 知识库搜索仍可使用",
    canSend: false,
  });
  assert.deepEqual(aiExecutionPresentation("local"), {
    label: "本地 AI · 内容不经 MDOS 云端",
    canSend: true,
  });
  assert.deepEqual(aiExecutionPresentation("mdos_cloud"), {
    label: "MDOS AI 云端 · 回答附带知识引用",
    canSend: true,
  });
  assert.deepEqual(aiExecutionPresentation(null), {
    label: "AI 状态不可用",
    canSend: false,
  });
  for (const mode of ["disabled", "local", "mdos_cloud", null] as const) {
    assert.doesNotMatch(aiExecutionPresentation(mode).label, /DeepSeek/i);
  }
});
