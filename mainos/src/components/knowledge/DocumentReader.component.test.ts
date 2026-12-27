/// <reference types="node" />

import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { after, afterEach } from "node:test";
import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { createServer, type Plugin } from "vite";

import type {
  Document,
  DocumentRelation,
  DocumentStructure,
  DocumentVersion,
  ParseArtifact,
} from "../../lib/api/client";

const { JSDOM } = createRequire(import.meta.url)("jsdom") as {
  JSDOM: new (...args: any[]) => any;
};

type Deferred<Value> = {
  promise: Promise<Value>;
  resolve: (value: Value) => void;
  reject: (error: unknown) => void;
};

function deferred<Value>(): Deferred<Value> {
  let resolve!: (value: Value) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<Value>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', {
  url: "http://localhost/knowledge",
});
Object.assign(globalThis, {
  window: dom.window,
  document: dom.window.document,
  HTMLElement: dom.window.HTMLElement,
  Event: dom.window.Event,
  MouseEvent: dom.window.MouseEvent,
  getComputedStyle: dom.window.getComputedStyle,
  IS_REACT_ACT_ENVIRONMENT: true,
});
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });

class TestIntersectionObserver {
  observe() {}
  disconnect() {}
  unobserve() {}
}
Object.assign(globalThis, { IntersectionObserver: TestIntersectionObserver });
Object.assign(dom.window, { IntersectionObserver: TestIntersectionObserver });
dom.window.HTMLElement.prototype.scrollIntoView = () => {};

const mockDependencies: Plugin = {
  name: "document-reader-test-boundaries",
  enforce: "pre",
  resolveId(source, importer) {
    if (
      source === "/src/lib/auth/AuthProvider" ||
      source.endsWith("/src/lib/auth/AuthProvider") ||
      source.endsWith("/src/lib/auth/AuthProvider.tsx")
    ) {
      return "\0document-reader-auth";
    }
    if (
      importer !== "\0document-reader-api" &&
      (source === "/src/lib/api/client" ||
        source.endsWith("/src/lib/api/client") ||
        source.endsWith("/src/lib/api/client.ts"))
    ) {
      return "\0document-reader-api";
    }
    const mocks: Record<string, string> = {
      "@/lib/auth/AuthProvider": "\0document-reader-auth",
      "@/lib/api/client": "\0document-reader-api",
      "./CommentSection": "\0document-reader-comments",
      "@/components/editor/MarkdownEditor": "\0document-reader-editor",
      "@/components/ui/Markdown": "\0document-reader-markdown",
      "./OrganizePanel": "\0document-reader-organize",
    };
    return mocks[source];
  },
  load(id) {
    if (id === "\0document-reader-auth") {
      return "export const useAuth = () => window.__DOCUMENT_READER_AUTH__;";
    }
    if (id === "\0document-reader-api") {
      return `
        export {
          canRestoreDocumentVersion,
          confirmDocumentVersionRestore,
          documentEvidenceState,
        } from "/src/lib/api/client.ts";
        const boundary = (group) => new Proxy({}, {
          get(_target, property) {
            return (...args) => window.__DOCUMENT_READER_API__[group][property](...args);
          },
        });
        export const docAPI = boundary("docAPI");
        export const orgAPI = boundary("orgAPI");
        export const projectAPI = boundary("projectAPI");
        export const workflowAPI = boundary("workflowAPI");
      `;
    }
    if (id === "\0document-reader-editor") {
      return "export const MarkdownEditor = () => null;";
    }
    if (id === "\0document-reader-markdown") {
      return "export const Markdown = () => null;";
    }
    if (id === "\0document-reader-organize") {
      return "export const OrganizePanel = () => null;";
    }
    if (id === "\0document-reader-comments") {
      return "export const CommentSection = () => null;";
    }
  },
};

const mainosRoot = fileURLToPath(new URL("../../..", import.meta.url));
const vite = await createServer({
  root: mainosRoot,
  configFile: false,
  appType: "custom",
  logLevel: "silent",
  server: { middlewareMode: true, hmr: false, watch: null },
  resolve: { alias: { "@": fileURLToPath(new URL("../../../src", import.meta.url)) } },
  plugins: [mockDependencies, react()],
});

const { DocumentReader } = await vite.ssrLoadModule("/src/components/knowledge/DocumentReader.tsx");

const currentDocument: Document = {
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
  content: "# Board minutes",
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

const historicalVersion: DocumentVersion = {
  id: "version-2",
  document_id: currentDocument.id,
  version: 2,
  title: currentDocument.title,
  content: "Earlier minutes",
  file_size: 112,
  created_by: "user-1",
  note: "Before edits",
  created_at: "2026-08-15T04:00:00.000Z",
};

const parseArtifact: ParseArtifact = {
  id: "artifact-1",
  document_id: currentDocument.id,
  source_file_id: "source-file-1",
  ingestion_job_id: "job-1",
  status: "completed",
  parser_name: "markitdown",
  parser_version: "0.1.4",
  source_extension: ".docx",
  source_mime_type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  content_hash: "aabbccddeeff00112233445566778899",
  metadata_: { page_count: 4 },
  warnings: null,
  quality_score: 0.98,
  duration_ms: 34,
  error: null,
  created_at: "2026-08-15T04:01:00.000Z",
};

const forwardCompatibleArtifact: ParseArtifact = {
  ...parseArtifact,
  id: "artifact-2",
  status: "processing",
  parser_version: "0.1.5",
};

const emptyStructure: DocumentStructure = {
  document_id: currentDocument.id,
  status: "empty",
  chunk_count: 0,
  total_tokens: 0,
  parse_warnings: [],
  chunks: [],
};

type RenderOptions = {
  doc?: Document;
  canWrite?: boolean;
  versions?: Promise<DocumentVersion[]>;
  artifacts?: Promise<ParseArtifact[]>;
  relations?: Promise<DocumentRelation[]>;
  restoreVersion?: () => Promise<Document>;
  onContentUpdate?: (document: Document) => void;
  updateDocument?: (...args: any[]) => Promise<Document>;
};

let mountedRoot: Root | null = null;

async function renderReader({
  doc = currentDocument,
  canWrite = true,
  versions = Promise.resolve([]),
  artifacts = Promise.resolve([]),
  relations = Promise.resolve([]),
  restoreVersion = async () => currentDocument,
  onContentUpdate,
  updateDocument = async () => currentDocument,
}: RenderOptions = {}) {
  dom.window.__DOCUMENT_READER_AUTH__ = {
    user: { id: "user-1", full_name: "Uploader" },
    org: { id: "organization-1", name: "MDOS" },
    role: "member",
    permissions: {
      can_write: canWrite,
      can_manage: false,
      can_manage_members: false,
      is_owner: false,
    },
  };
  dom.window.__DOCUMENT_READER_API__ = {
    docAPI: {
      listVersions: () => versions,
      parseArtifacts: () => artifacts,
      restoreVersion,
      structure: async () => emptyStructure,
      relations: () => relations,
      update: updateDocument,
    },
    orgAPI: {
      members: async () => [
        { id: "membership-1", user_id: "user-1", full_name: "Uploader", role: "member" },
        { id: "membership-2", user_id: "user-2", full_name: "Alice", role: "member" },
      ],
    },
    projectAPI: { list: async () => [] },
    workflowAPI: {},
  };

  const container = document.getElementById("root")!;
  await act(async () => {
    mountedRoot = createRoot(container);
    mountedRoot.render(React.createElement(DocumentReader, { doc, onContentUpdate }));
  });
  const history = document.querySelector<HTMLButtonElement>(
    'button[aria-label="查看版本与解析来源"]',
  );
  assert.ok(history, "DocumentReader renders the evidence control");
  await act(async () => history.click());
}

async function cleanupReader() {
  if (mountedRoot) {
    await act(async () => mountedRoot?.unmount());
    mountedRoot = null;
  }
  const oldContainer = document.getElementById("root")!;
  const nextContainer = document.createElement("div");
  nextContainer.id = "root";
  oldContainer.replaceWith(nextContainer);
}

async function waitFor(assertion: () => void) {
  let lastError: unknown;
  for (let attempt = 0; attempt < 30; attempt += 1) {
    try {
      assertion();
      return;
    } catch (error) {
      lastError = error;
      await act(async () => new Promise((resolve) => setTimeout(resolve, 0)));
    }
  }
  throw lastError;
}

function pageText() {
  return document.body.textContent?.replace(/\s+/g, " ") ?? "";
}

function restoreButton() {
  return [...document.querySelectorAll<HTMLButtonElement>("button")].find(
    (button) => button.textContent?.trim() === "恢复" || button.textContent?.trim() === "恢复中…",
  );
}

function editButton() {
  return [...document.querySelectorAll<HTMLButtonElement>("button")].find(
    (button) => button.textContent?.trim() === "编辑",
  );
}

function saveButton() {
  return [...document.querySelectorAll<HTMLButtonElement>("button")].find(
    (button) => button.textContent?.trim() === "保存",
  );
}

declare global {
  interface Window {
    __DOCUMENT_READER_AUTH__: unknown;
    __DOCUMENT_READER_API__: Record<string, Record<PropertyKey, (...args: any[]) => unknown>>;
  }
}

after(async () => {
  await cleanupReader();
  await vite.close();
  dom.window.close();
});

afterEach(cleanupReader);

test("DocumentReader keeps one toolbar after asynchronous relations and document rerenders", async (context) => {
  const errors: string[] = [];
  context.mock.method(console, "error", (...args: unknown[]) =>
    errors.push(args.map(String).join(" ")),
  );
  const relations = deferred<DocumentRelation[]>();
  await renderReader({ relations: relations.promise });
  await act(async () => relations.resolve([]));
  await act(async () => {
    mountedRoot?.render(
      React.createElement(DocumentReader, {
        doc: { ...currentDocument, updated_at: "2026-09-08T06:00:00.000Z" },
      }),
    );
  });
  await act(async () => {
    mountedRoot?.render(
      React.createElement(DocumentReader, {
        doc: { ...currentDocument, id: "document-2", title: "Second synthetic document" },
      }),
    );
  });

  assert.equal(
    document.querySelectorAll('[aria-label="文档设置"]').length,
    1,
    "asynchronous updates and switching documents must not leave orphaned toolbars",
  );
  assert.deepEqual(
    errors.filter((error) => error.includes("same key")),
    [],
  );
});

test("DocumentReader renders loading, error, empty, and ready evidence states", async () => {
  const pendingVersions = deferred<DocumentVersion[]>();
  const pendingArtifacts = deferred<ParseArtifact[]>();
  void pendingVersions.promise.catch(() => undefined);
  await renderReader({ versions: pendingVersions.promise, artifacts: pendingArtifacts.promise });
  assert.ok(editButton());
  assert.match(pageText(), /读取真实版本记录/);
  assert.match(pageText(), /读取真实 ParseArtifact/);
  await act(async () => {
    pendingVersions.reject(new Error("version unavailable"));
    pendingArtifacts.resolve([]);
  });
  await waitFor(() => {
    assert.match(pageText(), /版本记录读取失败：version unavailable/);
    assert.match(pageText(), /尚无解析产物/);
  });
  await cleanupReader();

  await renderReader({
    versions: Promise.resolve([historicalVersion]),
    artifacts: Promise.resolve([parseArtifact, forwardCompatibleArtifact]),
  });
  await waitFor(() => {
    assert.match(pageText(), /Before edits/);
    assert.match(pageText(), /markitdown 0\.1\.4/);
    assert.match(pageText(), /completed/);
    assert.match(pageText(), /processing/);
  });
  await cleanupReader();
});

test("DocumentReader blocks restore for viewers, locked documents, and source-read-only documents", async () => {
  let confirmCount = 0;
  let restoreCount = 0;
  let sourceReadOnlyEditVisible = false;
  dom.window.confirm = () => {
    confirmCount += 1;
    return true;
  };
  const restoreVersion = async () => {
    restoreCount += 1;
    return currentDocument;
  };

  const cases = [
    { doc: currentDocument, canWrite: false, message: "只读权限" },
    {
      doc: { ...currentDocument, tags: { locked: true } },
      canWrite: true,
      message: "解锁后可恢复",
    },
    {
      doc: { ...currentDocument, tags: { source_read_only: true } },
      canWrite: true,
      message: "本地只读数据源；请修改源文件后重新同步",
    },
  ];

  for (const item of cases) {
    await renderReader({
      doc: item.doc,
      canWrite: item.canWrite,
      versions: Promise.resolve([historicalVersion]),
      restoreVersion,
    });
    await waitFor(() => assert.match(pageText(), new RegExp(item.message)));
    assert.equal(restoreButton(), undefined);
    if (item.doc.tags?.source_read_only) {
      sourceReadOnlyEditVisible = Boolean(editButton());
    }
    await cleanupReader();
  }
  assert.equal(confirmCount, 0);
  assert.equal(restoreCount, 0);
  assert.equal(sourceReadOnlyEditVisible, false);
});

test("DocumentReader closes an active editor immediately when the document becomes source-read-only", async () => {
  await renderReader();
  const edit = editButton();
  assert.ok(edit);
  await act(async () => edit.click());
  assert.ok(saveButton());

  await act(async () => {
    mountedRoot?.render(
      React.createElement(DocumentReader, {
        doc: { ...currentDocument, tags: { source_read_only: true } },
      }),
    );
  });

  assert.equal(saveButton(), undefined);
});

test("DocumentReader confirmation cancel prevents restore", async () => {
  let restoreCount = 0;
  dom.window.confirm = () => false;
  await renderReader({
    versions: Promise.resolve([historicalVersion]),
    restoreVersion: async () => {
      restoreCount += 1;
      return currentDocument;
    },
  });
  await waitFor(() => assert.ok(restoreButton()));
  await act(async () => restoreButton()!.click());
  assert.equal(restoreCount, 0);
  await cleanupReader();
});

test("DocumentReader disables restore while busy and publishes the returned document", async () => {
  const restore = deferred<Document>();
  const published: Document[] = [];
  dom.window.confirm = () => true;
  await renderReader({
    versions: Promise.resolve([historicalVersion]),
    restoreVersion: () => restore.promise,
    onContentUpdate: (document) => published.push(document),
  });
  await waitFor(() => assert.ok(restoreButton()));
  await act(async () => restoreButton()!.click());
  await waitFor(() => {
    assert.equal(restoreButton()?.disabled, true);
    assert.equal(restoreButton()?.textContent?.trim(), "恢复中…");
  });

  const restored = { ...currentDocument, content: "Restored content", version: 5 };
  restore.resolve(restored);
  await waitFor(() => assert.deepEqual(published, [restored]));
  await cleanupReader();
});

test("DocumentReader lets the uploader configure private access and publishes the saved ACL", async () => {
  const calls: unknown[][] = [];
  const updated: Document = {
    ...currentDocument,
    visibility: "private",
    allowed_user_ids: ["user-2"],
  };
  await renderReader({
    updateDocument: async (...args) => {
      calls.push(args);
      return updated;
    },
  });

  await waitFor(() => assert.ok(document.querySelector('[aria-label="文档访问范围"]')));
  const visibility = document.querySelector<HTMLSelectElement>('[aria-label="文档访问范围"]')!;
  await act(async () => {
    visibility.value = "private";
    visibility.dispatchEvent(new Event("change", { bubbles: true }));
  });
  await waitFor(() => assert.ok(document.querySelector('[aria-label="授权 Alice"]')));
  const alice = document.querySelector<HTMLInputElement>('[aria-label="授权 Alice"]')!;
  await act(async () => alice.click());
  const save = [...document.querySelectorAll<HTMLButtonElement>("button")].find(
    (button) => button.textContent?.trim() === "保存访问权限",
  );
  assert.ok(save);
  await act(async () => save.click());

  assert.deepEqual(calls, [
    ["organization-1", "document-1", { visibility: "private", allowed_user_ids: ["user-2"] }],
  ]);
  await cleanupReader();
});
