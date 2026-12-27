import assert from "node:assert/strict";
import test from "node:test";
import { chatAPI } from "./client.ts";

test("durable research routes preserve owner tenant and separate reads from model execution", async () => {
  const originalFetch = globalThis.fetch;
  const requests: Array<{ method: string; path: string; org: string | null; body: unknown }> = [];
  globalThis.fetch = async (url, options) => {
    const parsed = new URL(String(url));
    requests.push({
      method: options!.method!,
      path: parsed.pathname,
      org: parsed.searchParams.get("org_id"),
      body: options?.body ? JSON.parse(String(options.body)) : null,
    });
    return new Response(JSON.stringify({ id: "job-1" }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  };
  const body = {
    request_id: "request-1",
    message: "Source-backed question",
    project_id: "project-1",
  };
  try {
    await chatAPI.startResearch("org-1", body);
    await chatAPI.researchJobs("org-1");
    await chatAPI.researchJob("org-1", "job-1");
    await chatAPI.runResearch("org-1", "job-1");
  } finally {
    globalThis.fetch = originalFetch;
  }
  assert.deepEqual(requests, [
    { method: "POST", path: "/api/v1/chat/research", org: "org-1", body },
    { method: "GET", path: "/api/v1/chat/research", org: "org-1", body: null },
    { method: "GET", path: "/api/v1/chat/research/job-1", org: "org-1", body: null },
    { method: "POST", path: "/api/v1/chat/research/job-1/run", org: "org-1", body: null },
  ]);
});
