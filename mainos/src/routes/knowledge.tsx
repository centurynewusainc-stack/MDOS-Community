import { createFileRoute, useRouter } from "@tanstack/react-router";
import { useState, useEffect, useRef } from "react";
import { documentNavigation, validateKnowledgeSearch } from "@/lib/document-navigation";
import { OrganizeProgressDialog } from "@/components/knowledge/OrganizeProgressDialog";
import {
  createOrganizeActivity,
  recordOrganizeProgress,
  type OrganizeStats,
} from "@/lib/organize-stream";
import { Sidebar } from "@/components/os/Sidebar";
import { TopBar } from "@/components/os/TopBar";
import { KnowledgeBrowser } from "@/components/knowledge/KnowledgeBrowser";
import { DocumentReader } from "@/components/knowledge/DocumentReader";
import { useAuth } from "@/lib/auth/AuthProvider";
import {
  docAPI,
  type Document as ApiDocument,
  type Folder as ApiFolder,
  type OrganizePlan,
  type OrganizeGroup,
  type PendingKnowledgeReview,
  type DocumentStructureUpgradePlan,
} from "@/lib/api/client";
import { toast } from "sonner";

export const Route = createFileRoute("/knowledge")({
  validateSearch: validateKnowledgeSearch,
  component: KnowledgePage,
  head: () => ({
    meta: [
      { title: "知识库 · MDOS" },
      {
        name: "description",
        content: "企业知识库：文档浏览、Markdown 阅读、全文搜索、AI 解读，一站沉淀企业智慧资产。",
      },
      { property: "og:title", content: "MDOS 知识库" },
      {
        property: "og:description",
        content: "文档浏览、Markdown 阅读、AI 解读，一站沉淀企业智慧资产。",
      },
    ],
  }),
});

function KnowledgePage() {
  const { org, user } = useAuth();
  const scopeKey = `${org?.id ?? ""}:${user?.id ?? ""}`;
  const scopeRef = useRef(scopeKey);
  scopeRef.current = scopeKey;
  const router = useRouter();
  const { document: requestedDocument, position: sourcePosition } = Route.useSearch();
  const [documentError, setDocumentError] = useState<string | null>(null);
  const [docs, setDocs] = useState<ApiDocument[]>([]);
  const [folders, setFolders] = useState<ApiFolder[]>([]);
  const [active, setActive] = useState<ApiDocument | null>(null);
  const [loading, setLoading] = useState(true);
  const [organizing, setOrganizing] = useState(false);
  const [organizePlan, setOrganizePlan] = useState<OrganizePlan | null>(null);
  const [showOrganizeReview, setShowOrganizeReview] = useState(false);
  const [selectedTitleIds, setSelectedTitleIds] = useState<Set<string>>(new Set());
  const [selectedGroupIds, setSelectedGroupIds] = useState<Set<string>>(new Set());
  const [applyingOrganize, setApplyingOrganize] = useState(false);
  const applyOrganizeScope = useRef<symbol | null>(null);
  const [organizeApplyError, setOrganizeApplyError] = useState<string | null>(null);
  const [pendingReviews, setPendingReviews] = useState<PendingKnowledgeReview[]>([]);
  const [showPendingReviews, setShowPendingReviews] = useState(false);
  const [confirmingAllReviews, setConfirmingAllReviews] = useState(false);
  const confirmAllReviewsToken = useRef<symbol | null>(null);
  const [structureUpgradePlan, setStructureUpgradePlan] =
    useState<DocumentStructureUpgradePlan | null>(null);
  const [showStructureUpgrade, setShowStructureUpgrade] = useState(false);
  const [selectedUpgradeIds, setSelectedUpgradeIds] = useState<Set<string>>(new Set());
  const [upgradingStructures, setUpgradingStructures] = useState(false);
  const organizeAbort = useRef<AbortController | null>(null);
  const [progressOpen, setProgressOpen] = useState(false);
  const [organizeActivity, setOrganizeActivity] = useState(createOrganizeActivity);
  const progress = organizeActivity.current;
  const [organizeStats, setOrganizeStats] = useState<OrganizeStats>({});
  const [organizeError, setOrganizeError] = useState<string | null>(null);
  const [organizeStartedAt, setOrganizeStartedAt] = useState(0);
  useEffect(() => {
    setOrganizing(false);
    setProgressOpen(false);
    setOrganizeActivity(createOrganizeActivity());
    setOrganizeStats({});
    setOrganizeError(null);
    setOrganizePlan(null);
    setShowOrganizeReview(false);
    setSelectedTitleIds(new Set());
    setSelectedGroupIds(new Set());
    applyOrganizeScope.current = null;
    setApplyingOrganize(false);
    setOrganizeApplyError(null);
    confirmAllReviewsToken.current = null;
    setConfirmingAllReviews(false);
    setPendingReviews([]);
    setShowPendingReviews(false);
    return () => {
      organizeAbort.current?.abort();
      organizeAbort.current = null;
    };
  }, [scopeKey]);

  useEffect(() => {
    if (!user || !org) return;
    let cancelled = false;
    setLoading(true);
    setActive(null);
    setDocumentError(null);
    Promise.all([
      docAPI.list(org.id),
      docAPI.listFolders(org.id),
      docAPI.pendingReviews(org.id),
      docAPI.structureUpgradePlan(org.id),
    ])
      .then(async ([d, f, reviews, upgradePlan]) => {
        if (cancelled) return;
        setDocs(d);
        setFolders(f);
        setPendingReviews(reviews.items);
        setStructureUpgradePlan(upgradePlan);
        let targetId: string | null = requestedDocument ?? null;
        if (typeof window !== "undefined") {
          if (requestedDocument === undefined)
            targetId = window.sessionStorage.getItem("mdos_open_doc");
          window.sessionStorage.removeItem("mdos_open_doc");
        }
        if (targetId !== null) {
          if (!targetId) throw new Error("原文链接缺少有效文档 ID");
          const target = await docAPI.get(org.id, targetId);
          if (!cancelled) setActive(target);
        } else if (!cancelled) setActive(d[0] ?? null);
      })
      .catch(() => {
        if (!cancelled)
          setDocumentError(
            "无法打开该文档或知识库：可能已删除、无访问权限或服务暂时不可用。不会跳到其他文章。",
          );
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [org, requestedDocument, user]);

  const refreshDocs = async () => {
    if (!org) return;
    const [d, reviews, upgradePlan] = await Promise.all([
      docAPI.list(org.id),
      docAPI.pendingReviews(org.id),
      docAPI.structureUpgradePlan(org.id),
    ]);
    if (scopeRef.current !== scopeKey) return;
    setDocs(d);
    setPendingReviews(reviews.items);
    setStructureUpgradePlan(upgradePlan);
    setActive((prev) => d.find((x) => x.id === prev?.id) ?? prev);
  };

  const confirmAllPendingReviews = async () => {
    if (!org || pendingReviews.length === 0 || confirmAllReviewsToken.current) return;
    if (
      !window.confirm(
        `确认审核通过当前 ${pendingReviews.length} 篇文档吗？将保留现有 AI 分类和标签；锁定文档会自动跳过。`,
      )
    )
      return;
    const token = Symbol("confirm-all-reviews");
    confirmAllReviewsToken.current = token;
    setConfirmingAllReviews(true);
    const isCurrent = () =>
      confirmAllReviewsToken.current === token && scopeRef.current === scopeKey;
    try {
      const result = await docAPI.confirmAllPendingReviews(org.id);
      if (!isCurrent()) return;
      try {
        await refreshDocs();
      } catch {
        if (isCurrent())
          toast.error("审核结果已保存，但队列刷新失败；重新进入知识库即可查看最新状态。");
        return;
      }
      if (!isCurrent()) return;
      setShowPendingReviews(false);
      toast.success(
        `已审核通过 ${result.confirmed} 篇${result.skipped_locked ? `；${result.skipped_locked} 篇锁定文档已跳过` : ""}`,
      );
    } catch (error: any) {
      if (isCurrent()) toast.error(error?.message || "批量审核失败");
    } finally {
      if (confirmAllReviewsToken.current === token) {
        confirmAllReviewsToken.current = null;
        setConfirmingAllReviews(false);
      }
    }
  };

  const openStructureUpgrade = async () => {
    if (!org) return;
    try {
      const plan = await docAPI.structureUpgradePlan(org.id);
      setStructureUpgradePlan(plan);
      setSelectedUpgradeIds(
        new Set(
          plan.items.filter((item) => item.status !== "ready").map((item) => item.document_id),
        ),
      );
      setShowStructureUpgrade(true);
    } catch (error: any) {
      toast.error(error?.message || "读取索引升级计划失败");
    }
  };

  const applyStructureUpgrade = async () => {
    if (!org || selectedUpgradeIds.size === 0 || upgradingStructures) return;
    setUpgradingStructures(true);
    let upgradedCount = 0;
    let failedCount = 0;
    let skippedCount = 0;
    try {
      const selectedIds = [...selectedUpgradeIds];
      let latestPlan = structureUpgradePlan;
      for (let index = 0; index < selectedIds.length; index += 50) {
        const result = await docAPI.applyStructureUpgrade(
          org.id,
          selectedIds.slice(index, index + 50),
        );
        upgradedCount += result.upgraded.length;
        failedCount += result.failed.length;
        skippedCount += result.skipped.length;
        latestPlan = result.plan;
      }
      if (!latestPlan) return;
      setStructureUpgradePlan(latestPlan);
      setSelectedUpgradeIds(
        new Set(
          latestPlan.items
            .filter((item) => item.status !== "ready")
            .map((item) => item.document_id),
        ),
      );
      await refreshDocs();
      if (failedCount > 0) {
        toast.error(`已升级 ${upgradedCount} 篇，${failedCount} 篇失败`);
      } else {
        const skippedText = skippedCount > 0 ? `，跳过 ${skippedCount} 篇` : "";
        toast.success(`已升级 ${upgradedCount} 篇文档的结构与索引${skippedText}`);
      }
      if (latestPlan.upgradeable_count === 0) setShowStructureUpgrade(false);
    } catch (error: any) {
      await refreshDocs().catch(() => undefined);
      const partial = upgradedCount > 0 ? `已完成 ${upgradedCount} 篇后中断：` : "";
      toast.error(`${partial}${error?.message || "批量升级失败"}`);
    } finally {
      setUpgradingStructures(false);
    }
  };

  const handleOrganize = async () => {
    if (!org || organizeAbort.current) return;
    const controller = new AbortController();
    organizeAbort.current = controller;
    setOrganizing(true);
    setOrganizePlan(null);
    setShowOrganizeReview(false);
    setOrganizeApplyError(null);
    setOrganizeActivity(createOrganizeActivity());
    setOrganizeStats({});
    setOrganizeError(null);
    setOrganizeStartedAt(Date.now());
    setProgressOpen(true);
    try {
      const { plan, stats } = await docAPI.organizeStream(
        org.id,
        (event) => {
          if (
            scopeRef.current !== scopeKey ||
            organizeAbort.current !== controller ||
            controller.signal.aborted
          )
            return;
          setOrganizeActivity((current) => recordOrganizeProgress(current, event));
          if (event.stats) setOrganizeStats(event.stats);
        },
        controller.signal,
      );
      if (scopeRef.current !== scopeKey || organizeAbort.current !== controller) return;
      if (controller.signal.aborted) throw new Error("已停止后续整理");
      setOrganizePlan(plan);
      setOrganizeStats(stats);
      setOrganizeActivity((current) =>
        recordOrganizeProgress(current, {
          type: "progress",
          stage: "merging",
          message: `${plan.summary}。${plan.title_suggestions.length} 个标题建议、${plan.groups.length} 组合并建议待确认；尚未改写正文。`,
          documents: [],
        }),
      );
      setSelectedTitleIds(new Set(plan.title_suggestions.map((item) => item.id)));
      setSelectedGroupIds(new Set());
    } catch (e: any) {
      if (organizeAbort.current === controller)
        setOrganizeError(
          controller.signal.aborted
            ? "已停止后续整理；已保存分类保留，标题和正文未应用。"
            : e?.message || "一键整理失败",
        );
    } finally {
      if (organizeAbort.current === controller) {
        organizeAbort.current = null;
        setOrganizing(false);
        await refreshDocs().catch(() =>
          toast.error("整理状态已返回，但文档列表刷新失败，请重新进入知识库"),
        );
      }
    }
  };

  const handleConfirmGroup = async (group: OrganizeGroup) => {
    if (!org) return;
    try {
      const res = await docAPI.organizeApply(org.id, [group]);
      const applied = res.applied?.[0];
      setOrganizePlan((p) =>
        p ? { ...p, groups: p.groups.filter((g) => g.group_id !== group.group_id) } : p,
      );
      await refreshDocs();
      if (applied) {
        toast.success(
          `已合并「${applied.master_title}」（${applied.removed_ids.length} 篇重复文档已移除）`,
        );
      }
    } catch (e: any) {
      toast.error(e?.message || "合并失败");
    }
  };

  const handleIgnoreGroup = (groupId: string) => {
    setOrganizePlan((p) => {
      if (!p) return p;
      const remaining = p.groups.filter((g) => g.group_id !== groupId);
      return remaining.length === 0 ? null : { ...p, groups: remaining };
    });
  };

  const handleAcceptTitle = async (doc: ApiDocument, title: string) => {
    if (!org) return;
    try {
      const updated = await docAPI.update(org.id, doc.id, { title });
      setDocs((current) => current.map((item) => (item.id === updated.id ? updated : item)));
      setActive(updated);
      toast.success("已采用 AI 建议标题");
    } catch (e: any) {
      toast.error(e?.message || "标题更新失败");
    }
  };

  const handleApplyOrganize = async () => {
    if (!org || !organizePlan || applyOrganizeScope.current) return;
    const applyToken = Symbol("organize-apply");
    applyOrganizeScope.current = applyToken;
    const isCurrentApply = () =>
      scopeRef.current === scopeKey && applyOrganizeScope.current === applyToken;
    setApplyingOrganize(true);
    setOrganizeApplyError(null);
    let savedTitles = 0;
    try {
      const selectedTitles = organizePlan.title_suggestions.filter(
        (item) =>
          selectedTitleIds.has(item.id) &&
          docs.some((doc) => doc.id === item.id && doc.title !== item.title),
      );
      for (const item of selectedTitles) {
        if (!isCurrentApply()) return;
        const updated = await docAPI.update(org.id, item.id, { title: item.title });
        if (!isCurrentApply()) return;
        savedTitles += 1;
        setDocs((current) => current.map((doc) => (doc.id === updated.id ? updated : doc)));
        setActive((current) => (current?.id === updated.id ? updated : current));
        setOrganizePlan((current) =>
          current
            ? {
                ...current,
                title_suggestions: current.title_suggestions.filter(
                  (suggestion) => suggestion.id !== item.id,
                ),
              }
            : current,
        );
        setSelectedTitleIds((current) => {
          const next = new Set(current);
          next.delete(item.id);
          return next;
        });
      }
      if (!isCurrentApply()) return;
      const selectedGroups = organizePlan.groups.filter((group) =>
        selectedGroupIds.has(group.group_id),
      );
      if (selectedGroups.length > 0) await docAPI.organizeApply(org.id, selectedGroups);
      if (!isCurrentApply()) return;
      setOrganizePlan(null);
      setShowOrganizeReview(false);
      toast.success(
        `已应用 ${selectedTitles.length} 个标题建议${selectedGroups.length ? `，并合并 ${selectedGroups.length} 组文档` : ""}`,
      );
      await refreshDocs().catch(() => {
        if (isCurrentApply())
          toast.error(
            "建议已保存，但列表刷新失败；请重新进入知识库，无需重复应用。后续索引将在后台处理。",
          );
      });
    } catch (e: any) {
      if (!isCurrentApply()) return;
      const message = `本次已保存 ${savedTitles} 个标题；其余建议未确认完成，已成功的标题已移出待应用列表。${e?.message || "应用整理建议失败"}`;
      setOrganizeApplyError(message);
      toast.error(message);
    } finally {
      if (applyOrganizeScope.current === applyToken) {
        applyOrganizeScope.current = null;
        setApplyingOrganize(false);
      }
    }
  };

  if (loading) {
    return (
      <div className="flex h-screen items-center justify-center bg-background">
        <div className="text-sm text-muted-foreground">Loading...</div>
      </div>
    );
  }

  if (!user || !org) {
    return null;
  }

  return (
    <div className="flex h-screen w-full overflow-hidden bg-background">
      <Sidebar />
      <div className="flex flex-1 flex-col min-w-0">
        <TopBar />
        <div className="flex flex-1 min-h-0">
          <KnowledgeBrowser
            docs={docs}
            folders={folders}
            activeDocId={active?.id || ""}
            onSelect={(doc) => {
              void router.navigate(documentNavigation(doc.id));
            }}
            onDocsChange={setDocs}
            onOrganize={handleOrganize}
            organizing={organizing}
            pendingReviewCount={pendingReviews.length}
            onOpenReviews={() => setShowPendingReviews(true)}
            upgradeableCount={structureUpgradePlan?.upgradeable_count ?? 0}
            onOpenStructureUpgrade={openStructureUpgrade}
          />
          {documentError && (
            <div
              role="alert"
              className="m-6 rounded-lg border border-destructive/30 p-5 text-sm text-destructive"
            >
              {documentError}
            </div>
          )}
          {active && !documentError && (
            <DocumentReader
              doc={active}
              sourcePosition={sourcePosition}
              folders={folders}
              onContentUpdate={(updated) => {
                setDocs(docs.map((d) => (d.id === updated.id ? updated : d)));
                setActive(updated);
              }}
              organizePlan={organizePlan}
              organizing={organizing}
              onConfirmGroup={handleConfirmGroup}
              onIgnoreGroup={handleIgnoreGroup}
              onCloseOrganize={() => setOrganizePlan(null)}
              titleSuggestion={
                organizePlan?.title_suggestions?.find((item) => item.id === active.id)?.title
              }
              onAcceptTitle={(title) => handleAcceptTitle(active, title)}
              onDeleted={(docId) => {
                setDocs((current) => {
                  const remaining = current.filter((doc) => doc.id !== docId);
                  setActive(remaining[0] ?? null);
                  return remaining;
                });
              }}
              onOpenDocument={(docId) => {
                void router.navigate(documentNavigation(docId));
              }}
            />
          )}
          <OrganizeProgressDialog
            open={progressOpen}
            running={organizing}
            progress={progress}
            activity={organizeActivity}
            stats={organizeStats}
            error={organizeError}
            startedAt={organizeStartedAt}
            hasSuggestions={
              !!organizePlan &&
              (organizePlan.groups.length > 0 || organizePlan.title_suggestions.length > 0)
            }
            onStop={() => organizeAbort.current?.abort()}
            onClose={() => setProgressOpen(false)}
            onReview={() => {
              setProgressOpen(false);
              setShowOrganizeReview(true);
            }}
          />
          {showOrganizeReview && organizePlan && (
            <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
              <div className="flex max-h-[82vh] w-full max-w-2xl flex-col rounded-xl border border-border bg-card shadow-2xl">
                <div className="border-b border-border px-6 py-4">
                  <div className="text-[16px] font-semibold text-foreground">AI 整理建议</div>
                  <div className="mt-1 text-[12px] text-muted-foreground">
                    {organizePlan.summary}
                  </div>
                </div>
                <div className="flex-1 overflow-y-auto px-6 py-4 space-y-5">
                  <div className="flex items-center justify-between text-[12px]">
                    <span className="font-medium text-foreground">
                      标题优化（{organizePlan.title_suggestions.length}）
                    </span>
                    <button
                      onClick={() => {
                        setSelectedTitleIds(
                          new Set(organizePlan.title_suggestions.map((item) => item.id)),
                        );
                        setSelectedGroupIds(
                          new Set(organizePlan.groups.map((group) => group.group_id)),
                        );
                      }}
                      className="text-primary hover:underline"
                    >
                      全部选择
                    </button>
                  </div>
                  <div className="space-y-2">
                    {organizePlan.title_suggestions.map((item) => {
                      const oldTitle = docs.find((doc) => doc.id === item.id)?.title || "文档";
                      return (
                        <label
                          key={item.id}
                          className="flex cursor-pointer items-center gap-3 rounded-lg border border-border px-3 py-2 text-[12px] hover:bg-surface"
                        >
                          <input
                            type="checkbox"
                            checked={selectedTitleIds.has(item.id)}
                            onChange={(e) =>
                              setSelectedTitleIds((current) => {
                                const next = new Set(current);
                                if (e.target.checked) next.add(item.id);
                                else next.delete(item.id);
                                return next;
                              })
                            }
                          />
                          <span className="min-w-0 flex-1 truncate text-muted-foreground">
                            {oldTitle}
                          </span>
                          <span className="text-gold">→</span>
                          <span className="min-w-0 flex-1 truncate font-medium text-foreground">
                            {item.title}
                          </span>
                        </label>
                      );
                    })}
                  </div>
                  {organizePlan.groups.length > 0 && (
                    <>
                      <div className="border-t border-border pt-4 text-[12px] font-medium text-foreground">
                        重复文档合并（勾选后会归档重复文档）
                      </div>
                      <div className="space-y-2">
                        {organizePlan.groups.map((group) => (
                          <label
                            key={group.group_id}
                            className="flex cursor-pointer items-start gap-3 rounded-lg border border-border px-3 py-2 text-[12px] hover:bg-surface"
                          >
                            <input
                              className="mt-0.5"
                              type="checkbox"
                              checked={selectedGroupIds.has(group.group_id)}
                              onChange={(e) =>
                                setSelectedGroupIds((current) => {
                                  const next = new Set(current);
                                  if (e.target.checked) next.add(group.group_id);
                                  else next.delete(group.group_id);
                                  return next;
                                })
                              }
                            />
                            <span>
                              <strong>{group.master.title}</strong> ←{" "}
                              {group.duplicates.map((doc) => doc.title).join("、")}
                            </span>
                          </label>
                        ))}
                      </div>
                    </>
                  )}
                </div>
                {organizeApplyError && (
                  <div role="alert" className="px-6 pb-3 text-[12px] text-destructive">
                    {organizeApplyError}
                  </div>
                )}
                <div className="flex items-center justify-end gap-2 border-t border-border px-6 py-4">
                  <button
                    onClick={() => setShowOrganizeReview(false)}
                    disabled={applyingOrganize}
                    className="rounded-md border border-border px-3 py-1.5 text-[12px] hover:bg-surface"
                  >
                    取消
                  </button>
                  <button
                    onClick={handleApplyOrganize}
                    disabled={
                      applyingOrganize ||
                      (selectedTitleIds.size === 0 && selectedGroupIds.size === 0)
                    }
                    className="rounded-md bg-primary px-3 py-1.5 text-[12px] font-medium text-primary-foreground disabled:opacity-50"
                  >
                    {applyingOrganize ? "应用中..." : "确认应用所选建议"}
                  </button>
                </div>
              </div>
            </div>
          )}
          {showStructureUpgrade && structureUpgradePlan && (
            <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
              <div className="flex max-h-[82vh] w-full max-w-2xl flex-col rounded-xl border border-border bg-card shadow-2xl">
                <div className="border-b border-border px-6 py-4">
                  <div className="text-[16px] font-semibold text-foreground">
                    升级旧文档结构与索引
                  </div>
                  <div className="mt-1 text-[12px] text-muted-foreground">
                    共 {structureUpgradePlan.total_documents} 篇：已升级{" "}
                    {structureUpgradePlan.ready_count}、旧结构 {structureUpgradePlan.legacy_count}
                    、未拆分 {structureUpgradePlan.empty_count}。
                  </div>
                </div>
                <div className="flex-1 overflow-y-auto px-6 py-4">
                  <div className="rounded-lg border border-warning/30 bg-warning/[0.06] px-3 py-2 text-[11px] leading-5 text-warning">
                    本操作只重建结构化 chunk 和 Qdrant
                    索引，不修改正文、标题、标签、锁定状态或云盘原文件。
                    没有历史解析产物的文档会明确标记为“旧正文来源”，不会伪造 ParseArtifact。
                  </div>
                  <div className="mt-4 flex items-center justify-between text-[12px]">
                    <span className="font-medium text-foreground">
                      待升级文档（{structureUpgradePlan.upgradeable_count}）
                    </span>
                    <button
                      onClick={() =>
                        setSelectedUpgradeIds(
                          new Set(
                            structureUpgradePlan.items
                              .filter((item) => item.status !== "ready")
                              .map((item) => item.document_id),
                          ),
                        )
                      }
                      className="text-primary hover:underline"
                    >
                      全部选择
                    </button>
                  </div>
                  <div className="mt-3 space-y-2">
                    {structureUpgradePlan.items
                      .filter((item) => item.status !== "ready")
                      .map((item) => (
                        <label
                          key={item.document_id}
                          className="flex cursor-pointer items-start gap-3 rounded-lg border border-border px-3 py-2.5 hover:bg-surface"
                        >
                          <input
                            className="mt-1"
                            type="checkbox"
                            checked={selectedUpgradeIds.has(item.document_id)}
                            onChange={(event) =>
                              setSelectedUpgradeIds((current) => {
                                const next = new Set(current);
                                if (event.target.checked) next.add(item.document_id);
                                else next.delete(item.document_id);
                                return next;
                              })
                            }
                          />
                          <span className="min-w-0 flex-1">
                            <span className="block truncate text-[12.5px] font-medium text-foreground">
                              {item.title}
                            </span>
                            <span className="mt-0.5 block text-[10.5px] text-muted-foreground">
                              {item.status === "legacy" ? "旧结构" : "尚未拆分"} · 当前{" "}
                              {item.current_chunk_count} 个片段 · v{item.version} ·{" "}
                              {item.has_parse_artifact ? "保留真实解析来源" : "旧正文来源"}
                              {item.locked ? " · 已锁定（正文不变）" : ""}
                            </span>
                          </span>
                          <span className="rounded bg-warning/10 px-1.5 py-0.5 text-[9.5px] text-warning">
                            待升级
                          </span>
                        </label>
                      ))}
                    {structureUpgradePlan.upgradeable_count === 0 && (
                      <div className="rounded-lg border border-success/25 bg-success/5 px-3 py-5 text-center text-[12px] text-success">
                        全部文档都已使用最新可追溯结构。
                      </div>
                    )}
                  </div>
                </div>
                <div className="flex items-center justify-between gap-3 border-t border-border px-6 py-4">
                  <span className="text-[11px] text-muted-foreground">
                    已选择 {selectedUpgradeIds.size} 篇；升级失败的文档会保留旧索引并单独报告。
                  </span>
                  <div className="flex gap-2">
                    <button
                      onClick={() => setShowStructureUpgrade(false)}
                      disabled={upgradingStructures}
                      className="rounded-md border border-border px-3 py-1.5 text-[12px] hover:bg-surface disabled:opacity-50"
                    >
                      取消
                    </button>
                    <button
                      onClick={applyStructureUpgrade}
                      disabled={selectedUpgradeIds.size === 0 || upgradingStructures}
                      className="rounded-md bg-primary px-3 py-1.5 text-[12px] font-medium text-primary-foreground disabled:opacity-50"
                    >
                      {upgradingStructures ? "升级中..." : "确认升级所选文档"}
                    </button>
                  </div>
                </div>
              </div>
            </div>
          )}
          {showPendingReviews && (
            <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
              <div className="w-full max-w-xl rounded-xl border border-border bg-card shadow-2xl">
                <div className="flex items-center justify-between border-b border-border px-5 py-4">
                  <div>
                    <div className="text-[16px] font-semibold">知识审核队列</div>
                    <div className="mt-1 text-[12px] text-muted-foreground">
                      在文档正文下方确认或修改 AI 给出的分类与标签。
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      onClick={confirmAllPendingReviews}
                      disabled={confirmingAllReviews || pendingReviews.length === 0}
                      className="rounded-md bg-primary px-3 py-1.5 text-[12px] font-medium text-primary-foreground disabled:opacity-50"
                    >
                      {confirmingAllReviews
                        ? "审核中..."
                        : `全部审核通过（${pendingReviews.length}）`}
                    </button>
                    <button
                      onClick={() => setShowPendingReviews(false)}
                      disabled={confirmingAllReviews}
                      className="text-muted-foreground hover:text-foreground disabled:opacity-50"
                    >
                      关闭
                    </button>
                  </div>
                </div>
                <div className="max-h-[55vh] overflow-y-auto p-4 space-y-2">
                  {pendingReviews.map((item) => (
                    <button
                      key={item.id}
                      onClick={() => {
                        const doc = docs.find((x) => x.id === item.id);
                        if (doc) setActive(doc);
                        setShowPendingReviews(false);
                      }}
                      className="flex w-full items-center gap-3 rounded-lg border border-border px-3 py-2.5 text-left hover:bg-surface"
                    >
                      <span className="min-w-0 flex-1 truncate text-[13px] font-medium">
                        {item.title}
                      </span>
                      <span className="rounded bg-surface-2 px-1.5 py-0.5 text-[10px] text-muted-foreground">
                        {item.category}
                      </span>
                      <span className="text-[11px] text-gold">去确认</span>
                    </button>
                  ))}
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
