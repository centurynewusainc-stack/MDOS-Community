import { useEffect, useState } from "react";
import { Loader2, CheckCircle2, AlertCircle } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import type { OrganizeActivity, OrganizeProgress, OrganizeStats } from "@/lib/organize-stream";

const stages: Record<string, string> = {
  loading: "读取文档",
  classifying: "自动分类与标签",
  titles: "优化标题",
  matching: "比对相似内容",
  merging: "生成合并建议",
};
const outcomes: Record<string, string> = {
  classified: "已自动分类",
  review: "需要复核",
  skipped: "已跳过",
  stale: "内容变化，待重试",
  failed: "处理失败",
};
const steps: Record<string, string> = {
  checking: "检查文档与现有分类",
  model: "等待模型分类结果",
  done: "本篇处理结束",
  started: "开始处理",
  queued: "排队等待",
  waiting_model: "等待模型返回",
  calling_model: "请求模型",
  model_started: "请求模型",
  model_completed: "模型已返回",
  classifying: "分类与标签",
  saving: "保存分类结果",
  completed: "本步骤结束",
  failed: "本步骤失败",
  skipped: "跳过本步骤",
  loading: "读取文档",
  preparing: "准备输入",
  matching: "比对相似内容",
  reviewing: "复核结果",
};
const failureReasons: Record<string, string> = {
  model_timeout: "模型响应超时",
  model_unavailable: "模型服务不可用",
  invalid_response: "模型结果格式不符合要求",
  document_timeout: "单篇处理超过时间上限",
  index_pending: "分类已保存，索引仍待更新",
  policy_blocked: "策略拒绝：当前文档不允许使用该模型处理",
};

function eventDetails(event: OrganizeProgress) {
  const details = event.details;
  return [
    details?.category && `分类：${details.category}`,
    details?.labels?.length && `标签：${details.labels.join("、")}`,
    details?.folder_name && `目录：${details.folder_name}`,
    details?.reason && `结果说明：${details.reason}`,
    details?.error_code && `状态原因：${failureReasons[details.error_code] ?? details.error_code}`,
  ]
    .filter(Boolean)
    .join(" · ");
}

export function OrganizeProgressDialog({
  open,
  running,
  progress,
  activity,
  stats,
  error,
  startedAt,
  hasSuggestions,
  onStop,
  onClose,
  onReview,
}: {
  open: boolean;
  running: boolean;
  progress: OrganizeProgress | null;
  activity: OrganizeActivity;
  stats: OrganizeStats;
  error: string | null;
  startedAt: number;
  hasSuggestions: boolean;
  onStop: () => void;
  onClose: () => void;
  onReview: () => void;
}) {
  const [now, setNow] = useState(Date.now());
  const [stopping, setStopping] = useState(false);
  useEffect(() => setStopping(false), [open, startedAt]);
  useEffect(() => {
    if (!open) return;
    setNow(Date.now());
    if (!running) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [open, running, startedAt]);
  const seconds = Math.max(0, Math.floor((now - startedAt) / 1000));
  const total = progress?.total ?? 0;
  const completed = progress?.completed ?? 0;
  const idleSeconds = Math.max(0, Math.floor((now - activity.lastBusinessAt) / 1000));
  const heartbeatSeconds =
    activity.lastHeartbeatAt === null
      ? null
      : Math.max(0, Math.floor((now - activity.lastHeartbeatAt) / 1000));
  return (
    <Dialog
      open={open}
      onOpenChange={(value) => {
        if (!value && !running) onClose();
      }}
    >
      <DialogContent
        className="max-h-[88vh] max-w-2xl overflow-y-auto"
        onEscapeKeyDown={(e) => {
          if (running) e.preventDefault();
        }}
        onPointerDownOutside={(e) => {
          if (running) e.preventDefault();
        }}
      >
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            {running ? (
              <Loader2 className="h-4 w-4 animate-spin text-primary" />
            ) : error ? (
              <AlertCircle className="h-4 w-4 text-destructive" />
            ) : (
              <CheckCircle2 className="h-4 w-4 text-success" />
            )}
            {running ? "AI 正在整理知识库" : error ? "整理未完成" : "本轮整理完成"}
          </DialogTitle>
          <DialogDescription>
            分类与标签自动保存；标题和正文合并仍需你确认。关闭页面会停止后续处理。
          </DialogDescription>
        </DialogHeader>
        <div className="flex items-center justify-between text-sm">
          <span className="font-medium">{stages[progress?.stage ?? "loading"] ?? "整理中"}</span>
          <span className="text-xs tabular-nums text-muted-foreground">
            已耗时 {Math.floor(seconds / 60)} 分 {seconds % 60} 秒
          </span>
        </div>
        {total > 0 && (
          <div className="space-y-1.5">
            <div className="flex justify-between text-xs text-muted-foreground">
              <span>当前阶段进度（不是整体完成百分比）</span>
              <span>
                {completed} / {total}
              </span>
            </div>
            <progress
              aria-label="当前整理阶段进度"
              max={total}
              value={completed}
              className="h-2 w-full accent-primary"
            />
          </div>
        )}
        <p role="status" aria-live="polite" className="text-sm text-muted-foreground">
          {error || progress?.message || "连接整理服务…"}
        </p>
        {running && (
          <div className="space-y-1 rounded-lg border border-border bg-surface/50 px-3 py-2 text-xs text-muted-foreground">
            <p>
              开始于 {new Date(startedAt).toLocaleTimeString()} · 当前步骤：
              {steps[progress?.step ?? ""] ?? stages[progress?.stage ?? "loading"] ?? "处理中"} ·
              本步骤已等待 {idleSeconds} 秒
            </p>
            <p>
              {heartbeatSeconds === null
                ? "尚未收到服务心跳"
                : heartbeatSeconds <= 30
                  ? `服务连接存活 · 最近心跳 ${heartbeatSeconds} 秒前（不代表业务完成）`
                  : `最近心跳 ${heartbeatSeconds} 秒前，正在等待服务响应`}
            </p>
            {idleSeconds >= 30 && (
              <p className="text-amber-700 dark:text-amber-300">
                已 {idleSeconds} 秒无业务进展，仍在等待当前操作；未确认完成，可停止后续整理。
              </p>
            )}
          </div>
        )}
        {progress?.outcome && (
          <p className="text-xs text-primary">{outcomes[progress.outcome] ?? progress.outcome}</p>
        )}
        {!!progress?.documents?.length && (
          <div className="rounded-lg border border-border bg-surface/50 p-3">
            <p className="mb-2 text-xs font-medium">
              {progress.documents.length > 1 ? "当前批次文档" : "当前文档"}
            </p>
            <ul className="max-h-40 space-y-1 overflow-y-auto text-xs text-muted-foreground">
              {progress.documents.map((doc) => (
                <li key={doc.id} className="break-words">
                  {doc.title}
                </li>
              ))}
            </ul>
          </div>
        )}
        {activity.history.length > 0 && (
          <section aria-label="本轮逐文档处理记录" className="rounded-lg border border-border p-3">
            <h3 className="text-xs font-medium">
              本轮逐文档记录 · 最新优先 · 保留最近 2000 条实际事件
            </h3>
            <p className="mt-1 text-[11px] text-muted-foreground">
              共收到 {activity.historyCount} 条文档事件
              {activity.historyCount > 2000
                ? `，更早的 ${activity.historyCount - 2000} 条已不在此显示`
                : ""}
              ；记录包含操作步骤及处理结果。
            </p>
            <ol className="mt-2 max-h-60 space-y-2 overflow-y-auto">
              {[...activity.history].reverse().map((entry) => (
                <li key={entry.sequence} className="rounded-md bg-surface/50 p-2 text-xs">
                  <div className="flex items-start justify-between gap-2">
                    <strong className="break-words font-medium">{entry.document.title}</strong>
                    <span className="shrink-0 text-muted-foreground">
                      {new Date(entry.receivedAt).toLocaleTimeString()}
                    </span>
                  </div>
                  <p className="mt-1 text-muted-foreground">
                    开始 {new Date(entry.startedAt).toLocaleTimeString()} ·{" "}
                    {steps[entry.event.step ?? ""] ?? stages[entry.event.stage ?? ""] ?? "处理状态"}{" "}
                    ·{" "}
                    {entry.event.outcome
                      ? (outcomes[entry.event.outcome] ?? "已返回处理结果")
                      : entry.event.step === "done" || entry.event.step === "completed"
                        ? "本步骤完成"
                        : "进行中，尚无结果"}
                    {typeof entry.event.elapsed_seconds === "number" &&
                    Number.isFinite(entry.event.elapsed_seconds) &&
                    entry.event.elapsed_seconds >= 0
                      ? ` · 服务报告耗时 ${Math.round(entry.event.elapsed_seconds)} 秒`
                      : ""}
                  </p>
                  {entry.event.message && <p className="mt-1 break-words">{entry.event.message}</p>}
                  {eventDetails(entry.event) && (
                    <p className="mt-1 break-words text-muted-foreground">
                      {eventDetails(entry.event)}
                    </p>
                  )}
                </li>
              ))}
            </ol>
          </section>
        )}
        <div className="grid grid-cols-3 gap-2 rounded-lg border border-border p-3 text-xs">
          {Object.entries(outcomes).map(([key, label]) => (
            <div key={key}>
              <span className="text-muted-foreground">{label}</span>
              <strong className="ml-2 tabular-nums">{stats[key] ?? 0}</strong>
            </div>
          ))}
        </div>
        {running && (
          <p className="text-xs leading-5 text-muted-foreground">
            进度仅统计已返回的处理结果，等待和心跳不会增加完成数。停止后已完成的分类保留，正在计算的结果不会继续应用。
          </p>
        )}
        <div className="flex justify-end gap-2">
          {running ? (
            <Button
              variant="outline"
              disabled={stopping}
              onClick={() => {
                setStopping(true);
                onStop();
              }}
            >
              {stopping ? "正在停止…" : "停止后续整理"}
            </Button>
          ) : (
            <>
              <Button variant="outline" onClick={onClose}>
                关闭
              </Button>
              {hasSuggestions && <Button onClick={onReview}>查看标题与合并建议</Button>}
            </>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
