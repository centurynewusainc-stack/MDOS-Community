import { createFileRoute } from "@tanstack/react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { Bot, Plus, RefreshCw, ShieldCheck } from "lucide-react";

import { DecisionCanvas } from "@/components/decisions/DecisionCanvas";
import { DecisionEvidencePanel } from "@/components/decisions/DecisionEvidencePanel";
import { DecisionQueue, type DecisionQueueFilter } from "@/components/decisions/DecisionQueue";
import {
  DecisionRetrospectiveForm,
  type RetrospectiveDraft,
} from "@/components/decisions/DecisionRetrospectiveForm";
import { DecisionTimeline } from "@/components/decisions/DecisionTimeline";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  decisionOptionDraft,
  decisionOptionInput,
  localDateAtNoonIso,
  reconcileDecisionSelection,
} from "@/lib/decisions";
import {
  decisionAPI,
  memoryAPI,
  orgAPI,
  type Decision,
  type Member,
  type DecisionOption,
  type DecisionOptionInput,
} from "@/lib/api/client";
import { useAuth } from "@/lib/auth/AuthProvider";
import { WorkspacePageShell } from "@/components/os/WorkspacePageShell";

export const Route = createFileRoute("/decisions")({
  component: DecisionWorkspace,
  head: () => ({ meta: [{ title: "决策空间 · MDOS" }] }),
});

type Composer =
  "create" | "decision" | "evidence" | "assumption" | "option" | "decide" | "review" | null;

function DecisionWorkspace() {
  const { org, user } = useAuth();
  const orgId = org?.id ?? "";
  const queryClient = useQueryClient();
  const [filter, setFilter] = useState<DecisionQueueFilter>("all");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [pendingCreatedId, setPendingCreatedId] = useState<string | null>(null);
  const [selectedOptionId, setSelectedOptionId] = useState<string | null>(null);
  const [editingOption, setEditingOption] = useState<DecisionOption | null>(null);
  const [composer, setComposer] = useState<Composer>(null);

  const list = useQuery({
    queryKey: ["decisions", orgId, filter],
    queryFn: () =>
      decisionAPI.list(orgId, {
        status: filter === "all" || filter === "reassessment" ? undefined : filter,
        needs_reassessment: filter === "reassessment" ? true : undefined,
      }),
    enabled: Boolean(orgId),
  });
  const stats = useQuery({
    queryKey: ["decision-stats", orgId],
    queryFn: () => decisionAPI.stats(orgId),
    enabled: Boolean(orgId),
  });
  const detail = useQuery({
    queryKey: ["decision-detail", orgId, selectedId],
    queryFn: () => decisionAPI.get(orgId, selectedId!),
    enabled: Boolean(orgId && selectedId),
  });
  const memories = useQuery({
    queryKey: ["decision-evidence-memories", orgId],
    queryFn: () => memoryAPI.confirmed(orgId, { limit: 100 }),
    enabled: Boolean(orgId && composer === "evidence"),
  });
  const members = useQuery({
    queryKey: ["organization-members", orgId],
    queryFn: () => orgAPI.members(orgId),
    enabled: Boolean(orgId && composer === "decision"),
  });

  const decisions = useMemo(() => list.data?.items ?? [], [list.data?.items]);
  useEffect(() => {
    const ids = decisions.map((item) => item.id);
    const next = reconcileDecisionSelection(selectedId, ids, pendingCreatedId);
    if (next !== selectedId) setSelectedId(next);
    if (pendingCreatedId && ids.includes(pendingCreatedId)) setPendingCreatedId(null);
  }, [decisions, pendingCreatedId, selectedId]);
  useEffect(() => {
    setSelectedOptionId(detail.data?.decision.selected_option_id ?? null);
  }, [detail.data?.decision.id, detail.data?.decision.selected_option_id]);

  const refresh = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["decisions", orgId] }),
      queryClient.invalidateQueries({ queryKey: ["decision-detail", orgId, selectedId] }),
      queryClient.invalidateQueries({ queryKey: ["decision-stats", orgId] }),
    ]);
  };
  const success = async (message: string) => {
    setComposer(null);
    await refresh();
    toast.success(message);
  };
  const failure = (error: Error) => toast.error(error.message || "操作未完成");

  const create = useMutation({
    mutationFn: (draft: { title: string; question: string; context?: string }) =>
      decisionAPI.create(orgId, draft),
    onSuccess: async ({ decision }) => {
      setPendingCreatedId(decision.id);
      setSelectedId(decision.id);
      await success("已创建私有决策");
    },
    onError: failure,
  });
  const updateDecision = useMutation({
    mutationFn: (draft: {
      title: string;
      question: string;
      context: string | null;
      visibility: "private" | "organization";
      allowed_user_ids: string[];
    }) =>
      decisionAPI.update(orgId, selectedId!, {
        ...draft,
        expected_version: detail.data!.decision.version,
      }),
    onSuccess: () => success("已更新决策内容与共享范围"),
    onError: failure,
  });
  const addOption = useMutation({
    mutationFn: (draft: Omit<DecisionOptionInput, "expected_version">) =>
      decisionAPI.addOption(orgId, selectedId!, {
        ...draft,
        expected_version: detail.data!.decision.version,
      }),
    onSuccess: () => success("已添加候选方案"),
    onError: failure,
  });
  const updateOption = useMutation({
    mutationFn: (draft: Omit<DecisionOptionInput, "expected_version">) =>
      decisionAPI.updateOption(orgId, selectedId!, editingOption!.id, {
        ...draft,
        expected_version: detail.data!.decision.version,
      }),
    onSuccess: () => {
      setEditingOption(null);
      return success("已更新候选方案");
    },
    onError: failure,
  });
  const addEvidence = useMutation({
    mutationFn: (draft: {
      memory_id: string;
      memory_evidence_id: string;
      stance: "support" | "against" | "neutral";
      note?: string;
    }) =>
      decisionAPI.addEvidence(orgId, selectedId!, {
        ...draft,
        expected_version: detail.data!.decision.version,
      }),
    onSuccess: () => success("已挂接当前可信证据"),
    onError: failure,
  });
  const addAssumption = useMutation({
    mutationFn: (draft: {
      kind: "assumption" | "unknown";
      content: string;
      review_due_at?: string | null;
    }) =>
      decisionAPI.addAssumption(orgId, selectedId!, {
        ...draft,
        expected_version: detail.data!.decision.version,
      }),
    onSuccess: () => success("已记录为假设或未知信息"),
    onError: failure,
  });
  const detachEvidence = useMutation({
    mutationFn: (evidenceId: string) =>
      decisionAPI.detachEvidence(orgId, selectedId!, evidenceId, detail.data!.decision.version),
    onSuccess: () => success("已移除证据，审计记录仍保留"),
    onError: failure,
  });
  const resolveAssumption = useMutation({
    mutationFn: ({
      assumptionId,
      status,
    }: {
      assumptionId: string;
      status: "confirmed" | "refuted" | "retired";
    }) =>
      decisionAPI.resolveAssumption(orgId, selectedId!, assumptionId, {
        status,
        expected_version: detail.data!.decision.version,
      }),
    onSuccess: () => success("已更新假设判断"),
    onError: failure,
  });
  const analyze = useMutation({
    mutationFn: () => decisionAPI.analyze(orgId, selectedId!, detail.data!.decision.version),
    onSuccess: () => success("已生成 AI 分析草稿"),
    onError: failure,
  });
  const decide = useMutation({
    mutationFn: (draft: DecideDraft) => {
      const nextReviewAt = localDateAtNoonIso(draft.next_review_at);
      const followUpDue = draft.follow_up_due ? localDateAtNoonIso(draft.follow_up_due) : null;
      if (!nextReviewAt) throw new Error("请选择有效的复盘日期");
      if (draft.follow_up_due && !followUpDue) throw new Error("请选择有效的跟进日期");
      return decisionAPI.decide(orgId, selectedId!, {
        expected_version: detail.data!.decision.version,
        option_id: selectedOptionId!,
        decision: draft.decision,
        rationale: draft.rationale,
        expected_outcome: draft.expected_outcome,
        next_review_at: nextReviewAt,
        acknowledge_no_opposition: draft.acknowledge_no_opposition,
        follow_ups:
          draft.follow_up_title.trim() && user
            ? [
                {
                  title: draft.follow_up_title.trim(),
                  owner_id: user.id,
                  due_at: followUpDue,
                },
              ]
            : [],
        no_action_reason: draft.follow_up_title.trim() ? null : draft.no_action_reason,
      });
    },
    onSuccess: () => success("已由你确认最终决定"),
    onError: failure,
  });
  const review = useMutation({
    mutationFn: (draft: RetrospectiveDraft) => {
      const nextReviewAt = draft.next_review_at ? localDateAtNoonIso(draft.next_review_at) : null;
      if (draft.next_review_at && !nextReviewAt) throw new Error("请选择有效的下次复盘日期");
      return decisionAPI.retrospect(orgId, selectedId!, {
        expected_version: detail.data!.decision.version,
        ...draft,
        next_review_at: nextReviewAt,
        lessons_learned: draft.lessons_learned,
      });
    },
    onSuccess: () => success("已追加复盘并生成经验候选"),
    onError: failure,
  });
  const completeFollowUp = useMutation({
    mutationFn: (followUpId: string) =>
      decisionAPI.completeFollowUp(orgId, selectedId!, followUpId, detail.data!.decision.version),
    onSuccess: () => success("跟进事项已完成"),
    onError: failure,
  });
  const archive = useMutation({
    mutationFn: () => decisionAPI.archive(orgId, selectedId!, detail.data!.decision.version),
    onSuccess: () => success("决策已归档"),
    onError: failure,
  });
  const busy =
    create.isPending ||
    updateDecision.isPending ||
    addOption.isPending ||
    updateOption.isPending ||
    addEvidence.isPending ||
    detachEvidence.isPending ||
    addAssumption.isPending ||
    resolveAssumption.isPending ||
    analyze.isPending ||
    decide.isPending ||
    review.isPending ||
    completeFollowUp.isPending ||
    archive.isPending;

  const evidenceChoices = useMemo(
    () =>
      (memories.data?.items ?? []).flatMap((memory) =>
        memory.evidence
          .filter((item) => item.is_current && item.memory_evidence_id)
          .map((item) => ({
            value: `${memory.id}:${item.memory_evidence_id}`,
            memory,
            evidence: item,
          })),
      ),
    [memories.data],
  );

  return (
    <WorkspacePageShell>
      <div className="flex min-h-full flex-col">
        <header className="shrink-0 border-b border-border bg-card px-8 py-5">
          <div className="mx-auto w-full max-w-[1560px]">
            <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
              <div>
                <div className="mb-2 flex items-center gap-2 text-[11px] font-medium text-muted-foreground">
                  <span className="h-1.5 w-1.5 rounded-full bg-gold" />
                  决策辅助与复盘
                </div>
                <h1 className="font-display text-[28px] leading-tight tracking-tight">决策空间</h1>
                <p className="mt-1.5 max-w-3xl text-[13px] leading-5 text-muted-foreground">
                  把重要问题、可信证据、假设、方案、人工判断和复盘放在同一条可追溯链路上。AI
                  只分析，不替你决定。
                </p>
              </div>
              <div className="flex flex-wrap gap-2">
                <Button variant="outline" onClick={() => refresh()}>
                  <RefreshCw className="mr-2 h-4 w-4" />
                  刷新
                </Button>
                <Button onClick={() => setComposer("create")}>
                  <Plus className="mr-2 h-4 w-4" />
                  新建决策
                </Button>
              </div>
            </div>
            <div className="mt-5 grid grid-cols-2 border-t border-border pt-4 sm:grid-cols-4">
              {[
                ["可见决策", stats.data?.visible_total ?? "—"],
                ["待决定", stats.data?.by_status.open ?? "—"],
                ["待复盘", stats.data?.reviews_due ?? "—"],
                ["逾期跟进", stats.data?.overdue_follow_ups ?? "—"],
              ].map(([label, value]) => (
                <div
                  key={label}
                  className="border-border py-1 sm:border-l sm:pl-4 sm:first:border-0 sm:first:pl-0"
                >
                  <p className="font-mono text-[9px] uppercase tracking-wider text-muted-foreground">
                    {label}
                  </p>
                  <p className="mt-0.5 text-lg font-semibold tabular-nums text-foreground">
                    {value}
                  </p>
                </div>
              ))}
            </div>
          </div>
        </header>

        <div className="mx-auto w-full max-w-[1560px] flex-1 space-y-4 px-8 py-6">
          {composer === "create" && (
            <CreateForm
              busy={busy}
              onCancel={() => setComposer(null)}
              onSave={(draft) => create.mutate(draft)}
            />
          )}
          {detail.data && composer === "decision" && (
            <DecisionEditForm
              busy={busy}
              decision={detail.data.decision}
              members={members.data ?? []}
              membersLoading={members.isLoading}
              onCancel={() => setComposer(null)}
              onSave={(draft) => updateDecision.mutate(draft)}
            />
          )}
          {detail.data && composer === "option" && (
            <OptionForm
              busy={busy}
              initial={editingOption}
              onCancel={() => {
                setEditingOption(null);
                setComposer(null);
              }}
              onSave={(draft) =>
                editingOption ? updateOption.mutate(draft) : addOption.mutate(draft)
              }
            />
          )}
          {detail.data && composer === "evidence" && (
            <EvidenceForm
              busy={busy}
              choices={evidenceChoices}
              loading={memories.isLoading}
              onCancel={() => setComposer(null)}
              onSave={(draft) => addEvidence.mutate(draft)}
            />
          )}
          {detail.data && composer === "assumption" && (
            <AssumptionForm
              busy={busy}
              onCancel={() => setComposer(null)}
              onSave={(draft) => addAssumption.mutate(draft)}
            />
          )}
          {detail.data && composer === "decide" && (
            <DecideForm
              busy={busy}
              hasOpposition={detail.data.evidence.some(
                (item) => item.current && item.stance === "against",
              )}
              onCancel={() => setComposer(null)}
              onSave={(draft) => decide.mutate(draft)}
            />
          )}
          {detail.data && composer === "review" && (
            <DecisionRetrospectiveForm
              busy={busy}
              assumptions={detail.data.assumptions}
              onCancel={() => setComposer(null)}
              onSave={(draft) => review.mutate(draft)}
            />
          )}

          <div className="grid gap-4 lg:grid-cols-[270px_minmax(0,1fr)_330px]">
            <DecisionQueue
              decisions={decisions}
              selectedId={selectedId}
              filter={filter}
              loading={list.isLoading}
              onFilter={setFilter}
              onSelect={(id) => {
                setSelectedId(id);
                setComposer(null);
              }}
            />
            {detail.isLoading ? (
              <div className="grid min-h-96 place-items-center rounded-2xl border bg-card text-sm text-muted-foreground">
                正在重建证据链…
              </div>
            ) : detail.data ? (
              <DecisionCanvas
                detail={detail.data}
                selectedOptionId={selectedOptionId}
                busy={busy}
                onSelectOption={setSelectedOptionId}
                onAddOption={() => {
                  setEditingOption(null);
                  setComposer("option");
                }}
                onEditDecision={() => setComposer("decision")}
                onEditOption={(id) => {
                  setEditingOption(detail.data?.options.find((item) => item.id === id) ?? null);
                  setComposer("option");
                }}
                onAnalyze={() => analyze.mutate()}
                onDecide={() => setComposer("decide")}
                onCompleteFollowUp={(id) => completeFollowUp.mutate(id)}
                onReview={() => setComposer("review")}
                onArchive={() => archive.mutate()}
              />
            ) : (
              <EmptyCanvas onCreate={() => setComposer("create")} />
            )}
            <aside className="space-y-6 rounded-2xl border bg-card p-4 shadow-sm lg:sticky lg:top-4 lg:max-h-[calc(100vh-7rem)] lg:overflow-y-auto">
              {detail.data ? (
                <>
                  <div className="flex flex-wrap gap-2">
                    {detail.data.decision.can_manage && (
                      <>
                        <Button size="sm" variant="outline" onClick={() => setComposer("evidence")}>
                          添加证据
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => setComposer("assumption")}
                        >
                          记录假设
                        </Button>
                      </>
                    )}
                  </div>
                  <DecisionEvidencePanel
                    evidence={detail.data.evidence}
                    assumptions={detail.data.assumptions}
                    analyses={detail.data.analyses}
                    editable={
                      detail.data.decision.can_manage === true &&
                      detail.data.decision.status !== "archived"
                    }
                    busy={busy}
                    onDetachEvidence={
                      detail.data.decision.status === "open"
                        ? (id) => detachEvidence.mutate(id)
                        : undefined
                    }
                    onResolveAssumption={(id, status) =>
                      resolveAssumption.mutate({ assumptionId: id, status })
                    }
                  />
                  <DecisionTimeline events={detail.data.timeline} />
                </>
              ) : (
                <p className="py-10 text-center text-sm text-muted-foreground">
                  选择决策后查看证据与审计记录
                </p>
              )}
            </aside>
          </div>
        </div>
      </div>
    </WorkspacePageShell>
  );
}

function EmptyCanvas({ onCreate }: { onCreate: () => void }) {
  return (
    <main className="grid min-h-[480px] place-items-center rounded-2xl border bg-card p-8 text-center shadow-sm">
      <div>
        <ShieldCheck className="mx-auto h-12 w-12 text-gold" />
        <h2 className="mt-4 font-display text-2xl">从一个真正重要的问题开始</h2>
        <p className="mx-auto mt-2 max-w-md text-sm leading-6 text-muted-foreground">
          决策必须经过可信证据、至少两种方案和明确复盘安排，才会进入“已决定”。
        </p>
        <Button className="mt-5" onClick={onCreate}>
          新建私有决策
        </Button>
      </div>
    </main>
  );
}

function FormShell({
  title,
  subtitle,
  children,
}: {
  title: string;
  subtitle: string;
  children: React.ReactNode;
}) {
  return (
    <section className="rounded-2xl border border-gold/30 bg-gold/[0.04] p-4 shadow-sm">
      <h2 className="font-semibold">{title}</h2>
      <p className="mt-1 text-xs text-muted-foreground">{subtitle}</p>
      {children}
    </section>
  );
}

function CreateForm({
  busy,
  onSave,
  onCancel,
}: {
  busy: boolean;
  onSave: (draft: { title: string; question: string; context?: string }) => void;
  onCancel: () => void;
}) {
  const [draft, setDraft] = useState({ title: "", question: "", context: "" });
  return (
    <FormShell title="新建私有决策" subtitle="默认仅你可见；之后可以明确调整共享范围。">
      <form
        className="mt-3 grid gap-3 md:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault();
          onSave(draft);
        }}
      >
        <Input
          required
          placeholder="决策标题"
          value={draft.title}
          onChange={(e) => setDraft({ ...draft, title: e.target.value })}
        />
        <Input
          required
          placeholder="必须回答的问题"
          value={draft.question}
          onChange={(e) => setDraft({ ...draft, question: e.target.value })}
        />
        <Textarea
          className="md:col-span-2"
          placeholder="背景与边界"
          value={draft.context}
          onChange={(e) => setDraft({ ...draft, context: e.target.value })}
        />
        <FormButtons busy={busy} onCancel={onCancel} label="创建决策" />
      </form>
    </FormShell>
  );
}

function DecisionEditForm({
  busy,
  decision,
  members,
  membersLoading,
  onSave,
  onCancel,
}: {
  busy: boolean;
  decision: Decision;
  members: Member[];
  membersLoading: boolean;
  onSave: (draft: {
    title: string;
    question: string;
    context: string | null;
    visibility: "private" | "organization";
    allowed_user_ids: string[];
  }) => void;
  onCancel: () => void;
}) {
  const [draft, setDraft] = useState({
    title: decision.title,
    question: decision.question,
    context: decision.context ?? "",
    visibility: decision.visibility,
    allowed_user_ids: decision.allowed_user_ids ?? [],
  });
  const toggleMember = (userId: string) =>
    setDraft((current) => ({
      ...current,
      allowed_user_ids: current.allowed_user_ids.includes(userId)
        ? current.allowed_user_ids.filter((item) => item !== userId)
        : [...current.allowed_user_ids, userId],
    }));
  return (
    <FormShell
      title="编辑决策与共享"
      subtitle="只有创建者或组织管理员可修改；共享不会绕过来源文档权限。"
    >
      <form
        className="mt-3 grid gap-3 md:grid-cols-2"
        onSubmit={(event) => {
          event.preventDefault();
          onSave({ ...draft, context: draft.context.trim() || null });
        }}
      >
        <Input
          required
          value={draft.title}
          onChange={(event) => setDraft({ ...draft, title: event.target.value })}
          placeholder="决策标题"
        />
        <Input
          required
          value={draft.question}
          onChange={(event) => setDraft({ ...draft, question: event.target.value })}
          placeholder="必须回答的问题"
        />
        <Textarea
          className="md:col-span-2"
          value={draft.context}
          onChange={(event) => setDraft({ ...draft, context: event.target.value })}
          placeholder="背景与边界"
        />
        <label className="space-y-1 text-sm">
          <span className="font-medium">共享范围</span>
          <select
            className="h-10 w-full rounded-md border bg-background px-3"
            value={draft.visibility}
            onChange={(event) =>
              setDraft({
                ...draft,
                visibility: event.target.value as "private" | "organization",
              })
            }
          >
            <option value="private">仅我与指定成员</option>
            <option value="organization">组织内成员</option>
          </select>
        </label>
        {draft.visibility === "private" && (
          <fieldset className="rounded-md border p-3 text-sm">
            <legend className="px-1 font-medium">指定可查看成员</legend>
            {membersLoading ? (
              <p className="text-muted-foreground">正在读取成员…</p>
            ) : (
              <div className="max-h-28 space-y-2 overflow-y-auto">
                {members.map((member) => (
                  <label key={member.user_id} className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={draft.allowed_user_ids.includes(member.user_id)}
                      onChange={() => toggleMember(member.user_id)}
                    />
                    <span>{member.full_name || member.email || member.user_id}</span>
                  </label>
                ))}
              </div>
            )}
          </fieldset>
        )}
        <FormButtons busy={busy} onCancel={onCancel} label="保存决策" />
      </form>
    </FormShell>
  );
}

function OptionForm({
  busy,
  initial,
  onSave,
  onCancel,
}: {
  busy: boolean;
  initial?: DecisionOption | null;
  onSave: (draft: Omit<DecisionOptionInput, "expected_version">) => void;
  onCancel: () => void;
}) {
  const [draft, setDraft] = useState(() => decisionOptionDraft(initial));
  return (
    <FormShell
      title={initial ? "修改候选方案" : "添加候选方案"}
      subtitle="写下真实可执行路径，而不是同一方案的措辞变体。"
    >
      <form
        className="mt-3 grid gap-3 md:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault();
          onSave(decisionOptionInput(draft));
        }}
      >
        <Input
          required
          placeholder="方案标题"
          value={draft.title}
          onChange={(e) => setDraft({ ...draft, title: e.target.value })}
        />
        <Input
          placeholder="预期结果"
          value={draft.expected_outcome}
          onChange={(e) => setDraft({ ...draft, expected_outcome: e.target.value })}
        />
        <Textarea
          className="md:col-span-2"
          placeholder="方案说明"
          value={draft.description}
          onChange={(e) => setDraft({ ...draft, description: e.target.value })}
        />
        <Textarea
          placeholder="主要收益（每行一项）"
          value={draft.pros}
          onChange={(e) => setDraft({ ...draft, pros: e.target.value })}
        />
        <Textarea
          placeholder="主要代价（每行一项）"
          value={draft.cons}
          onChange={(e) => setDraft({ ...draft, cons: e.target.value })}
        />
        <Textarea
          placeholder="关键权衡（每行一项）"
          value={draft.tradeoffs}
          onChange={(e) => setDraft({ ...draft, tradeoffs: e.target.value })}
        />
        <Input
          placeholder="成本估算"
          value={draft.cost_estimate}
          onChange={(e) => setDraft({ ...draft, cost_estimate: e.target.value })}
        />
        <label className="space-y-1 text-sm">
          <span className="font-medium">风险等级</span>
          <select
            className="h-10 w-full rounded-md border bg-background px-3"
            value={draft.risk_level}
            onChange={(event) =>
              setDraft({
                ...draft,
                risk_level: event.target.value as "low" | "medium" | "high",
              })
            }
          >
            <option value="low">低</option>
            <option value="medium">中</option>
            <option value="high">高</option>
          </select>
        </label>
        <label className="space-y-1 text-sm">
          <span className="font-medium">可逆性</span>
          <select
            className="h-10 w-full rounded-md border bg-background px-3"
            value={draft.reversibility}
            onChange={(event) =>
              setDraft({
                ...draft,
                reversibility: event.target.value as "reversible" | "irreversible",
              })
            }
          >
            <option value="reversible">可逆</option>
            <option value="irreversible">不可逆</option>
          </select>
        </label>
        <FormButtons busy={busy} onCancel={onCancel} label={initial ? "保存修改" : "添加方案"} />
      </form>
    </FormShell>
  );
}

type EvidenceChoice = {
  value: string;
  memory: { id: string; title: string };
  evidence: { document_title: string; source_quote: string; memory_evidence_id?: string };
};
function EvidenceForm({
  busy,
  choices,
  loading,
  onSave,
  onCancel,
}: {
  busy: boolean;
  choices: EvidenceChoice[];
  loading: boolean;
  onSave: (draft: {
    memory_id: string;
    memory_evidence_id: string;
    stance: "support" | "against" | "neutral";
    note?: string;
  }) => void;
  onCancel: () => void;
}) {
  const [choice, setChoice] = useState("");
  const [stance, setStance] = useState<"support" | "against" | "neutral">("support");
  const selected = choices.find((item) => item.value === choice);
  return (
    <FormShell
      title="添加可信证据"
      subtitle="只能选择已确认、当前可访问且引用仍匹配文档版本的记忆证据。"
    >
      <form
        className="mt-3 space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (!selected?.evidence.memory_evidence_id) return;
          onSave({
            memory_id: selected.memory.id,
            memory_evidence_id: selected.evidence.memory_evidence_id,
            stance,
          });
        }}
      >
        <select
          required
          className="h-10 w-full rounded-md border bg-background px-3 text-sm"
          value={choice}
          onChange={(e) => setChoice(e.target.value)}
        >
          <option value="">{loading ? "正在读取可信证据…" : "选择一条当前证据"}</option>
          {choices.map((item) => (
            <option key={item.value} value={item.value}>
              {item.memory.title} · {item.evidence.document_title}
            </option>
          ))}
        </select>
        {selected && (
          <blockquote className="rounded-lg border-l-2 border-cyan-400 bg-background px-3 py-2 text-xs">
            “{selected.evidence.source_quote}”
          </blockquote>
        )}
        <select
          className="h-9 rounded-md border bg-background px-3 text-sm"
          value={stance}
          onChange={(e) => setStance(e.target.value as typeof stance)}
        >
          <option value="support">支持</option>
          <option value="against">反对</option>
          <option value="neutral">中立</option>
        </select>
        <FormButtons busy={busy || !choice} onCancel={onCancel} label="挂接证据" />
      </form>
    </FormShell>
  );
}

function AssumptionForm({
  busy,
  onSave,
  onCancel,
}: {
  busy: boolean;
  onSave: (draft: { kind: "assumption" | "unknown"; content: string }) => void;
  onCancel: () => void;
}) {
  const [kind, setKind] = useState<"assumption" | "unknown">("assumption");
  const [content, setContent] = useState("");
  return (
    <FormShell title="记录假设或未知信息" subtitle="未被原文证明的判断不能冒充可信证据。">
      <form
        className="mt-3 flex flex-col gap-3 md:flex-row"
        onSubmit={(e) => {
          e.preventDefault();
          onSave({ kind, content });
        }}
      >
        <select
          className="h-10 rounded-md border bg-background px-3 text-sm"
          value={kind}
          onChange={(e) => setKind(e.target.value as typeof kind)}
        >
          <option value="assumption">用户假设</option>
          <option value="unknown">未知信息</option>
        </select>
        <Input
          required
          className="flex-1"
          placeholder="写下需要验证的判断或信息缺口"
          value={content}
          onChange={(e) => setContent(e.target.value)}
        />
        <FormButtons busy={busy} onCancel={onCancel} label="记录" />
      </form>
    </FormShell>
  );
}

interface DecideDraft {
  decision: string;
  rationale: string;
  expected_outcome: string;
  next_review_at: string;
  acknowledge_no_opposition: boolean;
  follow_up_title: string;
  follow_up_due: string;
  no_action_reason: string;
}
function DecideForm({
  busy,
  hasOpposition,
  onSave,
  onCancel,
}: {
  busy: boolean;
  hasOpposition: boolean;
  onSave: (draft: DecideDraft) => void;
  onCancel: () => void;
}) {
  const [draft, setDraft] = useState<DecideDraft>({
    decision: "",
    rationale: "",
    expected_outcome: "",
    next_review_at: "",
    acknowledge_no_opposition: false,
    follow_up_title: "",
    follow_up_due: "",
    no_action_reason: "",
  });
  return (
    <FormShell
      title="由你确认最终决定"
      subtitle="此操作会锁定方案选择，并记录当前登录用户、理由、预期与复盘安排。"
    >
      <form
        className="mt-3 grid gap-3 md:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault();
          const values = new FormData(e.currentTarget);
          onSave({
            ...draft,
            next_review_at: String(values.get("next_review_at") ?? ""),
            follow_up_due: String(values.get("follow_up_due") ?? ""),
          });
        }}
      >
        <Input
          required
          placeholder="最终决定"
          value={draft.decision}
          onChange={(e) => setDraft({ ...draft, decision: e.target.value })}
        />
        <Input
          required
          type="date"
          name="next_review_at"
          aria-label="下次复盘日期"
          value={draft.next_review_at}
          onChange={(e) => setDraft({ ...draft, next_review_at: e.target.value })}
        />
        <Textarea
          required
          placeholder="为什么选择这个方案？"
          value={draft.rationale}
          onChange={(e) => setDraft({ ...draft, rationale: e.target.value })}
        />
        <Textarea
          required
          placeholder="希望看到什么可验证结果？"
          value={draft.expected_outcome}
          onChange={(e) => setDraft({ ...draft, expected_outcome: e.target.value })}
        />
        <Input
          placeholder="跟进事项（留空则填写无需行动原因）"
          value={draft.follow_up_title}
          onChange={(e) => setDraft({ ...draft, follow_up_title: e.target.value })}
        />
        <Input
          type="date"
          name="follow_up_due"
          aria-label="跟进截止日期"
          value={draft.follow_up_due}
          onChange={(e) => setDraft({ ...draft, follow_up_due: e.target.value })}
        />
        {!draft.follow_up_title.trim() && (
          <Input
            className="md:col-span-2"
            required
            placeholder="无需后续行动的原因"
            value={draft.no_action_reason}
            onChange={(e) => setDraft({ ...draft, no_action_reason: e.target.value })}
          />
        )}
        {!hasOpposition && (
          <label className="md:col-span-2 flex items-start gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs dark:bg-amber-950/10">
            <input
              type="checkbox"
              checked={draft.acknowledge_no_opposition}
              onChange={(e) => setDraft({ ...draft, acknowledge_no_opposition: e.target.checked })}
            />
            我确认当前没有反方证据，仍决定继续
          </label>
        )}
        <FormButtons
          busy={busy || (!hasOpposition && !draft.acknowledge_no_opposition)}
          onCancel={onCancel}
          label="确认决定"
        />
      </form>
    </FormShell>
  );
}

function FormButtons({
  busy,
  onCancel,
  label,
}: {
  busy: boolean;
  onCancel: () => void;
  label: string;
}) {
  return (
    <div className="flex justify-end gap-2 md:col-span-2">
      <Button type="button" variant="ghost" onClick={onCancel}>
        取消
      </Button>
      <Button type="submit" disabled={busy}>
        {busy ? <Bot className="mr-2 h-4 w-4 animate-pulse" /> : null}
        {label}
      </Button>
    </div>
  );
}
