import { AlertCircle, CheckCircle2, FileText, Loader2, RefreshCw, X } from "lucide-react";

import type { UploadQueueItem } from "./upload-state";

const stageCopy: Record<UploadQueueItem["stage"], string> = {
  uploading: "正在保存原文件",
  upload_failed: "原文件上传失败",
  processing: "正在解析 Markdown",
  ready: "已完成解析和索引",
  parse_failed: "原文件已保存，解析失败",
  index_pending: "正文已保存，等待索引服务恢复",
  index_failed: "正文已保存，索引失败",
};

export function DocumentUploadQueue({
  items,
  onRetry,
  onOpen,
  onDismiss,
}: {
  items: UploadQueueItem[];
  onRetry: (item: UploadQueueItem) => void;
  onOpen: (item: UploadQueueItem) => void;
  onDismiss: (item: UploadQueueItem) => void;
}) {
  if (items.length === 0) return null;
  return (
    <div className="mt-2 space-y-1.5" aria-label="文档上传进度">
      {items.map((item) => {
        const busy = item.stage === "uploading" || item.stage === "processing";
        const warning =
          item.stage === "parse_failed" ||
          item.stage === "index_pending" ||
          item.stage === "index_failed";
        return (
          <div
            key={item.key}
            className="rounded-md border border-border bg-surface px-2.5 py-2 text-[11px]"
          >
            <div className="flex items-start gap-2">
              {busy ? (
                <Loader2 className="mt-0.5 h-3.5 w-3.5 shrink-0 animate-spin text-primary" />
              ) : warning || item.stage === "upload_failed" ? (
                <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warning" />
              ) : (
                <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-success" />
              )}
              <button
                type="button"
                onClick={() => item.documentId && onOpen(item)}
                disabled={!item.documentId}
                className="min-w-0 flex-1 text-left disabled:cursor-default"
              >
                <span className="flex items-center gap-1 truncate font-medium text-foreground">
                  <FileText className="h-3 w-3" /> {item.fileName}
                </span>
                <span className="mt-0.5 block text-muted-foreground">{stageCopy[item.stage]}</span>
              </button>
              {item.retryable && item.documentId ? (
                <button
                  type="button"
                  onClick={() => onRetry(item)}
                  title="重试处理"
                  className="rounded p-1 hover:bg-surface-2"
                >
                  <RefreshCw className="h-3.5 w-3.5" />
                </button>
              ) : null}
              {!busy ? (
                <button
                  type="button"
                  onClick={() => onDismiss(item)}
                  title="关闭"
                  className="rounded p-1 hover:bg-surface-2"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              ) : null}
            </div>
          </div>
        );
      })}
    </div>
  );
}
