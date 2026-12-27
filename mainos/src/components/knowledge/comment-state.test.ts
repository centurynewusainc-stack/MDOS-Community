import assert from "node:assert/strict";
import test from "node:test";

import type { Comment } from "../../lib/api/client.ts";
import { mergeCommentById, mergeCommentList, removeCommentById } from "./comment-state.ts";

function comment(id: string, parentId: string | null = null): Comment {
  return {
    id,
    document_id: "doc-1",
    user_id: "user-1",
    parent_id: parentId,
    content: id,
    mentions: [],
    created_at: "2026-09-01T00:00:00Z",
    updated_at: "2026-09-01T00:00:00Z",
    user_name: "User",
    user_email: "user@example.com",
    replies: [],
  };
}

test("HTTP response and SSE event merge into one comment", () => {
  const incoming = comment("c1");
  assert.deepEqual(mergeCommentById(mergeCommentById([], incoming), incoming), [incoming]);
});

test("a reply is attached exactly once even when SSE arrives first", () => {
  const parent = comment("parent");
  const reply = comment("reply", "parent");
  const merged = mergeCommentList(mergeCommentById([parent], reply), [parent, reply]);

  assert.equal(merged.length, 1);
  assert.deepEqual(
    merged[0].replies.map((item) => item.id),
    ["reply"],
  );
});

test("delete removes nested comments by id", () => {
  const parent = { ...comment("parent"), replies: [comment("reply", "parent")] };
  assert.deepEqual(removeCommentById([parent], "reply")[0].replies, []);
});
