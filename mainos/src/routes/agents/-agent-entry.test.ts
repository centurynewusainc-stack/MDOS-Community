import assert from "node:assert/strict";
import test from "node:test";

import { startAgentConversation } from "./-agent-entry.ts";

test("start conversation carries the selected agent and sends nothing", async () => {
  const calls: string[] = [];
  const result = await startAgentConversation(
    {
      create: async (agentId: string) => {
        calls.push(agentId);
        return { id: "conversation-1" };
      },
    },
    "agent-1",
  );

  assert.deepEqual(calls, ["agent-1"]);
  assert.equal(result.sentMessages, 0);
  assert.equal(result.target, "/?conversation=conversation-1");
});
