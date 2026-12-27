import {
  Brain,
  CalendarDays,
  CheckCircle2,
  FileText,
  GitBranch,
  Mail,
  ShieldAlert,
  Sparkles,
  Zap,
} from "lucide-react";

import type { ContinuityThreadDetail } from "@/lib/api/client";
import { evidencePresentation, formatEvidenceTime } from "@/lib/continuity";
import { cn } from "@/lib/utils";
import { Link } from "@tanstack/react-router";
import { parseKnowledgeTarget } from "@/lib/document-navigation";

const kindMeta = {
  document: { label: "文档", icon: FileText, color: "text-gold", node: "bg-gold" },
  email: { label: "邮件", icon: Mail, color: "text-[#6657A6]", node: "bg-[#6657A6]" },
  calendar: { label: "日历", icon: CalendarDays, color: "text-[#6657A6]", node: "bg-[#6657A6]" },
  memory: { label: "记忆", icon: Brain, color: "text-success", node: "bg-success" },
  action: { label: "行动", icon: Zap, color: "text-success", node: "bg-success" },
  decision: { label: "决策", icon: GitBranch, color: "text-foreground", node: "bg-primary" },
} as const;

export function ContinuityThreadPanel({
  thread,
  onConfirm,
  onReject,
  onLink,
  busy = false,
}: {
  thread: ContinuityThreadDetail;
  onConfirm?: () => void;
  onReject?: () => void;
  onLink?: () => void;
  busy?: boolean;
}) {
  const sorted = [...thread.items].sort((left, right) => {
    const leftTime = left.occurred_at ? new Date(left.occurred_at).getTime() : 0;
    const rightTime = right.occurred_at ? new Date(right.occurred_at).getTime() : 0;
    return leftTime - rightTime;
  });

  return (
    <section
      className="rounded-2xl border border-border bg-card p-5 shadow-card"
      aria-labelledby={`continuity-${thread.id}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <span
              className={cn(
                "rounded-full px-2 py-0.5 text-[10px] font-medium",
                thread.status === "candidate"
                  ? "bg-[#6657A6]/10 text-[#6657A6]"
                  : thread.status === "confirmed"
                    ? "bg-success/10 text-success"
                    : "bg-muted text-muted-foreground",
              )}
            >
              {thread.status === "candidate"
                ? "待你确认"
                : thread.status === "confirmed"
                  ? "已确认"
                  : "已归档"}
            </span>
            <span className="font-mono text-[10px] text-muted-foreground">
              {formatEvidenceTime(thread.updated_at)}
            </span>
          </div>
          <h2
            id={`continuity-${thread.id}`}
            className="mt-2 font-display text-[28px] leading-tight text-foreground"
          >
            {thread.title}
          </h2>
          <p className="mt-1 text-[11px] text-muted-foreground">
            来源只读；关联关系由你确认后才成为连续事项。
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {onLink && (
            <button
              type="button"
              onClick={onLink}
              disabled={busy}
              className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-2 text-[11px] text-foreground focus-visible:ring-focus disabled:opacity-50"
            >
              <Sparkles className="h-3.5 w-3.5 text-[#6657A6]" /> 手动关联
            </button>
          )}
          {thread.status === "candidate" && onReject && (
            <button
              type="button"
              onClick={onReject}
              disabled={busy}
              className="rounded-lg border border-border px-3 py-2 text-[11px] text-muted-foreground focus-visible:ring-focus disabled:opacity-50"
            >
              拒绝候选
            </button>
          )}
          {thread.status === "candidate" && onConfirm && (
            <button
              type="button"
              onClick={onConfirm}
              disabled={busy}
              className="inline-flex items-center gap-1.5 rounded-lg bg-success px-3 py-2 text-[11px] font-medium text-white focus-visible:ring-focus disabled:opacity-50"
            >
              <CheckCircle2 className="h-3.5 w-3.5" /> 确认关联
            </button>
          )}
        </div>
      </div>

      <ol
        data-evidence-spine="chronological"
        className="relative mt-6 space-y-1 before:absolute before:bottom-4 before:left-[17px] before:top-4 before:w-px before:bg-gradient-to-b before:from-gold before:via-[#6657A6] before:to-success"
      >
        {sorted.map((item) => {
          const sourceSearch = item.open_target ? parseKnowledgeTarget(item.open_target) : null;
          const evidence = evidencePresentation(item.evidence_status);
          const meta = kindMeta[item.source_kind as keyof typeof kindMeta] || kindMeta.document;
          const Icon = evidence.available ? meta.icon : ShieldAlert;
          return (
            <li key={item.id} className="relative grid grid-cols-[36px_minmax(0,1fr)] gap-3 py-2">
              <span
                className={cn(
                  "relative z-10 flex h-9 w-9 items-center justify-center rounded-full border-4 border-card text-white",
                  evidence.available ? meta.node : "bg-muted-foreground",
                )}
              >
                <Icon className="h-3.5 w-3.5" aria-hidden="true" />
              </span>
              {evidence.available ? (
                <div className="rounded-xl border border-border bg-background px-4 py-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className={cn("text-[10px] font-semibold", meta.color)}>
                      {meta.label}
                    </span>
                    <time className="font-mono text-[10px] text-muted-foreground">
                      {formatEvidenceTime(item.occurred_at)}
                    </time>
                  </div>
                  {sourceSearch ? (
                    <Link
                      to="/knowledge"
                      search={sourceSearch}
                      className="mt-1.5 block text-[13px] font-medium text-foreground underline decoration-gold/50 underline-offset-4 focus-visible:ring-focus"
                    >
                      {item.document_title || `${meta.label}证据`}
                    </Link>
                  ) : item.open_target ? (
                    <a
                      href={item.open_target}
                      className="mt-1.5 block text-[13px] font-medium text-foreground underline decoration-gold/50 underline-offset-4 focus-visible:ring-focus"
                    >
                      {item.document_title || `${meta.label}证据`}
                    </a>
                  ) : (
                    <p className="mt-1.5 text-[13px] font-medium text-foreground">
                      {item.document_title || `${meta.label}证据`}
                    </p>
                  )}
                </div>
              ) : (
                <div className="rounded-xl border border-border bg-surface-2/40 px-4 py-3">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[10px] font-semibold text-muted-foreground">
                      证据状态
                    </span>
                    <time className="font-mono text-[10px] text-muted-foreground">
                      {formatEvidenceTime(item.occurred_at)}
                    </time>
                  </div>
                  <p className="mt-1.5 text-[13px] font-medium text-foreground">{evidence.label}</p>
                  <p className="mt-1 text-[11px] leading-5 text-muted-foreground">
                    {evidence.detail}
                  </p>
                </div>
              )}
            </li>
          );
        })}
      </ol>
    </section>
  );
}
