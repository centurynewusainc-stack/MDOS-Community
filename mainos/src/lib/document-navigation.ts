export interface KnowledgeSearch {
  document?: string;
  position?: string;
}

/** Keep an explicit invalid/empty ID explicit: it must never select an unrelated document. */
export function validateKnowledgeSearch(search: Record<string, unknown>): KnowledgeSearch {
  const result: KnowledgeSearch = {};
  if (search.document !== undefined) {
    result.document = typeof search.document === "string" ? search.document : "";
  }
  if (typeof search.position === "string" && search.position.trim()) {
    result.position = search.position;
  }
  return result;
}

export function documentNavigation(document: string, position?: string) {
  return { to: "/knowledge" as const, search: validateKnowledgeSearch({ document, position }) };
}

/** Only internal, exact knowledge routes are accepted; IDs and source positions survive. */
export function parseKnowledgeTarget(target: string): KnowledgeSearch | null {
  if (!/^\/knowledge(?:[?#]|$)/.test(target)) return null;
  const url = new URL(target, "https://mdos.invalid");
  return validateKnowledgeSearch(Object.fromEntries(url.searchParams));
}
