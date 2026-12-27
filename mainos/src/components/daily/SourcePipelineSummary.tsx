import { ArrowRight, AlertTriangle, CheckCircle2 } from "lucide-react";

import type { MemoryPipelineStatus } from "@/lib/api/client";

export function SourcePipelineSummary({ status }: { status: MemoryPipelineStatus }) {
  const steps = [
    ["来源", status.source_count],
    ["解析中", status.parse_pending_count],
    ["索引中", status.index_pending_count],
    ["分析中", status.analysis_pending_count],
    ["待确认", status.candidate_count],
    ["已确认", status.confirmed_count],
  ] as const;
  return (
    <section
      className="rounded-xl border border-border bg-surface/60 p-3.5"
      aria-label="证据处理管线"
    >
      <div className="flex flex-wrap items-center gap-2">
        {steps.map(([label, count], index) => (
          <div key={label} className="flex items-center gap-2">
            <div className="min-w-20 rounded-lg border border-border bg-card px-3 py-2 text-center">
              <div className="text-[10px] text-muted-foreground">{label}</div>
              <div className="mt-0.5 text-[15px] font-semibold text-foreground">{count}</div>
            </div>
            {index < steps.length - 1 && (
              <ArrowRight className="h-3.5 w-3.5 text-muted-foreground/60" />
            )}
          </div>
        ))}
      </div>
      <div className="mt-3 flex items-center gap-2 text-xs text-muted-foreground">
        {status.failed_count > 0 ? (
          <AlertTriangle className="h-3.5 w-3.5 text-destructive" />
        ) : (
          <CheckCircle2 className="h-3.5 w-3.5 text-success" />
        )}
        {status.failed_count > 0
          ? `${status.failed_count} 个处理项需要重试`
          : "所有建议都会回链到当前可访问的证据"}
      </div>
    </section>
  );
}
