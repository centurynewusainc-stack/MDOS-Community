import {
  AlertTriangle,
  Check,
  ExternalLink,
  FileCheck2,
  Lightbulb,
  Scale,
  Trash2,
  X,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import { Link } from "@tanstack/react-router";
import { parseKnowledgeTarget } from "@/lib/document-navigation";
import type { DecisionAnalysis, DecisionAssumption, DecisionEvidence } from "@/lib/api/client";
import { decisionAnalysisView, decisionEvidenceView } from "@/lib/decisions";

export function DecisionEvidencePanel({
  evidence,
  assumptions,
  analyses,
  editable = false,
  busy = false,
  onDetachEvidence,
  onResolveAssumption,
}: {
  evidence: DecisionEvidence[];
  assumptions: DecisionAssumption[];
  analyses: DecisionAnalysis[];
  editable?: boolean;
  busy?: boolean;
  onDetachEvidence?: (id: string) => void;
  onResolveAssumption?: (id: string, status: "confirmed" | "refuted" | "retired") => void;
}) {
  return (
    <div className="space-y-5">
      <section>
        <div className="mb-3 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <FileCheck2 className="h-4 w-4 text-cyan-700 dark:text-cyan-300" />
            <h3 className="text-sm font-semibold">当前证据</h3>
          </div>
          <span className="font-mono text-[10px] text-muted-foreground">
            {evidence.filter((item) => item.current).length}/{evidence.length} CURRENT
          </span>
        </div>
        <div className="space-y-2">
          {evidence.length === 0 ? (
            <p className="rounded-lg border border-dashed px-3 py-6 text-center text-xs text-muted-foreground">
              暂无证据。只能从已确认且当前可访问的连续记忆中添加。
            </p>
          ) : (
            evidence.map((item) => (
              <EvidenceCard
                key={item.id}
                evidence={item}
                onDetach={
                  editable && onDetachEvidence ? () => onDetachEvidence(item.id) : undefined
                }
                busy={busy}
              />
            ))
          )}
        </div>
      </section>

      <section>
        <div className="mb-3 flex items-center gap-2">
          <Lightbulb className="h-4 w-4 text-violet-600" />
          <h3 className="text-sm font-semibold">假设与未知</h3>
        </div>
        <div className="space-y-2">
          {assumptions.length === 0 ? (
            <p className="text-xs text-muted-foreground">尚未记录假设或信息缺口。</p>
          ) : (
            assumptions.map((item) => (
              <div
                key={item.id}
                className="rounded-lg border bg-violet-50/60 px-3 py-2.5 dark:bg-violet-950/15"
              >
                <div className="flex items-center justify-between gap-2 text-[10px] font-medium uppercase tracking-wider text-violet-700 dark:text-violet-300">
                  <span>{item.kind === "unknown" ? "未知信息" : "用户假设"}</span>
                  <span>{item.status}</span>
                </div>
                <p className="mt-1.5 text-xs leading-5">{item.content}</p>
                {editable && item.status === "open" && onResolveAssumption && (
                  <div className="mt-2 flex flex-wrap gap-1.5 border-t border-violet-200 pt-2 dark:border-violet-800">
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      className="h-7 px-2 text-[11px]"
                      disabled={busy}
                      onClick={() => onResolveAssumption(item.id, "confirmed")}
                    >
                      <Check className="mr-1 h-3 w-3" /> 确认
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      className="h-7 px-2 text-[11px] text-rose-700"
                      disabled={busy}
                      onClick={() => onResolveAssumption(item.id, "refuted")}
                    >
                      <X className="mr-1 h-3 w-3" /> 驳回
                    </Button>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      className="h-7 px-2 text-[11px] text-muted-foreground"
                      disabled={busy}
                      onClick={() => onResolveAssumption(item.id, "retired")}
                    >
                      退休
                    </Button>
                  </div>
                )}
              </div>
            ))
          )}
        </div>
      </section>

      <section>
        <div className="mb-3 flex items-center gap-2">
          <Scale className="h-4 w-4 text-amber-700 dark:text-amber-300" />
          <h3 className="text-sm font-semibold">AI 分析</h3>
        </div>
        {analyses.length === 0 ? (
          <p className="text-xs leading-5 text-muted-foreground">
            AI 不会自动运行。点击“生成 AI 分析”后，结果仍只是草稿，不会替你选择方案。
          </p>
        ) : (
          analyses.slice(0, 3).map((analysis) => {
            const view = decisionAnalysisView(analysis);
            return (
              <div
                key={analysis.id}
                className={`mb-2 rounded-xl border p-3 ${view.stale ? "opacity-60" : "border-amber-300 bg-amber-50/50 dark:bg-amber-950/10"}`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="rounded-full bg-amber-200 px-2 py-0.5 text-[10px] font-semibold text-amber-950">
                    {view.badge}
                  </span>
                  <span className="font-mono text-[9px] text-muted-foreground">
                    {analysis.execution_mode} · {analysis.model}
                  </span>
                </div>
                <p className="mt-2 text-xs leading-5">{view.evidenceSummary}</p>
                <div className="mt-2 rounded-lg bg-background/70 px-2.5 py-2 text-xs">
                  <span className="font-medium">最强反方：</span>
                  {view.counterargument}
                </div>
                {view.missingInformation.length > 0 && (
                  <p className="mt-2 text-[11px] text-muted-foreground">
                    仍缺：{view.missingInformation.join("、")}
                  </p>
                )}
              </div>
            );
          })
        )}
      </section>
    </div>
  );
}

export function EvidenceCard({
  evidence,
  onDetach,
  busy = false,
}: {
  evidence: DecisionEvidence;
  onDetach?: () => void;
  busy?: boolean;
}) {
  const view = decisionEvidenceView(evidence);
  const sourceSearch = view.openTarget ? parseKnowledgeTarget(view.openTarget) : null;
  return (
    <article
      className={`rounded-xl border p-3 ${view.canUse ? "bg-cyan-50/50 dark:bg-cyan-950/10" : "border-rose-200 bg-rose-50/40 dark:bg-rose-950/10"}`}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <span className="font-mono text-[9px] uppercase tracking-wider text-muted-foreground">
            {view.badge}
          </span>
          <h4 className="mt-1 truncate text-xs font-semibold">{view.title}</h4>
        </div>
        {!view.canUse && <AlertTriangle className="h-4 w-4 shrink-0 text-rose-600" />}
      </div>
      {view.description && (
        <p className="mt-2 text-xs leading-5 text-muted-foreground">{view.description}</p>
      )}
      {view.quote && (
        <blockquote className="mt-2 border-l-2 border-cyan-400 pl-2 text-xs italic leading-5">
          “{view.quote}”
        </blockquote>
      )}
      {sourceSearch?.document && sourceSearch.document === evidence.document_id && (
        <Link
          to="/knowledge"
          search={sourceSearch}
          className="mt-2 inline-flex items-center gap-1 text-[11px] font-medium text-cyan-800 hover:underline dark:text-cyan-300"
        >
          {view.sourceTitle} <ExternalLink className="h-3 w-3" />
        </Link>
      )}
      {onDetach && (
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="mt-2 h-7 px-2 text-[11px] text-muted-foreground hover:text-rose-700"
          disabled={busy}
          onClick={onDetach}
        >
          <Trash2 className="mr-1 h-3 w-3" /> 移除证据
        </Button>
      )}
    </article>
  );
}
