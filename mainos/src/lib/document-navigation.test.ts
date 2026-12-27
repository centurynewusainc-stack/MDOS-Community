import assert from "node:assert/strict";
import test from "node:test";
import {
  documentNavigation,
  parseKnowledgeTarget,
  validateKnowledgeSearch,
} from "./document-navigation.ts";

test("source navigation preserves the document identifier and optional original position", () => {
  assert.deepEqual(documentNavigation("source/a b", "L17"), {
    to: "/knowledge",
    search: { document: "source/a b", position: "L17" },
  });
  assert.deepEqual(documentNavigation("doc-1"), {
    to: "/knowledge",
    search: { document: "doc-1" },
  });
});

test("notification targets retain decoded IDs and positions without accepting external or sibling routes", () => {
  assert.deepEqual(parseKnowledgeTarget("/knowledge?document=source%2Fa%20b&position=L17"), {
    document: "source/a b",
    position: "L17",
  });
  for (const target of [
    "/knowledge-untrusted?document=doc",
    "https://outside.example/knowledge?document=doc",
    "//outside.example/knowledge?document=doc",
    "/knowledge/other",
  ]) {
    assert.equal(parseKnowledgeTarget(target), null);
  }
});

test("an explicit invalid document never becomes an implicit knowledge homepage request", () => {
  assert.deepEqual(validateKnowledgeSearch({}), {});
  assert.deepEqual(validateKnowledgeSearch({ document: "", position: " " }), { document: "" });
  assert.deepEqual(validateKnowledgeSearch({ document: null }), { document: "" });
  assert.deepEqual(validateKnowledgeSearch({ document: ["one", "two"] }), { document: "" });
  assert.deepEqual(parseKnowledgeTarget("/knowledge?document="), { document: "" });
});
