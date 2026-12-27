import type { DocumentVisibility } from "../../lib/api/client.ts";

export type DocumentDraft = {
  persistedId: string | null;
  mode: "editing";
  title: string;
  content: string;
  folderId: string;
  tags: string[];
  visibility: DocumentVisibility;
  allowedUserIds: string[];
};

export function openNewDocumentDraft(folderId = ""): DocumentDraft {
  return {
    persistedId: null,
    mode: "editing",
    title: "",
    content: "",
    folderId,
    tags: [],
    visibility: "organization",
    allowedUserIds: [],
  };
}

export function cancelDocumentDraft(_draft: DocumentDraft): null {
  return null;
}

export function validateDocumentDraft(
  draft: DocumentDraft,
): { valid: true; message: null } | { valid: false; message: string } {
  if (!draft.title.trim()) {
    return { valid: false, message: "请输入文档标题" };
  }
  return { valid: true, message: null };
}
