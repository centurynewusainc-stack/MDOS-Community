import type {
  DocumentProcessingState,
  DocumentProcessingStatus,
  UploadResult,
} from "../../lib/api/client.ts";

export type UploadStage = "uploading" | "upload_failed" | DocumentProcessingStatus;

export type UploadQueueItem = {
  key: string;
  fileName: string;
  documentId: string | null;
  stage: UploadStage;
  canonicalSaved: boolean;
  retryable: boolean;
  errorCode: string | null;
};

export function activeDocumentAfterProcessing<T extends { id: string }>(
  documents: T[],
  documentId: string,
  activeDocumentId: string,
): T | null {
  if (activeDocumentId !== documentId) return null;
  return documents.find((document) => document.id === documentId) ?? null;
}

export function startUploadItem(fileName: string): UploadQueueItem {
  return {
    key: `${fileName}:${Date.now()}`,
    fileName,
    documentId: null,
    stage: "uploading",
    canonicalSaved: false,
    retryable: false,
    errorCode: null,
  };
}

export function presentUploadResult(fileName: string, result: UploadResult): UploadQueueItem {
  const processing: DocumentProcessingState | undefined | null = result.processing;
  return {
    key: `${result.id ?? fileName}:${Date.now()}`,
    fileName,
    documentId: result.id ?? null,
    stage: processing?.status ?? "ready",
    canonicalSaved: Boolean(result.id),
    retryable: processing?.retryable ?? false,
    errorCode: processing?.error_code ?? null,
  };
}

export function updateUploadProcessing(
  item: UploadQueueItem,
  processing: DocumentProcessingState,
): UploadQueueItem {
  return {
    ...item,
    stage: processing.status,
    retryable: processing.retryable,
    errorCode: processing.error_code,
  };
}

export function failUploadItem(item: UploadQueueItem, errorCode: string): UploadQueueItem {
  if (item.canonicalSaved) return item;
  return {
    ...item,
    stage: "upload_failed",
    retryable: false,
    errorCode,
  };
}
