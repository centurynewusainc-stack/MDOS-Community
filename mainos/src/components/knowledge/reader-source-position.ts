type SourceNode = {
  type: string;
  properties?: Record<string, unknown>;
  position?: { start: { line: number }; end: { line: number } };
  children?: SourceNode[];
};

/** Keep Markdown source coordinates on rendered blocks for evidence navigation. */
export function readerSourceLines() {
  return (tree: SourceNode) => {
    const visit = (node: SourceNode) => {
      if (node.type === "element" && node.position) {
        node.properties = {
          ...node.properties,
          "data-source-line": node.position.start.line,
          "data-source-line-end": node.position.end.line,
        };
      }
      node.children?.forEach(visit);
    };
    visit(tree);
  };
}

export function findReaderSourceTarget(root: HTMLElement, position: string): HTMLElement | null {
  const target = position.trim().replace(/^#+\s*/, "");
  if (!target) return null;
  const line = /^(?:L|line:)(\d+)(?:\s*[-–]\s*L?\d+)?$/i.exec(target);
  if (line) {
    const wanted = Number(line[1]);
    return (
      Array.from(root.querySelectorAll<HTMLElement>("[data-source-line]"))
        .filter(
          (element) =>
            Number(element.dataset.sourceLine) <= wanted &&
            Number(element.dataset.sourceLineEnd) >= wanted,
        )
        .sort(
          (a, b) =>
            Number(a.dataset.sourceLineEnd) -
            Number(a.dataset.sourceLine) -
            (Number(b.dataset.sourceLineEnd) - Number(b.dataset.sourceLine)),
        )[0] ?? null
    );
  }
  const headings = Array.from(root.querySelectorAll<HTMLElement>("h1,h2,h3,h4,h5,h6"));
  const indexedHeading = /^heading-(\d+)$/.exec(target);
  if (indexedHeading) return headings[Number(indexedHeading[1])] ?? null;
  const normalize = (text: string) => text.replace(/\s+/g, " ").trim();
  return (
    headings.find(
      (element) =>
        element.dataset.hid === target ||
        element.id === target ||
        normalize(element.textContent || "") === normalize(target),
    ) ??
    Array.from(root.querySelectorAll<HTMLElement>("p,li,blockquote,pre,td")).find((element) =>
      normalize(element.textContent || "").includes(normalize(target)),
    ) ??
    null
  );
}
