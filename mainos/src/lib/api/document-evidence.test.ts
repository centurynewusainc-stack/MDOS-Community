/// <reference types="node" />

import assert from "node:assert/strict";
import test from "node:test";

import {
  canRestoreDocumentVersion,
  confirmDocumentVersionRestore,
  docAPI,
  documentEvidenceState,
  type Document,
  type DocumentVersion,
  type ParseArtifact,
} from "./client.ts";

const version: DocumentVersion = {
  id: "version-2",
  document_id: "document-1",
  version: 2,
  title: "Board minutes",
  content: "Approved minutes",
  file_size: 128,
  created_by: "user-1",
  note: "Before approved edits",
  created_at: "2026-08-15T04:00:00.000Z",
};

const artifact: ParseArtifact = {
  id: "artifact-1",
  document_id: "document-1",
  source_file_id: "source-file-1",
  ingestion_job_id: "job-1",
  status: "completed",
  parser_name: "markitdown",
  parser_version: "0.1.4",
  source_extension: ".docx",
  source_mime_type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  content_hash: "aabbccddeeff00112233445566778899",
  metadata_: { page_count: 4 },
  warnings: ["One embedded image was skipped"],
  quality_score: 0.98,
  duration_ms: 34,
  error: null,
  created_at: "2026-08-15T04:01:00.000Z",
};

const forwardCompatibleArtifact: ParseArtifact = {
  ...artifact,
  id: "artifact-2",
  status: "processing",
  parser_version: "0.1.5",
};

const restoredDocument: Document = {
  id: "document-1",
  organization_id: "organization-1",
  folder_id: null,
  uploaded_by: "user-1",
  visibility: "organization",
  allowed_user_ids: [],
  project_id: null,
  department: null,
  ai_content_policy: "inherit",
  effective_ai_content_policy: "allow_cloud",
  title: "Board minutes",
  file_type: "md",
  file_size: 128,
  content: "Approved minutes",
  summary: null,
  tags: null,
  chunk_count: 1,
  is_processed: true,
  version: 4,
  deleted_at: null,
  deletion_reason: null,
  merged_into_id: null,
  created_at: "2026-08-15T03:00:00.000Z",
  updated_at: "2026-08-15T04:02:00.000Z",
};

test("document evidence APIs use the persisted version and ParseArtifact routes", async () => {
  const requests: Array<{ method: string; url: string }> = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input, init) => {
    const url = String(input);
    requests.push({ method: init?.method ?? "GET", url });
    const body = url.endsWith("/versions?org_id=organization-1")
      ? [version]
      : url.endsWith("/parse-artifacts?org_id=organization-1")
        ? [artifact, forwardCompatibleArtifact]
        : restoredDocument;
    return new Response(JSON.stringify(body), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  };

  try {
    assert.deepEqual(await docAPI.listVersions("organization-1", "document-1"), [version]);
    assert.deepEqual(await docAPI.parseArtifacts("organization-1", "document-1"), [
      artifact,
      forwardCompatibleArtifact,
    ]);
    assert.deepEqual(
      await docAPI.restoreVersion("organization-1", "document-1", "version-2"),
      restoredDocument,
    );
  } finally {
    globalThis.fetch = originalFetch;
  }

  assert.deepEqual(requests, [
    {
      method: "GET",
      url: "http://localhost/api/v1/documents/document-1/versions?org_id=organization-1",
    },
    {
      method: "GET",
      url: "http://localhost/api/v1/documents/document-1/parse-artifacts?org_id=organization-1",
    },
    {
      method: "POST",
      url: "http://localhost/api/v1/documents/document-1/versions/version-2/restore?org_id=organization-1",
    },
  ]);
});

test("document evidence state keeps loading, error, empty, and ready distinct", () => {
  assert.equal(documentEvidenceState(true, null, 0), "loading");
  assert.equal(documentEvidenceState(false, "读取失败", 0), "error");
  assert.equal(documentEvidenceState(false, null, 0), "empty");
  assert.equal(documentEvidenceState(false, null, 2), "ready");
});

test("only authorized unlocked users can restore an older document version", () => {
  assert.equal(canRestoreDocumentVersion(true, false, false, 4, 2), true);
  assert.equal(canRestoreDocumentVersion(false, false, false, 4, 2), false);
  assert.equal(canRestoreDocumentVersion(true, true, false, 4, 2), false);
  assert.equal(canRestoreDocumentVersion(true, false, true, 4, 2), false);
  assert.equal(canRestoreDocumentVersion(true, false, false, 4, 4), false);
  assert.equal(canRestoreDocumentVersion(true, false, false, 4, 5), false);
});

test("version restore requires confirmation and publishes the restored document", async () => {
  const events: string[] = [];
  const accepted = await confirmDocumentVersionRestore({
    allowed: true,
    confirm: () => {
      events.push("confirm");
      return true;
    },
    restore: async () => {
      events.push("restore");
      return restoredDocument;
    },
    onRestored: (document) => events.push(`publish:v${document.version}`),
  });
  assert.equal(accepted.status, "restored");
  assert.equal(accepted.status === "restored" ? accepted.value.version : null, 4);
  assert.deepEqual(events, ["confirm", "restore", "publish:v4"]);

  const cancelledEvents: string[] = [];
  const cancelled = await confirmDocumentVersionRestore({
    allowed: true,
    confirm: () => false,
    restore: async () => {
      cancelledEvents.push("restore");
      return restoredDocument;
    },
    onRestored: () => cancelledEvents.push("publish"),
  });
  assert.equal(cancelled.status, "cancelled");
  assert.deepEqual(cancelledEvents, []);

  const forbiddenEvents: string[] = [];
  const forbidden = await confirmDocumentVersionRestore({
    allowed: false,
    confirm: () => {
      forbiddenEvents.push("confirm");
      return true;
    },
    restore: async () => restoredDocument,
    onRestored: () => forbiddenEvents.push("publish"),
  });
  assert.equal(forbidden.status, "forbidden");
  assert.deepEqual(forbiddenEvents, []);
});

test("source-read-only restore is rejected before confirmation or persistence", async () => {
  const events: string[] = [];
  const outcome = await confirmDocumentVersionRestore({
    allowed: canRestoreDocumentVersion(true, false, true, 4, 2),
    confirm: () => {
      events.push("confirm");
      return true;
    },
    restore: async () => {
      events.push("restore");
      return restoredDocument;
    },
    onRestored: () => events.push("publish"),
  });

  assert.equal(outcome.status, "forbidden");
  assert.deepEqual(events, []);
});
