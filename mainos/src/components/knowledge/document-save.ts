import type { DocumentVisibility } from "../../lib/api/client.ts";
import type { DocumentDraft } from "./document-draft.ts";

export type CreateDocumentPayload = {
  title: string;
  content: string;
  folder_id?: string;
  file_type: "md";
  tags: { labels: string[]; confirmed: true };
  visibility: DocumentVisibility;
  allowed_user_ids: string[];
};

export async function saveUnsavedDocumentDraft<DocumentValue>({
  draft,
  create,
  onSaved,
}: {
  draft: DocumentDraft;
  create: (payload: CreateDocumentPayload) => Promise<DocumentValue>;
  onSaved: (document: DocumentValue) => void;
}): Promise<DocumentValue> {
  if (draft.persistedId !== null) {
    throw new Error("Only unsaved drafts may use the create path");
  }
  const document = await create({
    title: draft.title.trim(),
    content: draft.content,
    folder_id: draft.folderId || undefined,
    file_type: "md",
    tags: {
      labels: [...new Set(draft.tags.map((tag) => tag.trim()).filter(Boolean))],
      confirmed: true,
    },
    visibility: draft.visibility,
    allowed_user_ids: draft.allowedUserIds,
  });
  onSaved(document);
  return document;
}
