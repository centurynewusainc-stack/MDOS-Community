import { invokeDesktopCommand } from "@/lib/desktop/runtime";

export type FolderSelection = {
  selectionId: string;
  name: string;
  displayPath: string;
};

export type FolderPreviewItem = {
  relativePath: string;
  historicalPath?: string | null;
  sizeBytes: number;
  status: string;
};

export type FolderPreview = {
  displayPath: string;
  supportedExtensions: string[];
  excludedPatterns?: string[];
  total: number;
  newCount: number;
  changedCount: number;
  unchangedCount: number;
  movedCount: number;
  missingCount: number;
  collisionCount?: number;
  warningCount: number;
  incomplete: boolean;
  limitReached?: boolean;
  traversalLimitReached?: boolean;
  items: FolderPreviewItem[];
};

export type DesktopSourceSummary = {
  id: string;
  name: string;
  displayPath: string;
  enabled?: boolean;
  status?: string;
};

export type RevokePreview = {
  sourceId: string;
  retentionMode: "keep_imported" | "delete_imported";
  sourceFiles: number;
  eligibleDocuments: number;
  retainedDocuments: number;
  retainedUserModified: number;
  retainedMerged: number;
  retainedMultiSource: number;
  retainedEvidenceLinked: number;
  activeJobs: number;
  confirmationToken: string;
  expiresAt: string;
};

export type DesktopLocalSourceCommands = {
  select: () => Promise<FolderSelection | null>;
  preview: (
    selectionId: string,
    includePatterns: string[],
    excludePatterns: string[],
  ) => Promise<FolderPreview>;
  register: (
    selectionId: string,
    name: string,
    includePatterns: string[],
    excludePatterns: string[],
    aiContentPolicy: "local_only" | "allow_cloud",
  ) => Promise<DesktopSourceSummary>;
  setEnabled: (sourceId: string, enabled: boolean) => Promise<DesktopSourceSummary>;
  previewRevoke: (
    sourceId: string,
    retentionMode: "keep_imported" | "delete_imported",
  ) => Promise<RevokePreview>;
  revoke: (
    sourceId: string,
    retentionMode: "keep_imported" | "delete_imported",
    confirmationToken: string,
  ) => Promise<DesktopSourceSummary>;
};

export const desktopLocalSourceCommands: DesktopLocalSourceCommands = {
  select: () => invokeDesktopCommand("select_local_folder"),
  preview: (selectionId, includePatterns, excludePatterns) =>
    invokeDesktopCommand("preview_local_folder", {
      selectionId,
      includePatterns,
      excludePatterns,
    }),
  register: (selectionId, name, includePatterns, excludePatterns, aiContentPolicy) =>
    invokeDesktopCommand("register_local_folder", {
      selectionId,
      name,
      includePatterns,
      excludePatterns,
      aiContentPolicy,
    }),
  setEnabled: (sourceId, enabled) =>
    invokeDesktopCommand("set_local_source_enabled", { sourceId, enabled }),
  previewRevoke: (sourceId, retentionMode) =>
    invokeDesktopCommand("preview_local_source_revoke", { sourceId, retentionMode }),
  revoke: (sourceId, retentionMode, confirmationToken) =>
    invokeDesktopCommand("revoke_local_source", {
      sourceId,
      retentionMode,
      confirmationToken,
    }),
};

export function nextLocalSourceCheck(
  lastScanAt: string | null,
  intervalMinutes: number,
): string | null {
  if (!lastScanAt) return null;
  const timestamp = new Date(lastScanAt).valueOf();
  if (!Number.isFinite(timestamp)) return null;
  return new Date(timestamp + Math.max(intervalMinutes, 1) * 60_000).toISOString();
}
