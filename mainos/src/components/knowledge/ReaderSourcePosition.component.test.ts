/// <reference types="node" />

import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test, { after } from "node:test";
import { fileURLToPath } from "node:url";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ReactMarkdown from "react-markdown";
import { createServer } from "vite";

const { JSDOM } = createRequire(import.meta.url)("jsdom");
const vite = await createServer({
  root: fileURLToPath(new URL("../../..", import.meta.url)),
  configFile: false,
  appType: "custom",
  logLevel: "silent",
  server: { middlewareMode: true, hmr: false, watch: null },
});
after(() => vite.close());

test("reader source links resolve actual rendered heading and line blocks, never an unrelated fallback", async () => {
  const { readerSourceLines, findReaderSourceTarget } = await vite.ssrLoadModule(
    "/src/components/knowledge/reader-source-position.ts",
  );
  const html = renderToStaticMarkup(
    React.createElement(ReactMarkdown, {
      rehypePlugins: [readerSourceLines],
      children:
        "# 项目说明\n\n开头段落。\n\n## 费用\n\n每月费用为十元。\n第二行。\n\n## 结论\n\n请确认。",
    }),
  );
  const dom = new JSDOM(`<main>${html}</main>`);
  const root = dom.window.document.querySelector("main")!;
  try {
    assert.equal(findReaderSourceTarget(root, "费用")?.textContent, "费用");
    assert.equal(findReaderSourceTarget(root, "#费用")?.textContent, "费用");
    assert.equal(findReaderSourceTarget(root, "heading-1")?.textContent, "费用");
    assert.equal(findReaderSourceTarget(root, "L7-L8")?.textContent, "每月费用为十元。\n第二行。");
    assert.equal(findReaderSourceTarget(root, "line:8")?.textContent, "每月费用为十元。\n第二行。");
    assert.equal(findReaderSourceTarget(root, "每月费用为十元。")?.tagName, "P");
    assert.equal(findReaderSourceTarget(root, "不存在的章节"), null);
    assert.equal(findReaderSourceTarget(root, "L999"), null);
    assert.equal(findReaderSourceTarget(root, ""), null);
  } finally {
    dom.window.close();
  }
});
