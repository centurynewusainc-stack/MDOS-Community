import { useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  FolderPlus,
  HardDrive,
  Loader2,
  Pause,
  Play,
  RefreshCw,
  ShieldCheck,
  Trash2,
} from "lucide-react";

import type { DataSource, IngestionJob, SourceFile } from "@/lib/api/client";
import {
  currentSourceFailureCount,
  ingestionJobPresentation,
  localSourceControls,
  localSourcePresentation,
  type LocalSourceCapability,
} from "@/lib/local-source-capability";
import { cn } from "@/lib/utils";
import {
  desktopLocalSourceCommands,
  nextLocalSourceCheck,
  type DesktopLocalSourceCommands,
  type FolderPreview,
  type FolderSelection,
  type RevokePreview,
} from "./DesktopLocalSourcePanel.logic";

type Props = {
  capability: LocalSourceCapability;
  sources: DataSource[];
  files: Record<string, SourceFile[]>;
  jobs: Record<string, IngestionJob>;
  busySourceId: string | null;
  trace?: { label: string; value: string; tone: "neutral" | "success" | "warning" | "danger" }[];
  commands?: DesktopLocalSourceCommands;
  onSync: (source: DataSource) => Promise<void> | void;
  onRefresh: () => Promise<void> | void;
};

type RetentionMode = "keep_imported" | "delete_imported";

export function DesktopLocalSourcePanel({
  capability,
  sources,
  files,
  jobs,
  busySourceId,
  trace = [],
  commands = desktopLocalSourceCommands,
  onSync,
  onRefresh,
}: Props) {
  const controls = localSourceControls(capability);
  const presentation = localSourcePresentation(capability);
  const [selection, setSelection] = useState<FolderSelection | null>(null);
  const [preview, setPreview] = useState<FolderPreview | null>(null);
  const [policy, setPolicy] = useState<"local_only" | "allow_cloud">("local_only");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [revokePreview, setRevokePreview] = useState<RevokePreview | null>(null);

  const selectFolder = async () => {
    setBusy(true);
    setError("");
    try {
      const selected = await commands.select();
      if (!selected) return;
      setSelection(selected);
      setPreview(await commands.preview(selected.selectionId, [], []));
    } catch {
      setError("无法预览该文件夹。请检查本地运行环境后重试。");
    } finally {
      setBusy(false);
    }
  };

  const registerFolder = async () => {
    if (!selection || !preview) return;
    if (
      policy === "allow_cloud" &&
      !window.confirm("允许此目录的内容发送到已验证的 MDOS 云端 AI？目录授权本身不会开通套餐。")
    ) {
      return;
    }
    setBusy(true);
    setError("");
    try {
      await commands.register(selection.selectionId, selection.name, [], [], policy);
      setSelection(null);
      setPreview(null);
      setPolicy("local_only");
      await onRefresh();
    } catch {
      setError("建立索引失败；文件夹授权尚未提交，可以重试。");
    } finally {
      setBusy(false);
    }
  };

  const setEnabled = async (source: DataSource, enabled: boolean) => {
    setBusy(true);
    setError("");
    try {
      await commands.setEnabled(source.id, enabled);
      await onRefresh();
    } catch {
      setError(enabled ? "恢复索引失败，请重试。" : "暂停索引失败，请重试。");
    } finally {
      setBusy(false);
    }
  };

  const prepareRevoke = async (sourceId: string, retentionMode: RetentionMode) => {
    setBusy(true);
    setError("");
    try {
      setRevokePreview(await commands.previewRevoke(sourceId, retentionMode));
    } catch {
      setError("当前无法撤销该文档源；如果正在扫描，请等待扫描结束。");
    } finally {
      setBusy(false);
    }
  };

  const confirmRevoke = async () => {
    if (!revokePreview) return;
    setBusy(true);
    setError("");
    try {
      await commands.revoke(
        revokePreview.sourceId,
        revokePreview.retentionMode,
        revokePreview.confirmationToken,
      );
      setRevokePreview(null);
      await onRefresh();
    } catch {
      setError("撤销未完成；没有删除电脑中的源文件，请刷新后重试。");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="overflow-hidden rounded-lg border border-border bg-background">
      <div className="flex items-start gap-3 border-b border-border px-4 py-3">
        <HardDrive className="mt-0.5 h-4 w-4 shrink-0 text-gold" />
        <div className="min-w-0 flex-1">
          <div className="text-[13px] font-semibold text-foreground">{presentation.title}</div>
          <p className="mt-1 text-[10.5px] leading-relaxed text-muted-foreground">
            {presentation.detail}
          </p>
        </div>
        {controls.showNativeFolderPicker && (
          <button
            type="button"
            onClick={() => void selectFolder()}
            disabled={busy}
            className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md bg-primary px-2.5 text-[10.5px] font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
          >
            {busy && !selection ? (
              <Loader2 className="h-3 w-3 animate-spin" />
            ) : (
              <FolderPlus className="h-3 w-3" />
            )}
            添加文件夹
          </button>
        )}
      </div>

      {trace.length > 0 && (
        <div
          className="grid grid-cols-2 border-b border-border sm:grid-cols-4"
          aria-label="电脑文档索引能力状态"
        >
          {trace.map((step) => (
            <div
              key={step.label}
              className="min-w-0 border-r border-border px-3 py-2.5 last:border-r-0"
            >
              <div className="font-mono text-[9px] uppercase tracking-[0.08em] text-muted-foreground">
                {step.label}
              </div>
              <div
                className={cn(
                  "mt-1 truncate text-[10.5px] font-medium",
                  step.tone === "success" && "text-success",
                  step.tone === "warning" && "text-warning",
                  step.tone === "danger" && "text-destructive",
                  step.tone === "neutral" && "text-foreground",
                )}
              >
                {step.value}
              </div>
            </div>
          ))}
        </div>
      )}

      {error && (
        <div className="flex items-start gap-2 border-b border-border bg-destructive/5 px-4 py-2.5 text-[10.5px] text-destructive">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" /> {error}
        </div>
      )}

      {selection && preview && (
        <div className="space-y-3 border-b border-border bg-gold/5 px-4 py-3">
          <div className="flex items-start justify-between gap-3">
            <div>
              <div className="text-[12px] font-medium text-foreground">{selection.name}</div>
              <div className="mt-0.5 text-[10px] text-muted-foreground">
                {selection.displayPath}
              </div>
            </div>
            <button
              type="button"
              onClick={() => {
                setSelection(null);
                setPreview(null);
              }}
              className="text-[10px] text-muted-foreground hover:text-foreground"
            >
              取消
            </button>
          </div>
          <div className="grid grid-cols-3 gap-2 text-[10px] sm:grid-cols-6">
            <PreviewMetric label="新增" value={preview.newCount} />
            <PreviewMetric label="变化" value={preview.changedCount} />
            <PreviewMetric label="未变化" value={preview.unchangedCount} />
            <PreviewMetric label="移动" value={preview.movedCount} />
            <PreviewMetric label="缺失" value={preview.missingCount} />
            <PreviewMetric label="警告" value={preview.warningCount} />
          </div>
          {(preview.incomplete || preview.limitReached || preview.traversalLimitReached) && (
            <div className="flex items-center gap-1.5 text-[10px] text-warning">
              <AlertTriangle className="h-3 w-3" /> 预览不完整；请缩小目录或排除无关内容后再确认。
            </div>
          )}
          <p className="text-[10px] leading-relaxed text-muted-foreground">
            支持 {preview.supportedExtensions.join("、")}；扫描件 PDF 与 OCR
            不在当前版本承诺范围内。
          </p>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <label className="inline-flex items-center gap-2 text-[10px] text-muted-foreground">
              内容策略
              <select
                value={policy}
                onChange={(event) =>
                  setPolicy(event.target.value === "allow_cloud" ? "allow_cloud" : "local_only")
                }
                className="h-8 rounded-md border border-border bg-background px-2 text-[10px] text-foreground"
              >
                <option value="local_only">永不外发</option>
                <option value="allow_cloud">允许已验证的 MDOS 云端 AI</option>
              </select>
            </label>
            <button
              type="button"
              onClick={() => void registerFolder()}
              disabled={busy || preview.incomplete}
              className="inline-flex h-8 items-center gap-1.5 rounded-md bg-primary px-3 text-[10.5px] font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
            >
              {busy ? (
                <Loader2 className="h-3 w-3 animate-spin" />
              ) : (
                <ShieldCheck className="h-3 w-3" />
              )}
              确认并建立索引
            </button>
          </div>
        </div>
      )}

      <div className="divide-y divide-border">
        {sources.length === 0 ? (
          <div className="px-4 py-3 text-[10.5px] leading-relaxed text-muted-foreground">
            {controls.showNativeFolderPicker
              ? "尚未添加文件夹。选择后会先显示预览，确认前不会写入索引。"
              : "当前网页不会读取电脑路径；请使用 MDOS 本地下载版添加文件夹。"}
          </div>
        ) : (
          sources.map((source) => {
            const sourceFiles = files[source.id] ?? [];
            const failed = currentSourceFailureCount(sourceFiles);
            const job = jobs[source.id];
            const jobState = job ? ingestionJobPresentation(job.status) : null;
            const nextCheck = nextLocalSourceCheck(
              source.last_scan_at,
              source.sync_interval_minutes || 1,
            );
            return (
              <div key={source.id} className="px-4 py-3">
                <div className="flex items-start gap-3">
                  <HardDrive className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="truncate text-[11.5px] font-medium text-foreground">
                        {source.name}
                      </span>
                      <span
                        className={cn(
                          "rounded border px-1.5 py-0.5 text-[9px]",
                          source.enabled
                            ? "border-success/30 bg-success/10 text-success"
                            : "border-border bg-surface text-muted-foreground",
                        )}
                      >
                        {source.enabled ? "运行中" : "已暂停"}
                      </span>
                      <span className="rounded border border-gold/30 bg-gold/10 px-1.5 py-0.5 text-[9px] text-gold">
                        永不外发
                      </span>
                      {jobState && (
                        <span className="text-[9px] text-muted-foreground">{jobState.label}</span>
                      )}
                    </div>
                    <div className="mt-1 text-[9.5px] text-muted-foreground">
                      文件 {sourceFiles.length} · 失败 {failed}
                      {source.last_scan_at &&
                        ` · 上次 ${new Date(source.last_scan_at).toLocaleString()}`}
                      {nextCheck && ` · 下次 ${new Date(nextCheck).toLocaleString()}`}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    <button
                      type="button"
                      title="立即扫描"
                      onClick={() => void onSync(source)}
                      disabled={
                        !source.enabled || busySourceId === source.id || Boolean(jobState?.active)
                      }
                      className="rounded-md p-1.5 text-muted-foreground hover:bg-gold/10 hover:text-gold disabled:opacity-40"
                    >
                      {busySourceId === source.id || jobState?.active ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <RefreshCw className="h-3.5 w-3.5" />
                      )}
                    </button>
                    <button
                      type="button"
                      title={source.enabled ? "暂停" : "恢复"}
                      onClick={() => void setEnabled(source, !source.enabled)}
                      disabled={busy}
                      className="rounded-md p-1.5 text-muted-foreground hover:bg-gold/10 hover:text-gold disabled:opacity-40"
                    >
                      {source.enabled ? (
                        <Pause className="h-3.5 w-3.5" />
                      ) : (
                        <Play className="h-3.5 w-3.5" />
                      )}
                    </button>
                    <button
                      type="button"
                      title="撤销文档源"
                      onClick={() => void prepareRevoke(source.id, "keep_imported")}
                      disabled={busy || Boolean(jobState?.active)}
                      className="rounded-md p-1.5 text-muted-foreground hover:bg-destructive/10 hover:text-destructive disabled:opacity-40"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              </div>
            );
          })
        )}
      </div>

      {revokePreview && (
        <div className="space-y-3 border-t border-border bg-destructive/5 px-4 py-3">
          <div className="flex items-center gap-2 text-[11px] font-medium text-foreground">
            <AlertTriangle className="h-3.5 w-3.5 text-destructive" /> 确认撤销文档源
          </div>
          <div className="text-[10px] leading-relaxed text-muted-foreground">
            源文件 {revokePreview.sourceFiles} 个不会被删除；可安全软删除知识{" "}
            {revokePreview.eligibleDocuments}
            个，必须保留 {revokePreview.retainedDocuments} 个。
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => void prepareRevoke(revokePreview.sourceId, "keep_imported")}
              className="rounded-md border border-border bg-background px-2.5 py-1.5 text-[10px] text-foreground"
            >
              保留已导入知识
            </button>
            <button
              type="button"
              onClick={() => void prepareRevoke(revokePreview.sourceId, "delete_imported")}
              className="rounded-md border border-border bg-background px-2.5 py-1.5 text-[10px] text-foreground"
            >
              软删除可安全删除的知识
            </button>
            <button
              type="button"
              onClick={() => void confirmRevoke()}
              disabled={busy}
              className="rounded-md bg-destructive px-2.5 py-1.5 text-[10px] font-medium text-destructive-foreground disabled:opacity-50"
            >
              确认撤销
            </button>
            <button
              type="button"
              onClick={() => setRevokePreview(null)}
              className="px-2 py-1.5 text-[10px] text-muted-foreground"
            >
              取消
            </button>
          </div>
          <div className="flex items-center gap-1.5 text-[9.5px] text-muted-foreground">
            <CheckCircle2 className="h-3 w-3" /> 两种方式都不会删除电脑中的原文件。
          </div>
        </div>
      )}
    </section>
  );
}

function PreviewMetric({ label, value }: { label: string; value: number }) {
  return (
    <div className="rounded-md border border-border bg-background px-2 py-1.5">
      <div className="text-muted-foreground">{label}</div>
      <div className="mt-0.5 font-mono font-semibold text-foreground">{value}</div>
    </div>
  );
}
