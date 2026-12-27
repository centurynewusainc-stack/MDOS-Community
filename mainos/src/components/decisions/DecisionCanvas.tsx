import { AlertTriangle, Bot, CheckCircle2, CircleDot, Pencil, Plus, RotateCcw } from "lucide-react";

import { Button } from "@/components/ui/button";
import type { DecisionDetail } from "@/lib/api/client";
import { decisionStatusLabel, reassessmentLabel } from "@/lib/decisions";
import { DecisionOptionMatrix } from "./DecisionOptionMatrix";

export function DecisionCanvas({
  detail,
  selectedOptionId,
  busy,
  onSelectOption,
  onAddOption,
  onEditDecision,
  onEditOption,
  onAnalyze,
  onDecide,
  onCompleteFollowUp,
  onReview,
  onArchive,
}: {
  detail: DecisionDetail;
  selectedOptionId: string | null;
  busy: boolean;
  onSelectOption: (id: string) => void;
  onAddOption: () => void;
  onEditDecision: () => void;
  onEditOption: (id: string) => void;
  onAnalyze: () => void;
  onDecide: () => void;
  onCompleteFollowUp: (id: string) => void;
  onReview: () => void;
  onArchive: () => void;
}) {
  const { decision } = detail;
  const isOpen = decision.status === "open";
  const canManage = decision.can_manage === true;
  const editable = isOpen && canManage;
  return (
    <main className="min-w-0 rounded-2xl border bg-card shadow-sm">
      <header className="border-b px-5 py-5 md:px-7">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <div className="flex items-center gap-2 font-mono text-[10px] uppercase tracking-[0.18em] text-muted-foreground">
              <CircleDot className="h-3 w-3 text-cyan-500" />
              {decisionStatusLabel(decision.status)} · v{decision.version}
            </div>
            <h2 className="mt-2 font-display text-2xl leading-tight md:text-3xl">
              {decision.title}
            </h2>
          </div>
          <div className="flex flex-wrap gap-2">
            {editable && (
              <Button variant="ghost" size="sm" onClick={onEditDecision} disabled={busy}>
                <Pencil className="mr-1.5 h-4 w-4" />
                编辑与共享
              </Button>
            )}
            {editable && (
              <Button variant="outline" size="sm" onClick={onAnalyze} disabled={busy}>
                <Bot className="mr-1.5 h-4 w-4" />
                生成 AI 分析
              </Button>
            )}
            {editable && (
              <Button
                size="sm"
                onClick={onDecide}
                disabled={busy || !selectedOptionId}
                className="bg-amber-400 text-slate-950 hover:bg-amber-300"
              >
                <CheckCircle2 className="mr-1.5 h-4 w-4" />
                由我做出决定
              </Button>
            )}
            {canManage && (decision.status === "decided" || decision.status === "retrospected") && (
              <Button size="sm" onClick={onReview} disabled={busy}>
                <RotateCcw className="mr-1.5 h-4 w-4" />
                记录复盘
              </Button>
            )}
            {canManage && decision.status === "retrospected" && (
              <Button variant="outline" size="sm" onClick={onArchive} disabled={busy}>
                归档
              </Button>
            )}
          </div>
        </div>
        <p className="mt-4 max-w-3xl text-base font-medium leading-7">{decision.question}</p>
        {decision.context && (
          <p className="mt-2 max-w-3xl text-sm leading-6 text-muted-foreground">
            {decision.context}
          </p>
        )}
      </header>

      {detail.needs_reassessment && (
        <div className="border-b bg-amber-50 px-5 py-3 dark:bg-amber-950/20 md:px-7">
          <div className="flex items-start gap-2 text-sm text-amber-900 dark:text-amber-200">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
            <div>
              <span className="font-semibold">需要重新评估：</span>
              {detail.reassessment_reasons.map(reassessmentLabel).join("；")}
            </div>
          </div>
        </div>
      )}

      <div className="relative space-y-8 px-5 py-6 before:absolute before:bottom-8 before:left-[31px] before:top-8 before:w-px before:bg-border md:px-7 md:before:left-[39px]">
        <SpineSection
          marker="01"
          eyebrow="OPTIONS"
          title="比较真实可选路径"
          action={
            editable ? (
              <Button variant="ghost" size="sm" onClick={onAddOption}>
                <Plus className="mr-1 h-3.5 w-3.5" />
                添加方案
              </Button>
            ) : null
          }
        >
          <DecisionOptionMatrix
            options={detail.options}
            selectedOptionId={selectedOptionId ?? decision.selected_option_id}
            editable={editable}
            onSelect={onSelectOption}
            onEdit={onEditOption}
          />
        </SpineSection>

        <SpineSection marker="02" eyebrow="HUMAN VERDICT" title="最终选择只属于你">
          {decision.status === "open" ? (
            <div className="rounded-xl border border-amber-300 bg-amber-50/60 p-4 text-sm leading-6 dark:bg-amber-950/10">
              AI
              只提供证据总结、方案权衡与反方观点。选择方案后点击“由我做出决定”，填写理由、预期结果、复盘日期和跟进事项。
            </div>
          ) : (
            <div className="rounded-xl border border-amber-300 bg-amber-50/60 p-4 dark:bg-amber-950/10">
              <p className="font-semibold">{decision.decision}</p>
              {decision.decision_rationale && (
                <p className="mt-2 text-sm leading-6 text-muted-foreground">
                  理由：{decision.decision_rationale}
                </p>
              )}
              {decision.expected_outcome && (
                <p className="mt-2 text-sm leading-6">预期：{decision.expected_outcome}</p>
              )}
              <p className="mt-3 font-mono text-[10px] text-muted-foreground">
                由已认证用户确认
                {decision.decided_at
                  ? ` · ${new Date(decision.decided_at).toLocaleString("zh-CN")}`
                  : ""}
              </p>
            </div>
          )}
        </SpineSection>

        <SpineSection marker="03" eyebrow="FOLLOW THROUGH" title="跟进与复盘">
          <div className="grid gap-2 sm:grid-cols-2">
            {detail.follow_ups.length === 0 ? (
              <p className="text-sm text-muted-foreground">尚无内部跟进事项。</p>
            ) : (
              detail.follow_ups.map((item) => (
                <div key={item.id} className="rounded-lg border px-3 py-2.5 text-sm">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-medium">{item.title}</span>
                    <span className="text-[10px] uppercase text-muted-foreground">
                      {item.status}
                    </span>
                  </div>
                  {item.due_at && (
                    <p className="mt-1 font-mono text-[10px] text-muted-foreground">
                      截止 {new Date(item.due_at).toLocaleDateString("zh-CN")}
                    </p>
                  )}
                  {canManage && item.status === "pending" && (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="mt-2 h-7 px-2 text-[11px]"
                      disabled={busy}
                      onClick={() => onCompleteFollowUp(item.id)}
                    >
                      <CheckCircle2 className="mr-1 h-3 w-3" />
                      标记完成
                    </Button>
                  )}
                </div>
              ))
            )}
          </div>
          {detail.retrospectives.length > 0 && (
            <p className="mt-3 text-xs text-muted-foreground">
              最近 {detail.retrospectives.length} / 共{" "}
              {detail.history_counts?.retrospectives ?? detail.retrospectives.length} 次复盘；最近{" "}
              {detail.lesson_candidates.length} / 共{" "}
              {detail.history_counts?.lesson_candidates ?? detail.lesson_candidates.length}{" "}
              条经验候选。 经验候选尚未进入正式记忆。
            </p>
          )}
        </SpineSection>
      </div>
    </main>
  );
}

function SpineSection({
  marker,
  eyebrow,
  title,
  action,
  children,
}: {
  marker: string;
  eyebrow: string;
  title: string;
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section className="relative pl-10 md:pl-12">
      <span className="absolute left-0 top-0 grid h-7 w-7 place-items-center rounded-full border bg-background font-mono text-[10px] font-semibold md:h-8 md:w-8">
        {marker}
      </span>
      <div className="mb-3 flex items-end justify-between gap-3">
        <div>
          <p className="font-mono text-[9px] tracking-[0.18em] text-muted-foreground">{eyebrow}</p>
          <h3 className="mt-1 text-base font-semibold">{title}</h3>
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}
