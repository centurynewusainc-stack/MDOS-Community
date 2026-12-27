import assert from "node:assert/strict";
import test from "node:test";

import { openNewDocumentDraft } from "./document-draft.ts";
import { saveUnsavedDocumentDraft } from "./document-save.ts";

test("saving an unsaved draft creates exactly one document and publishes it", async () => {
  let calls = 0;
  let publishedId: string | null = null;
  const created = { id: "doc-1", title: "工作记录" };

  const result = await saveUnsavedDocumentDraft({
    draft: {
      ...openNewDocumentDraft("folder-1"),
      title: " 工作记录 ",
      content: "# 今日",
      tags: ["工作", "工作", "复盘"],
    },
    create: async (payload) => {
      calls += 1;
      assert.deepEqual(payload, {
        title: "工作记录",
        content: "# 今日",
        folder_id: "folder-1",
        file_type: "md",
        tags: { labels: ["工作", "复盘"], confirmed: true },
        visibility: "organization",
        allowed_user_ids: [],
      });
      return created;
    },
    onSaved: (document) => {
      publishedId = document.id;
    },
  });

  assert.equal(calls, 1);
  assert.equal(result, created);
  assert.equal(publishedId, "doc-1");
});
