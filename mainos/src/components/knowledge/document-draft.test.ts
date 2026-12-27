import assert from "node:assert/strict";
import test from "node:test";

import {
  cancelDocumentDraft,
  openNewDocumentDraft,
  validateDocumentDraft,
} from "./document-draft.ts";

test("new opens a complete unsaved draft without creating a record", () => {
  const draft = openNewDocumentDraft("folder-1");

  assert.equal(draft.persistedId, null);
  assert.equal(draft.mode, "editing");
  assert.equal(draft.title, "");
  assert.equal(draft.content, "");
  assert.equal(draft.folderId, "folder-1");
  assert.deepEqual(draft.tags, []);
  assert.equal(draft.visibility, "organization");
});

test("cancel discards an unsaved draft", () => {
  assert.equal(cancelDocumentDraft({ ...openNewDocumentDraft(), title: "未保存标题" }), null);
});

test("title is required but markdown body may be saved empty", () => {
  assert.deepEqual(validateDocumentDraft(openNewDocumentDraft()), {
    valid: false,
    message: "请输入文档标题",
  });
  assert.deepEqual(validateDocumentDraft({ ...openNewDocumentDraft(), title: "会议纪要" }), {
    valid: true,
    message: null,
  });
});
