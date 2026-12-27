import assert from "node:assert/strict";
import test from "node:test";

import {
  activeDocumentAfterProcessing,
  failUploadItem,
  presentUploadResult,
  startUploadItem,
} from "./upload-state.ts";

test("a selected file starts in the uploading stage", () => {
  const item = startUploadItem("report.pdf");
  assert.equal(item.stage, "uploading");
  assert.equal(item.canonicalSaved, false);
});

test("index failure keeps an uploaded document visible and retryable", () => {
  const item = presentUploadResult("report.pdf", {
    id: "doc-1",
    title: "report.pdf",
    message: "saved",
    processing: {
      status: "index_pending",
      job_id: "job-1",
      error_code: "qdrant_unavailable",
      retryable: true,
    },
  });

  assert.equal(item.stage, "index_pending");
  assert.equal(item.canonicalSaved, true);
  assert.equal(item.retryable, true);
  assert.equal(item.documentId, "doc-1");
});

test("network failure before a document id remains an upload failure", () => {
  const item = failUploadItem(startUploadItem("broken.docx"), "network_unavailable");
  assert.equal(item.stage, "upload_failed");
  assert.equal(item.documentId, null);
  assert.equal(item.canonicalSaved, false);
});

test("terminal processing refreshes the open upload from server truth without hijacking another document", () => {
  const refreshed = [{ id: "doc-1", content: "parsed markdown" }];

  assert.equal(activeDocumentAfterProcessing(refreshed, "doc-1", "doc-1"), refreshed[0]);
  assert.equal(activeDocumentAfterProcessing(refreshed, "doc-1", "doc-2"), null);
});
