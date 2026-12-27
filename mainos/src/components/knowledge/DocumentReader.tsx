import { useEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import rehypeRaw from "rehype-raw";
import { cn } from "@/lib/utils";
import { useAuth } from "@/lib/auth/AuthProvider";
import {
  canRestoreDocumentVersion,
  confirmDocumentVersionRestore,
  docAPI,
  orgAPI,
  documentEvidenceState,
  projectAPI,
  workflowAPI,
  type Document as ApiDocument,
  type DocumentVersion,
  type Folder as ApiFolder,
  type ParseArtifact,
  type Project,
  type DocumentStructure,
  type DocumentRelation,
  type DocumentVisibility,
  type Member,
  type AIContentPolicy,
  type DocumentProcessingState,
} from "@/lib/api/client";
import { contentPolicyBadge } from "@/lib/local-source-capability";
import { CommentSection } from "./CommentSection";
import { MarkdownEditor } from "@/components/editor/MarkdownEditor";
import { Markdown } from "@/components/ui/Markdown";
import { OrganizePanel } from "./OrganizePanel";
import { ReaderToolbar } from "./ReaderToolbar";
import { findReaderSourceTarget, readerSourceLines } from "./reader-source-position";
import type { OrganizeGroup, OrganizePlan } from "@/lib/api/client";
import {
  Star,
  MoreHorizontal,
  Share2,
  MessageSquare,
  History,
  Sparkles,
  ChevronRight,
  ListTree,
  Edit3,
  Save,
  X,
  Check,
  Lock,
  LockOpen,
  Tag,
  Trash2,
  Blocks,
  RefreshCw,
  AlertCircle,
  Link2,
  CheckCircle2,
  CircleX,
  ShieldCheck,
} from "lucide-react";
import { toast } from "sonner";

type Heading = { level: number; text: string; id: string };

function slug(text: string, idx: number) {
  return `h-${idx}-${
    text
      .replace(/\s+/g, "-")
      .replace(/[^\p{L}\p{N}-]/gu, "")
      .slice(0, 24) || "sec"
  }`;
}

function compactEvidenceId(value: string | null): string {
  return value ? value.slice(0, 8) : "无";
}

function evidenceWarning(value: unknown): string {
  if (typeof value === "string") return value;
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

const RELATION_META = {
  support: { label: "相互印证", className: "border-success/30 bg-success/[0.06] text-success" },
  complementary: {
    label: "内容互补",
    className: "border-primary/30 bg-primary/[0.05] text-primary",
  },
  contradiction: {
    label: "存在矛盾",
    className: "border-destructive/30 bg-destructive/[0.06] text-destructive",
  },
  duplicate: { label: "内容重复", className: "border-warning/30 bg-warning/[0.06] text-warning" },
} as const;

export function DocumentReader({
  doc,
  folders = [],
  onContentUpdate,
  organizePlan = null,
  organizing = false,
  onConfirmGroup,
  onIgnoreGroup,
  onCloseOrganize,
  titleSuggestion,
  onAcceptTitle,
  onDeleted,
  onOpenDocument,
  sourcePosition,
}: {
  doc: ApiDocument;
  folders?: ApiFolder[];
  onContentUpdate?: (doc: ApiDocument) => void;
  organizePlan?: OrganizePlan | null;
  organizing?: boolean;
  onConfirmGroup?: (group: OrganizeGroup) => void;
  onIgnoreGroup?: (groupId: string) => void;
  onCloseOrganize?: () => void;
  titleSuggestion?: string;
  onAcceptTitle?: (title: string) => void;
  onDeleted?: (docId: string) => void;
  onOpenDocument?: (docId: string) => void;
  sourcePosition?: string;
}) {
  const { user, org, role, permissions } = useAuth();
  const canWrite = permissions?.can_write !== false;
  const canManage = permissions?.can_manage !== false;
  const scrollRef = useRef<HTMLDivElement>(null);
  const [activeId, setActiveId] = useState<string>("");
  const [sourcePositionMissing, setSourcePositionMissing] = useState(false);
  const [isEditing, setIsEditing] = useState(false);
  const [editContent, setEditContent] = useState(doc.content || "");
  const [saving, setSaving] = useState(false);
  const [selectedFolderId, setSelectedFolderId] = useState(doc.folder_id || "");
  const [labels, setLabels] = useState<string[]>(
    Array.isArray(doc.tags?.labels) ? doc.tags.labels : [],
  );
  const [newLabel, setNewLabel] = useState("");
  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState("");
  const [runningWorkflow, setRunningWorkflow] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [structure, setStructure] = useState<DocumentStructure | null>(null);
  const [structureLoading, setStructureLoading] = useState(false);
  const [structureRebuilding, setStructureRebuilding] = useState(false);
  const [relations, setRelations] = useState<DocumentRelation[]>([]);
  const [relationsLoading, setRelationsLoading] = useState(false);
  const [relationsAnalyzing, setRelationsAnalyzing] = useState(false);
  const [reviewingRelationId, setReviewingRelationId] = useState<string | null>(null);
  const [contentPolicyBusy, setContentPolicyBusy] = useState(false);
  const [members, setMembers] = useState<Member[]>([]);
  const [visibility, setVisibility] = useState<DocumentVisibility>(doc.visibility);
  const [allowedUserIds, setAllowedUserIds] = useState<string[]>(doc.allowed_user_ids);
  const [accessBusy, setAccessBusy] = useState(false);
  const [showEvidencePanel, setShowEvidencePanel] = useState(false);
  const [versions, setVersions] = useState<DocumentVersion[]>([]);
  const [versionsLoading, setVersionsLoading] = useState(false);
  const [versionsError, setVersionsError] = useState<string | null>(null);
  const [parseArtifacts, setParseArtifacts] = useState<ParseArtifact[]>([]);
  const [parseArtifactsLoading, setParseArtifactsLoading] = useState(false);
  const [parseArtifactsError, setParseArtifactsError] = useState<string | null>(null);
  const [restoringVersionId, setRestoringVersionId] = useState<string | null>(null);
  const [processing, setProcessing] = useState<DocumentProcessingState | null>(
    doc.processing ?? null,
  );
  const [processingRetrying, setProcessingRetrying] = useState(false);
  const isLocked = Boolean(doc.tags?.locked);
  const sourceReadOnly = Boolean(doc.tags?.source_read_only);
  const canEditAccess =
    canWrite &&
    Boolean(user) &&
    (doc.uploaded_by === user?.id || role === "owner" || role === "admin");
  const noCloudBadge = contentPolicyBadge(doc.ai_content_policy, doc.effective_ai_content_policy);

  const headings = useMemo<Heading[]>(() => {
    const lines = (doc.content || "").split("\n");
    const out: Heading[] = [];
    let i = 0;
    let inCode = false;
    for (const raw of lines) {
      if (raw.startsWith("```")) inCode = !inCode;
      if (inCode) continue;
      const m = raw.match(/^(#{1,3})\s+(.*)$/);
      if (m) {
        const text = m[2].trim();
        out.push({ level: m[1].length, text, id: slug(text, i++) });
      }
    }
    return out;
  }, [doc.content]);

  useEffect(() => {
    setEditContent(doc.content || "");
    setSelectedFolderId(doc.folder_id || "");
    setLabels(Array.isArray(doc.tags?.labels) ? doc.tags.labels : []);
    setNewLabel("");
    setVisibility(doc.visibility);
    setAllowedUserIds(doc.allowed_user_ids);
    setShowEvidencePanel(false);
    if (sourceReadOnly) setIsEditing(false);
  }, [
    doc.allowed_user_ids,
    doc.content,
    doc.folder_id,
    doc.id,
    doc.tags,
    doc.visibility,
    sourceReadOnly,
  ]);

  useEffect(() => {
    if (!org || !canEditAccess) {
      setMembers([]);
      return;
    }
    let cancelled = false;
    void orgAPI
      .members(org.id)
      .then((items) => {
        if (!cancelled) setMembers(items);
      })
      .catch(() => {
        if (!cancelled) setMembers([]);
      });
    return () => {
      cancelled = true;
    };
  }, [canEditAccess, org]);

  useEffect(() => {
    if (!org || !showEvidencePanel) return;
    let cancelled = false;
    setVersionsLoading(true);
    setVersionsError(null);
    setParseArtifactsLoading(true);
    setParseArtifactsError(null);

    void docAPI
      .listVersions(org.id, doc.id)
      .then((items) => {
        if (!cancelled) setVersions(items);
      })
      .catch((error) => {
        if (!cancelled) {
          setVersions([]);
          setVersionsError(error instanceof Error ? error.message : "读取版本记录失败");
        }
      })
      .finally(() => {
        if (!cancelled) setVersionsLoading(false);
      });

    void docAPI
      .parseArtifacts(org.id, doc.id)
      .then((items) => {
        if (!cancelled) setParseArtifacts(items);
      })
      .catch((error) => {
        if (!cancelled) {
          setParseArtifacts([]);
          setParseArtifactsError(error instanceof Error ? error.message : "读取解析来源失败");
        }
      })
      .finally(() => {
        if (!cancelled) setParseArtifactsLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [doc.id, doc.updated_at, org, showEvidencePanel]);

  useEffect(() => {
    if (!org) return;
    projectAPI
      .list(org.id)
      .then((items) => {
        setProjects(items);
        setSelectedProjectId((current) => current || items[0]?.id || "");
      })
      .catch(() => {});
  }, [org]);

  useEffect(() => {
    if (!org) return;
    let cancelled = false;
    setStructureLoading(true);
    docAPI
      .structure(org.id, doc.id)
      .then((result) => {
        if (!cancelled) setStructure(result);
      })
      .catch(() => {
        if (!cancelled) setStructure(null);
      })
      .finally(() => {
        if (!cancelled) setStructureLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [doc.id, doc.updated_at, org]);

  useEffect(() => {
    setProcessing(doc.processing ?? null);
    if (!org) return;
    let cancelled = false;
    let timer: number | undefined;
    const refresh = async () => {
      try {
        const state = await docAPI.processing(org.id, doc.id);
        if (cancelled) return;
        setProcessing(state);
        if (state.status === "processing") {
          timer = window.setTimeout(() => void refresh(), 1500);
        }
      } catch {
        // The document remains usable even when status polling is degraded.
      }
    };
    void refresh();
    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [doc.id, doc.processing, org]);

  useEffect(() => {
    if (!org) return;
    let cancelled = false;
    setRelationsLoading(true);
    docAPI
      .relations(org.id, doc.id)
      .then((result) => {
        if (!cancelled) setRelations(result);
      })
      .catch(() => {
        if (!cancelled) setRelations([]);
      })
      .finally(() => {
        if (!cancelled) setRelationsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [doc.id, doc.updated_at, org]);

  const handleUpdateClassification = async () => {
    if (!org) return;
    setSaving(true);
    try {
      const updated = await docAPI.update(org.id, doc.id, {
        folder_id: selectedFolderId || undefined,
        tags: {
          ...(doc.tags || {}),
          labels,
          confirmed: true,
        },
      });
      toast.success("分类已更新");
      onContentUpdate?.(updated);
    } catch {
      toast.error("分类更新失败");
    } finally {
      setSaving(false);
    }
  };

  const addLabel = () => {
    const value = newLabel.trim();
    if (value && !labels.includes(value)) setLabels((current) => [...current, value]);
    setNewLabel("");
  };

  const handleGenerateTasks = async () => {
    if (!org || !selectedProjectId) return;
    setRunningWorkflow(true);
    try {
      const run = await workflowAPI.runMeetingSummary(org.id, {
        document_id: doc.id,
        project_id: selectedProjectId,
      });
      toast.success(`已生成 ${run.result_tasks?.length || 0} 个任务`);
    } catch (e: any) {
      toast.error(e?.message || "任务生成失败");
    } finally {
      setRunningWorkflow(false);
    }
  };

  useEffect(() => {
    setSourcePositionMissing(false);
    if (!sourcePosition || isEditing) return;
    const body = scrollRef.current?.querySelector<HTMLElement>(".markdown-body");
    const target = body ? findReaderSourceTarget(body, sourcePosition) : null;
    if (!target) {
      setSourcePositionMissing(true);
      return;
    }
    target.scrollIntoView({ block: "center" });
    target.setAttribute("tabindex", "-1");
    target.focus({ preventScroll: true });
    return () => target.removeAttribute("tabindex");
  }, [doc.id, doc.content, sourcePosition, isEditing]);

  useEffect(() => {
    const root = scrollRef.current;
    if (!root) return;
    const els = headings
      .map((h) => root.querySelector<HTMLElement>(`[data-hid="${h.id}"]`))
      .filter((e): e is HTMLElement => !!e);
    const io = new IntersectionObserver(
      (entries) => {
        const visible = entries
          .filter((e) => e.isIntersecting)
          .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
        if (visible[0]) setActiveId(visible[0].target.getAttribute("data-hid") || "");
      },
      { root, rootMargin: "-10% 0px -70% 0px", threshold: 0 },
    );
    els.forEach((el) => io.observe(el));
    return () => io.disconnect();
  }, [headings]);

  const handleSave = async () => {
    if (!org || sourceReadOnly) return;
    setSaving(true);
    try {
      const updated = await docAPI.update(org.id, doc.id, { content: editContent });
      toast.success("文档已保存");
      setIsEditing(false);
      if (onContentUpdate) {
        onContentUpdate(updated);
      }
    } catch (err) {
      toast.error("保存失败");
    } finally {
      setSaving(false);
    }
  };

  const handleCancel = () => {
    setEditContent(doc.content || "");
    setIsEditing(false);
  };

  const handleToggleLock = async () => {
    if (!org) return;
    setSaving(true);
    try {
      const updated = await docAPI.setLocked(org.id, doc.id, !isLocked, doc.tags || {});
      toast.success(updated.tags?.locked ? "文档已锁定" : "文档已解锁");
      onContentUpdate?.(updated);
    } catch (err: any) {
      toast.error(err?.message || "更新锁定状态失败");
    } finally {
      setSaving(false);
    }
  };

  const handleContentPolicyChange = async (policy: AIContentPolicy) => {
    if (!org || !canManage || isLocked || policy === doc.ai_content_policy) return;
    setContentPolicyBusy(true);
    try {
      const updated = await docAPI.updateAIContentPolicy(org.id, doc.id, policy);
      onContentUpdate?.(updated);
      toast.success(policy === "local_only" ? "已设为永不外发" : "AI 数据边界已更新");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "更新 AI 数据边界失败");
    } finally {
      setContentPolicyBusy(false);
    }
  };

  const handleSaveAccess = async () => {
    if (!org || !canEditAccess || isLocked) return;
    setAccessBusy(true);
    try {
      const updated = await docAPI.update(org.id, doc.id, {
        visibility,
        allowed_user_ids: visibility === "private" ? allowedUserIds : [],
      });
      onContentUpdate?.(updated);
      toast.success("文档访问权限已更新");
    } catch (error) {
      setVisibility(doc.visibility);
      setAllowedUserIds(doc.allowed_user_ids);
      toast.error(error instanceof Error ? error.message : "更新文档访问权限失败");
    } finally {
      setAccessBusy(false);
    }
  };

  const handleDelete = async () => {
    if (!org || isLocked || deleting) return;
    if (!window.confirm(`确定删除「${doc.title}」吗？文档会进入回收站，可稍后恢复。`)) return;
    setDeleting(true);
    try {
      await docAPI.delete(org.id, doc.id);
      toast.success("文档已删除");
      onDeleted?.(doc.id);
    } catch (err: any) {
      toast.error(err?.message || "删除失败");
    } finally {
      setDeleting(false);
    }
  };

  const handleRestoreVersion = async (version: DocumentVersion) => {
    if (!org || restoringVersionId) return;
    setRestoringVersionId(version.id);
    try {
      const outcome = await confirmDocumentVersionRestore({
        allowed: canRestoreDocumentVersion(
          canWrite,
          isLocked,
          sourceReadOnly,
          doc.version,
          version.version,
        ),
        confirm: () =>
          window.confirm(
            `恢复到 v${version.version}？当前内容会先保存为新历史版本，恢复后文档版本号会继续递增。`,
          ),
        restore: () => docAPI.restoreVersion(org.id, doc.id, version.id),
        onRestored: (updated) => onContentUpdate?.(updated),
      });
      if (outcome.status !== "restored") return;
      const updated = outcome.value;
      toast.success(`已恢复 v${version.version}，当前版本为 v${updated.version}`);
      try {
        setVersions(await docAPI.listVersions(org.id, doc.id));
        setVersionsError(null);
      } catch (error) {
        setVersionsError(error instanceof Error ? error.message : "刷新版本记录失败");
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "恢复版本失败");
    } finally {
      setRestoringVersionId(null);
    }
  };

  const openEvidencePanel = () => {
    setVersions([]);
    setVersionsError(null);
    setVersionsLoading(true);
    setParseArtifacts([]);
    setParseArtifactsError(null);
    setParseArtifactsLoading(true);
    setShowEvidencePanel(true);
  };

  const handleRebuildStructure = async () => {
    if (!org || structureRebuilding) return;
    setStructureRebuilding(true);
    try {
      const rebuilt = await docAPI.rebuildStructure(org.id, doc.id);
      setStructure(rebuilt);
      toast.success(`已重建文档结构，共 ${rebuilt.chunk_count} 个知识片段`);
      onContentUpdate?.({ ...doc, chunk_count: rebuilt.chunk_count, is_processed: true });
    } catch (error: any) {
      toast.error(error?.message || "重建文档结构失败");
    } finally {
      setStructureRebuilding(false);
    }
  };

  const handleAnalyzeRelations = async () => {
    if (!org || relationsAnalyzing) return;
    setRelationsAnalyzing(true);
    try {
      const result = await docAPI.analyzeRelations(org.id, doc.id);
      setRelations(result);
      toast.success(
        result.length ? `发现 ${result.length} 条文档关系，等待审核` : "未发现有充分证据的文档关系",
      );
    } catch (error: any) {
      toast.error(error?.message || "文档关系分析失败");
    } finally {
      setRelationsAnalyzing(false);
    }
  };

  const handleRetryProcessing = async () => {
    if (!org || processingRetrying) return;
    setProcessingRetrying(true);
    try {
      const state = await docAPI.retryProcessing(org.id, doc.id);
      setProcessing(state);
      toast.success("已重新提交文档处理任务");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "重试失败");
    } finally {
      setProcessingRetrying(false);
    }
  };

  const handleReviewRelation = async (
    relation: DocumentRelation,
    status: "confirmed" | "dismissed",
  ) => {
    if (!org || reviewingRelationId) return;
    setReviewingRelationId(relation.id);
    try {
      const updated = await docAPI.reviewRelation(org.id, doc.id, relation.id, status);
      setRelations((current) => current.map((item) => (item.id === updated.id ? updated : item)));
      toast.success(status === "confirmed" ? "关系已确认" : "关系已忽略");
    } catch (error: any) {
      toast.error(error?.message || "关系审核失败");
    } finally {
      setReviewingRelationId(null);
    }
  };

  let hIdx = 0;
  const nextId = () => {
    const h = headings[hIdx];
    hIdx++;
    return h?.id;
  };

  const wordCount = doc.content ? doc.content.length : 0;
  const readTime = Math.max(1, Math.round(wordCount / 600));
  const versionsState = documentEvidenceState(versionsLoading, versionsError, versions.length);
  const parseArtifactsState = documentEvidenceState(
    parseArtifactsLoading,
    parseArtifactsError,
    parseArtifacts.length,
  );

  return (
    <div className="flex flex-1 min-w-0 min-h-0">
      {/* Reader */}
      <div ref={scrollRef} className="flex-1 min-w-0 overflow-y-auto">
        {/* Breadcrumb */}
        <div className="sticky top-0 z-10 border-b border-border bg-background/85 backdrop-blur px-8 py-3 flex items-center gap-2 text-[12px] text-muted-foreground">
          <span>知识库</span>
          <ChevronRight className="h-3 w-3" />
          <span className="text-foreground font-medium truncate">{doc.title}.md</span>
          <div className="ml-auto flex items-center gap-1">
            <ActionBtn>
              <Star className="h-3.5 w-3.5" />
            </ActionBtn>
            <ActionBtn>
              <Share2 className="h-3.5 w-3.5" />
            </ActionBtn>
            <button
              type="button"
              onClick={openEvidencePanel}
              title="版本与解析来源"
              aria-label="查看版本与解析来源"
              className="flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground transition hover:bg-surface-2 hover:text-foreground"
            >
              <History className="h-3.5 w-3.5" />
            </button>
            {canWrite && !isEditing && !isLocked && !sourceReadOnly ? (
              <button
                onClick={() => setIsEditing(true)}
                className="ml-1 inline-flex items-center gap-1 rounded-md bg-primary px-2.5 py-1 text-[11.5px] font-medium text-primary-foreground hover:opacity-90"
              >
                <Edit3 className="h-3 w-3" /> 编辑
              </button>
            ) : canWrite && isEditing && !isLocked && !sourceReadOnly ? (
              <>
                <button
                  onClick={handleCancel}
                  className="ml-1 inline-flex items-center gap-1 rounded-md border border-border px-2.5 py-1 text-[11.5px] font-medium text-foreground hover:bg-muted"
                  disabled={saving}
                >
                  <X className="h-3 w-3" /> 取消
                </button>
                <button
                  onClick={handleSave}
                  className="ml-1 inline-flex items-center gap-1 rounded-md bg-primary px-2.5 py-1 text-[11.5px] font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
                  disabled={saving}
                >
                  {saving ? (
                    <Save className="h-3 w-3 animate-pulse" />
                  ) : (
                    <Check className="h-3 w-3" />
                  )}
                  {saving ? "保存中..." : "保存"}
                </button>
              </>
            ) : null}
            {canWrite && (
              <button
                onClick={handleToggleLock}
                disabled={saving}
                title={isLocked ? "点击解锁文档" : "点击锁定文档"}
                className={cn(
                  "ml-1 inline-flex items-center gap-1 rounded-md border px-2.5 py-1 text-[11.5px] font-medium transition disabled:opacity-50",
                  isLocked
                    ? "border-destructive/40 bg-destructive/10 text-destructive"
                    : "border-success/40 bg-success/10 text-success",
                )}
              >
                {isLocked ? <Lock className="h-3 w-3" /> : <LockOpen className="h-3 w-3" />}
                {isLocked ? "解锁" : "锁定"}
              </button>
            )}
            {canWrite && !isLocked && (
              <button
                onClick={handleDelete}
                disabled={saving || deleting}
                title="删除文档"
                className="ml-1 inline-flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground transition hover:bg-destructive/10 hover:text-destructive disabled:opacity-50"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            )}
            <ActionBtn>
              <MoreHorizontal className="h-3.5 w-3.5" />
            </ActionBtn>
          </div>
        </div>

        <article className="mx-auto max-w-[900px] px-5 py-6 sm:px-8 lg:px-12">
          <div className="flex flex-wrap items-center gap-2 mb-3">
            <span className="inline-flex items-center gap-1 rounded-full bg-gold/15 text-[oklch(0.42_0.10_60)] px-2 py-0.5 text-[10.5px] font-medium">
              内部文件
            </span>
            <span className="inline-flex items-center gap-1 rounded-full bg-success/10 text-success px-2 py-0.5 text-[10.5px] font-medium">
              {doc.is_processed ? "已发布" : "草稿"}
            </span>
            {noCloudBadge && (
              <span className="inline-flex items-center gap-1 rounded-full border border-gold/30 bg-gold/10 px-2 py-0.5 text-[10.5px] font-medium text-gold">
                <ShieldCheck className="h-3 w-3" /> {noCloudBadge}
              </span>
            )}
            {isEditing && (
              <span className="inline-flex items-center gap-1 rounded-full bg-primary/10 text-primary px-2 py-0.5 text-[10.5px] font-medium">
                <Edit3 className="h-3 w-3" /> 编辑模式
              </span>
            )}
          </div>

          <div className="flex items-center gap-2">
            <h1 className="font-display text-[40px] leading-[1.15] tracking-tight text-foreground">
              {doc.title}
            </h1>
            {isLocked ? (
              <Lock className="h-5 w-5 shrink-0 text-destructive" />
            ) : (
              <LockOpen className="h-5 w-5 shrink-0 text-success" />
            )}
          </div>
          {isLocked && (
            <div className="mt-3 inline-flex items-center gap-1.5 rounded-md border border-destructive/30 bg-destructive/10 px-2.5 py-1.5 text-[11.5px] text-destructive">
              <Lock className="h-3.5 w-3.5" />
              已锁定：AI 与所有成员均无法修改
            </div>
          )}
          {titleSuggestion && titleSuggestion !== doc.title && !isLocked && (
            <div className="mt-3 flex items-center gap-2 rounded-lg border border-gold/30 bg-gold/[0.06] px-3 py-2 text-[12px]">
              <Sparkles className="h-3.5 w-3.5 text-gold" />
              <span className="text-muted-foreground">AI 建议标题：</span>
              <span className="font-medium text-foreground">{titleSuggestion}</span>
              <button
                onClick={() => onAcceptTitle?.(titleSuggestion)}
                className="ml-auto text-gold hover:underline"
              >
                采用
              </button>
            </div>
          )}

          <div className="mt-3 overflow-x-auto whitespace-nowrap text-[11px] text-muted-foreground">
            更新于 {new Date(doc.updated_at).toLocaleDateString()} · {wordCount.toLocaleString()} 字
            · 阅读约 {readTime} 分钟 · v{doc.version}
          </div>

          {processing && processing.status !== "ready" && (
            <div className="mt-4 flex items-center gap-2 rounded-lg border border-warning/30 bg-warning/[0.06] px-3 py-2.5 text-[12px] text-foreground">
              {processing.status === "processing" ? (
                <RefreshCw className="h-4 w-4 shrink-0 animate-spin text-warning" />
              ) : (
                <AlertCircle className="h-4 w-4 shrink-0 text-warning" />
              )}
              <div className="min-w-0 flex-1">
                <div className="font-medium">
                  {processing.status === "processing" && "原文件或正文已保存，正在处理"}
                  {processing.status === "parse_failed" && "原文件已保存，但未能解析为 Markdown"}
                  {processing.status === "index_pending" && "正文已保存，等待索引服务恢复"}
                  {processing.status === "index_failed" && "正文已保存，但索引建立失败"}
                </div>
                {processing.error_code && (
                  <div className="mt-0.5 text-[10.5px] text-muted-foreground">
                    错误码：{processing.error_code}
                  </div>
                )}
              </div>
              {processing.retryable && (
                <button
                  type="button"
                  onClick={() => void handleRetryProcessing()}
                  disabled={processingRetrying}
                  className="inline-flex items-center gap-1 rounded-md border border-warning/30 bg-background px-2.5 py-1.5 text-[11px] font-medium hover:bg-warning/10 disabled:opacity-50"
                >
                  <RefreshCw className={cn("h-3 w-3", processingRetrying && "animate-spin")} />
                  重试
                </button>
              )}
            </div>
          )}

          {sourcePositionMissing && (
            <p role="status" className="mt-3 text-[11.5px] text-warning">
              已打开原文，但未找到指定来源位置；内容可能已更新。
            </p>
          )}

          <ReaderToolbar
            key={`reader-toolbar-${doc.id}`}
            panels={{
              access: {
                summary:
                  doc.visibility === "organization"
                    ? "组织内成员"
                    : `仅指定成员 · 另授权 ${doc.allowed_user_ids.length} 人`,
                content: (
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <div className="inline-flex items-center gap-1.5 text-[12px] font-medium text-foreground">
                        <ShieldCheck className="h-3.5 w-3.5 text-primary" />
                        文档访问权限
                      </div>
                      {canEditAccess ? (
                        <>
                          <select
                            aria-label="文档访问范围"
                            value={visibility}
                            onChange={(event) =>
                              setVisibility(event.target.value as DocumentVisibility)
                            }
                            disabled={accessBusy || isLocked}
                            className="h-8 rounded-md border border-border bg-background px-2 text-[11.5px] outline-none focus:border-primary disabled:opacity-50"
                          >
                            <option value="organization">组织内成员</option>
                            <option value="private">仅指定成员</option>
                          </select>
                          {visibility === "private" && (
                            <div className="flex flex-1 flex-wrap items-center gap-2">
                              {members
                                .filter((member) => member.user_id !== doc.uploaded_by)
                                .map((member) => (
                                  <label
                                    key={member.user_id}
                                    className="inline-flex items-center gap-1.5 rounded-md border border-border bg-background px-2 py-1 text-[11px] text-muted-foreground"
                                  >
                                    <input
                                      type="checkbox"
                                      aria-label={`授权 ${member.full_name || member.email || member.user_id}`}
                                      checked={allowedUserIds.includes(member.user_id)}
                                      disabled={accessBusy || isLocked}
                                      onChange={(event) =>
                                        setAllowedUserIds((current) =>
                                          event.target.checked
                                            ? [...new Set([...current, member.user_id])]
                                            : current.filter((id) => id !== member.user_id),
                                        )
                                      }
                                    />
                                    {member.full_name || member.email || "未命名成员"}
                                  </label>
                                ))}
                            </div>
                          )}
                          <button
                            type="button"
                            onClick={handleSaveAccess}
                            disabled={
                              accessBusy ||
                              isLocked ||
                              (visibility === doc.visibility &&
                                JSON.stringify(allowedUserIds) ===
                                  JSON.stringify(doc.allowed_user_ids))
                            }
                            className="ml-auto rounded-md bg-primary px-3 py-1.5 text-[11.5px] font-medium text-primary-foreground disabled:opacity-50"
                          >
                            {accessBusy ? "保存中…" : "保存访问权限"}
                          </button>
                        </>
                      ) : (
                        <span className="text-[11px] text-muted-foreground">
                          {doc.visibility === "organization"
                            ? "组织内成员可访问"
                            : "仅上传者与指定成员可访问"}
                        </span>
                      )}
                    </div>
                    {doc.visibility === "private" && (
                      <div className="mt-1.5 text-[10.5px] text-muted-foreground">
                        上传者与组织所有者/管理员始终可访问；当前另授权{" "}
                        {doc.allowed_user_ids.length} 人。
                      </div>
                    )}
                  </div>
                ),
              },
              classification: {
                summary: `${folders.find((folder) => folder.id === doc.folder_id)?.name || "未分类"} · ${Array.isArray(doc.tags?.labels) ? doc.tags.labels.length : 0} 个标签${doc.tags?.confirmed ? "" : " · 待确认"}`,
                content:
                  folders.length > 0 && org && canWrite ? (
                    <div className="flex flex-wrap items-center gap-2">
                      <div className="inline-flex items-center gap-1.5 text-[12px] font-medium text-warning">
                        <Tag className="h-3.5 w-3.5" />
                        {doc.tags?.confirmed ? "分类和标签" : "标签待确认"}
                      </div>
                      <select
                        aria-label="文档分类"
                        value={selectedFolderId}
                        onChange={(e) => setSelectedFolderId(e.target.value)}
                        disabled={saving || isLocked}
                        className="h-8 min-w-[130px] rounded-md border border-border bg-surface px-2 text-[12px] outline-none focus:border-primary disabled:opacity-50"
                      >
                        {folders.map((f) => (
                          <option key={f.id} value={f.id}>
                            {f.name}
                          </option>
                        ))}
                      </select>
                      <div className="flex min-w-0 basis-[220px] flex-1 flex-wrap items-center gap-1.5 rounded-md border border-border bg-surface px-2 py-1.5">
                        {labels.map((label) => (
                          <span
                            key={label}
                            className="inline-flex items-center gap-1 rounded bg-primary/10 px-1.5 py-0.5 text-[10.5px] text-primary"
                          >
                            #{label}
                            <button
                              disabled={saving || isLocked}
                              onClick={() =>
                                setLabels((current) => current.filter((item) => item !== label))
                              }
                              title={`删除标签 ${label}`}
                              className="rounded hover:bg-primary/15"
                            >
                              <X className="h-3 w-3" />
                            </button>
                          </span>
                        ))}
                        <input
                          aria-label="添加标签"
                          disabled={saving || isLocked}
                          value={newLabel}
                          onChange={(e) => setNewLabel(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") {
                              e.preventDefault();
                              addLabel();
                            }
                          }}
                          onBlur={addLabel}
                          placeholder="添加标签"
                          className="h-5 min-w-[78px] flex-1 bg-transparent px-1 text-[11px] outline-none placeholder:text-muted-foreground"
                        />
                      </div>
                      <button
                        onClick={handleUpdateClassification}
                        disabled={
                          saving ||
                          isLocked ||
                          (selectedFolderId === (doc.folder_id || "") &&
                            JSON.stringify(labels) ===
                              JSON.stringify(
                                Array.isArray(doc.tags?.labels) ? doc.tags.labels : [],
                              ) &&
                            doc.tags?.confirmed === true)
                        }
                        className="rounded-md bg-primary px-3 py-1.5 text-[11.5px] font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
                      >
                        {saving ? "保存中..." : doc.tags?.confirmed ? "修改标签" : "确认标签"}
                      </button>
                    </div>
                  ) : (
                    <div className="text-[11.5px] text-muted-foreground">
                      {folders.find((folder) => folder.id === doc.folder_id)?.name || "未分类"}
                      {labels.length > 0
                        ? ` · ${labels.map((label) => `#${label}`).join(" ")}`
                        : " · 暂无标签"}
                    </div>
                  ),
              },
              policy: {
                summary:
                  doc.ai_content_policy === "inherit"
                    ? `继承文件夹 · ${noCloudBadge || "允许云端 AI"}`
                    : noCloudBadge || "允许云端 AI",
                content: (
                  <div className="flex flex-wrap items-center gap-2 text-[11.5px] text-muted-foreground">
                    <ShieldCheck className="h-3.5 w-3.5 text-primary" />
                    <span>AI 数据边界</span>
                    {canManage ? (
                      <select
                        aria-label="AI 数据边界"
                        value={doc.ai_content_policy}
                        onChange={(event) =>
                          handleContentPolicyChange(event.target.value as AIContentPolicy)
                        }
                        disabled={contentPolicyBusy || isLocked}
                        className="h-8 rounded-md border border-border bg-surface px-2 text-[11.5px] outline-none focus-visible:ring-2 focus-visible:ring-ring/30 disabled:opacity-50"
                      >
                        <option value="inherit">继承文件夹边界</option>
                        <option value="allow_cloud">允许云端 AI</option>
                        <option value="local_only">永不外发</option>
                      </select>
                    ) : (
                      <span>{noCloudBadge || "允许云端 AI"}</span>
                    )}
                  </div>
                ),
              },
              relations: {
                summary: relationsAnalyzing
                  ? "分析中…"
                  : relationsLoading
                    ? "读取中…"
                    : relations.length
                      ? `${relations.length} 条关联 · ${relations.filter((relation) => relation.status === "pending" && !relation.stale).length} 条待审核`
                      : "尚未分析",
                content: !isEditing ? (
                  <section>
                    <div className="flex flex-wrap items-center gap-3">
                      <div className="flex min-w-0 flex-1 items-center gap-2">
                        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                          <Link2 className="h-4 w-4" />
                        </div>
                        <div className="min-w-0">
                          <div className="text-[13px] font-semibold text-foreground">
                            跨文档关联
                          </div>
                          <div className="text-[10.5px] text-muted-foreground">
                            AI 只根据真实知识片段识别关系，确认前不会用于自动决策
                          </div>
                        </div>
                      </div>
                      {canWrite && (
                        <button
                          type="button"
                          onClick={handleAnalyzeRelations}
                          disabled={relationsAnalyzing || structure?.status === "empty"}
                          className="inline-flex items-center gap-1.5 rounded-md border border-primary/25 bg-primary/5 px-3 py-1.5 text-[11.5px] font-medium text-primary hover:bg-primary/10 disabled:opacity-50"
                        >
                          <Sparkles
                            className={cn("h-3.5 w-3.5", relationsAnalyzing && "animate-pulse")}
                          />
                          {relationsAnalyzing
                            ? "分析中…"
                            : relations.length
                              ? "重新分析"
                              : "分析文档关联"}
                        </button>
                      )}
                    </div>

                    {relationsLoading ? (
                      <div className="mt-4 flex items-center gap-2 text-[11px] text-muted-foreground">
                        <RefreshCw className="h-3.5 w-3.5 animate-spin" /> 读取关系…
                      </div>
                    ) : relations.length > 0 ? (
                      <div className="mt-4 flex gap-3 overflow-x-auto pb-1">
                        {relations.map((relation) => {
                          const meta = RELATION_META[relation.relation_type];
                          const evidence = relation.evidence[0];
                          return (
                            <div
                              key={relation.id}
                              className={cn(
                                "w-[310px] shrink-0 rounded-lg border border-border bg-background p-3",
                                relation.status === "dismissed" && "opacity-55",
                              )}
                            >
                              <div className="flex items-start justify-between gap-2">
                                <button
                                  type="button"
                                  onClick={() => onOpenDocument?.(relation.related_document_id)}
                                  className="min-w-0 truncate text-left text-[12.5px] font-semibold text-foreground hover:text-primary"
                                  title={relation.related_document_title}
                                >
                                  {relation.related_document_title}
                                </button>
                                <span
                                  className={cn(
                                    "shrink-0 rounded border px-1.5 py-0.5 text-[9.5px]",
                                    meta.className,
                                  )}
                                >
                                  {meta.label}
                                </span>
                              </div>
                              <div className="mt-2 text-[11px] leading-5 text-muted-foreground">
                                {relation.summary}
                              </div>
                              <div className="mt-2 flex items-center gap-2 text-[9.5px] text-muted-foreground">
                                <span>置信度 {Math.round(relation.confidence * 100)}%</span>
                                <span>·</span>
                                <span>
                                  {relation.stale
                                    ? "内容已变化"
                                    : relation.status === "confirmed"
                                      ? "已确认"
                                      : relation.status === "dismissed"
                                        ? "已忽略"
                                        : "待审核"}
                                </span>
                              </div>
                              {evidence && (
                                <details className="mt-2 rounded-md border border-border bg-surface/60">
                                  <summary className="cursor-pointer px-2 py-1.5 text-[10px] text-muted-foreground">
                                    查看原文证据与行号
                                  </summary>
                                  <div className="space-y-2 border-t border-border p-2 text-[9.5px] leading-4 text-muted-foreground">
                                    <div>
                                      <div className="font-medium text-foreground">
                                        {evidence.source_document_title} ·{" "}
                                        {evidence.source_heading || "正文"} · 行{" "}
                                        {evidence.source_line_start || "?"}–
                                        {evidence.source_line_end || "?"}
                                      </div>
                                      <div className="mt-0.5 line-clamp-4">
                                        {evidence.source_excerpt}
                                      </div>
                                    </div>
                                    <div>
                                      <div className="font-medium text-foreground">
                                        {evidence.target_document_title} ·{" "}
                                        {evidence.target_heading || "正文"} · 行{" "}
                                        {evidence.target_line_start || "?"}–
                                        {evidence.target_line_end || "?"}
                                      </div>
                                      <div className="mt-0.5 line-clamp-4">
                                        {evidence.target_excerpt}
                                      </div>
                                    </div>
                                  </div>
                                </details>
                              )}
                              {canWrite && relation.status === "pending" && !relation.stale && (
                                <div className="mt-3 flex gap-2">
                                  <button
                                    type="button"
                                    onClick={() => handleReviewRelation(relation, "confirmed")}
                                    disabled={reviewingRelationId === relation.id}
                                    className="inline-flex flex-1 items-center justify-center gap-1 rounded-md bg-primary px-2 py-1.5 text-[10.5px] font-medium text-primary-foreground disabled:opacity-50"
                                  >
                                    <CheckCircle2 className="h-3 w-3" /> 确认关系
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => handleReviewRelation(relation, "dismissed")}
                                    disabled={reviewingRelationId === relation.id}
                                    className="inline-flex items-center justify-center gap-1 rounded-md border border-border px-2 py-1.5 text-[10.5px] text-muted-foreground hover:bg-muted disabled:opacity-50"
                                  >
                                    <CircleX className="h-3 w-3" /> 忽略
                                  </button>
                                </div>
                              )}
                              {relation.stale && canWrite && (
                                <div className="mt-2 rounded border border-warning/25 bg-warning/5 px-2 py-1.5 text-[9.5px] text-warning">
                                  关系基于旧版本，请重新分析后再确认
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    ) : (
                      <div className="mt-4 rounded-lg border border-dashed border-border px-3 py-4 text-center text-[11px] text-muted-foreground">
                        尚未分析，系统不会自动把文档关系当成已确认事实。
                      </div>
                    )}
                  </section>
                ) : (
                  <p className="text-[11.5px] text-muted-foreground">
                    保存或退出编辑后查看文档关联。
                  </p>
                ),
              },
            }}
          />

          <OrganizePanel
            plan={organizePlan}
            running={organizing}
            onConfirm={onConfirmGroup ?? (() => {})}
            onIgnore={onIgnoreGroup ?? (() => {})}
            onClose={onCloseOrganize ?? (() => {})}
          />

          <div className="my-5 h-px bg-border" />

          {isEditing && !sourceReadOnly ? (
            <div className="space-y-4">
              <MarkdownEditor key={doc.id} content={editContent} onChange={setEditContent} />
              <div className="flex items-center justify-between text-[12px] text-muted-foreground">
                <span>{editContent.length} 字符</span>
                <div className="flex gap-2">
                  <button
                    onClick={handleCancel}
                    className="px-3 py-1.5 rounded-md border border-border hover:bg-muted"
                  >
                    取消
                  </button>
                  <button
                    onClick={handleSave}
                    disabled={saving}
                    className="px-3 py-1.5 rounded-md bg-primary text-primary-foreground hover:opacity-90 disabled:opacity-50"
                  >
                    {saving ? "保存中..." : "保存更改"}
                  </button>
                </div>
              </div>
            </div>
          ) : (
            <div className="markdown-body prose-doc">
              <ReactMarkdown
                remarkPlugins={[remarkGfm]}
                rehypePlugins={[rehypeRaw, readerSourceLines]}
                components={{
                  h1: ({ children, node }) => (
                    <h1
                      data-hid={nextId()}
                      data-source-line={node?.position?.start.line}
                      data-source-line-end={node?.position?.end.line}
                    >
                      {children}
                    </h1>
                  ),
                  h2: ({ children, node }) => (
                    <h2
                      data-hid={nextId()}
                      data-source-line={node?.position?.start.line}
                      data-source-line-end={node?.position?.end.line}
                    >
                      {children}
                    </h2>
                  ),
                  h3: ({ children, node }) => (
                    <h3
                      data-hid={nextId()}
                      data-source-line={node?.position?.start.line}
                      data-source-line-end={node?.position?.end.line}
                    >
                      {children}
                    </h3>
                  ),
                }}
              >
                {doc.content || "*No content*"}
              </ReactMarkdown>
            </div>
          )}

          {/* Comments */}
          {!isEditing && org && <CommentSection key={doc.id} docId={doc.id} orgId={org.id} />}
        </article>
      </div>

      {/* TOC - only show in read mode */}
      {!isEditing && (
        <div className="w-[240px] shrink-0 border-l border-border bg-surface-2/30 px-4 py-6 overflow-y-auto hidden xl:block">
          <div className="flex items-center gap-1.5 text-[10.5px] font-semibold uppercase tracking-[0.14em] text-gold">
            <ListTree className="h-3 w-3" /> On this page
          </div>
          <nav className="mt-4 space-y-0.5 border-l border-border">
            {headings.map((h) => (
              <a
                key={h.id}
                href={`#${h.id}`}
                onClick={(e) => {
                  e.preventDefault();
                  const el = scrollRef.current?.querySelector(`[data-hid="${h.id}"]`);
                  el?.scrollIntoView({ behavior: "smooth", block: "start" });
                }}
                className={cn(
                  "block -ml-px pl-3 border-l-2 py-1 text-[12px] leading-snug transition",
                  activeId === h.id
                    ? "border-l-gold text-foreground font-medium"
                    : "border-l-transparent text-muted-foreground hover:text-foreground",
                  h.level === 2 && "pl-5",
                  h.level === 3 && "pl-8 text-[11.5px]",
                )}
              >
                {h.text}
              </a>
            ))}
            {headings.length === 0 && (
              <div className="text-[12px] text-muted-foreground pl-3 py-2">暂无目录</div>
            )}
          </nav>

          <div className="mt-8 rounded-lg border border-border bg-card p-3">
            <div className="text-[10.5px] font-semibold uppercase tracking-wider text-muted-foreground">
              文档信息
            </div>
            <div className="mt-2 space-y-1 text-[12px] text-muted-foreground">
              <div>类型：{doc.file_type}</div>
              <div>大小：{Math.round(doc.file_size / 1024)} KB</div>
              <div>版本：v{doc.version}</div>
              {doc.tags?.category && <div>AI 分类：{doc.tags.category}</div>}
              {typeof doc.tags?.confirmed === "boolean" && (
                <div>分类状态：{doc.tags.confirmed ? "已确认" : "待确认"}</div>
              )}
              {doc.tags?.confidence && (
                <div>分类置信度：{Math.round(Number(doc.tags.confidence) * 100)}%</div>
              )}
              {Array.isArray(doc.tags?.labels) && doc.tags.labels.length > 0 && (
                <div className="flex flex-wrap gap-1 pt-1">
                  {doc.tags.labels.map((label: string) => (
                    <span
                      key={label}
                      className="inline-flex rounded px-1.5 py-0.5 text-[10px] border border-border bg-surface text-muted-foreground"
                    >
                      #{label}
                    </span>
                  ))}
                </div>
              )}
              {doc.summary && (
                <div className="pt-2 border-t border-border mt-2">
                  <span className="text-[11px] font-medium text-muted-foreground mr-1">摘要：</span>
                  <Markdown content={doc.summary} compact className="inline-block" />
                </div>
              )}
            </div>

            <div className="mt-3 space-y-2 border-t border-border pt-3">
              <div className="flex items-center justify-between gap-2">
                <div className="inline-flex items-center gap-1.5 text-[10.5px] font-semibold uppercase tracking-wider text-muted-foreground">
                  <Blocks className="h-3.5 w-3.5 text-gold" /> 自动拆分
                </div>
                {structure && (
                  <span
                    className={cn(
                      "rounded px-1.5 py-0.5 text-[9.5px]",
                      structure.status === "ready"
                        ? "bg-success/10 text-success"
                        : "bg-warning/10 text-warning",
                    )}
                  >
                    {structure.status === "ready"
                      ? "可追溯"
                      : structure.status === "legacy"
                        ? "待升级"
                        : "未拆分"}
                  </span>
                )}
              </div>
              {structureLoading ? (
                <div className="flex items-center gap-1.5 text-[10.5px] text-muted-foreground">
                  <RefreshCw className="h-3 w-3 animate-spin" /> 读取结构…
                </div>
              ) : structure ? (
                <>
                  <div className="grid grid-cols-2 gap-1.5 text-[10.5px] text-muted-foreground">
                    <div>{structure.chunk_count} 个知识片段</div>
                    <div>{structure.total_tokens} 估算 tokens</div>
                    <div className="col-span-2 truncate" title={structure.parser_name || ""}>
                      解析：{structure.parser_name || "历史内容"}
                      {structure.parser_version ? ` ${structure.parser_version}` : ""}
                    </div>
                    <div className="col-span-2 truncate" title={structure.embedding_model || ""}>
                      索引：{structure.embedding_model || "待重建"}
                    </div>
                  </div>
                  {structure.parse_warnings.length > 0 && (
                    <div className="flex gap-1.5 rounded border border-warning/25 bg-warning/5 p-1.5 text-[9.5px] text-warning">
                      <AlertCircle className="mt-0.5 h-3 w-3 shrink-0" />
                      {structure.parse_warnings.join("、")}
                    </div>
                  )}
                  {structure.chunks.length > 0 && (
                    <details className="group rounded-md border border-border bg-surface">
                      <summary className="cursor-pointer px-2 py-1.5 text-[10.5px] text-muted-foreground">
                        查看分段位置
                      </summary>
                      <div className="max-h-48 space-y-1 overflow-y-auto border-t border-border p-1.5">
                        {structure.chunks.map((chunk) => (
                          <div key={chunk.id} className="rounded px-1.5 py-1 hover:bg-surface-2">
                            <div className="truncate text-[10px] font-medium text-foreground">
                              {chunk.heading || `片段 ${chunk.index + 1}`}
                            </div>
                            <div className="text-[9px] text-muted-foreground">
                              行 {chunk.line_start || "?"}–{chunk.line_end || "?"} ·{" "}
                              {chunk.token_count}
                              tokens
                            </div>
                          </div>
                        ))}
                      </div>
                    </details>
                  )}
                  {canWrite && (
                    <button
                      type="button"
                      onClick={handleRebuildStructure}
                      disabled={structureRebuilding}
                      className="inline-flex w-full items-center justify-center gap-1.5 rounded-md border border-border px-2 py-1.5 text-[10.5px] text-muted-foreground hover:bg-surface disabled:opacity-50"
                    >
                      <RefreshCw className={cn("h-3 w-3", structureRebuilding && "animate-spin")} />
                      {structureRebuilding ? "重建中…" : "重建结构与索引"}
                    </button>
                  )}
                </>
              ) : (
                <div className="text-[10.5px] text-muted-foreground">结构信息暂不可用</div>
              )}
            </div>

            {projects.length > 0 && org && canWrite && (
              <div className="mt-3 pt-3 border-t border-border space-y-2">
                <div className="text-[10.5px] font-semibold uppercase tracking-wider text-muted-foreground">
                  工作流自动化
                </div>
                <select
                  value={selectedProjectId}
                  onChange={(e) => setSelectedProjectId(e.target.value)}
                  className="h-9 w-full rounded-md border border-border bg-surface px-2 text-[12px] outline-none focus:border-primary"
                >
                  {projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
                <button
                  onClick={handleGenerateTasks}
                  disabled={runningWorkflow || !selectedProjectId}
                  className="w-full rounded-md bg-[image:var(--gradient-executive)] px-2 py-1.5 text-[11.5px] font-medium text-white hover:opacity-90 disabled:opacity-50"
                >
                  {runningWorkflow ? "AI 处理中..." : "会议纪要 → 生成任务"}
                </button>
              </div>
            )}
          </div>
        </div>
      )}

      {showEvidencePanel && (
        <div
          className="fixed inset-0 z-40 flex justify-end bg-black/25 p-4"
          onClick={() => setShowEvidencePanel(false)}
        >
          <section
            role="dialog"
            aria-modal="true"
            aria-label="版本与解析来源"
            onClick={(event) => event.stopPropagation()}
            className="mt-10 flex max-h-[calc(100vh-5rem)] w-full max-w-md flex-col overflow-hidden rounded-xl border border-border bg-card shadow-2xl"
          >
            <header className="flex items-start justify-between border-b border-border px-5 py-4">
              <div>
                <div className="font-display text-[17px] font-semibold text-foreground">
                  版本与解析来源
                </div>
                <div className="mt-1 text-[10.5px] text-muted-foreground">
                  {doc.title} · 当前 v{doc.version}
                </div>
              </div>
              <button
                type="button"
                onClick={() => setShowEvidencePanel(false)}
                aria-label="关闭版本与解析来源"
                className="rounded-md p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                <X className="h-4 w-4" />
              </button>
            </header>

            <div className="flex-1 overflow-y-auto">
              <section className="border-b border-border px-5 py-4">
                <div className="flex items-center justify-between gap-3">
                  <div className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.1em] text-muted-foreground">
                    <History className="h-3.5 w-3.5 text-gold" /> 版本记录
                  </div>
                  {!canWrite && (
                    <span className="text-[9.5px] text-muted-foreground">只读权限</span>
                  )}
                  {canWrite && isLocked && (
                    <span className="text-[9.5px] text-destructive">解锁后可恢复</span>
                  )}
                  {canWrite && !isLocked && sourceReadOnly && (
                    <span className="text-[9.5px] text-warning">
                      本地只读数据源；请修改源文件后重新同步
                    </span>
                  )}
                </div>

                {versionsState === "loading" && (
                  <div className="mt-3 flex items-center gap-2 text-[11px] text-muted-foreground">
                    <RefreshCw className="h-3.5 w-3.5 animate-spin" /> 读取真实版本记录…
                  </div>
                )}
                {versionsState === "error" && (
                  <div className="mt-3 rounded-md border border-destructive/25 bg-destructive/5 px-3 py-2 text-[10.5px] text-destructive">
                    版本记录读取失败：{versionsError}
                  </div>
                )}
                {versionsState === "empty" && (
                  <div className="mt-3 rounded-md border border-dashed border-border px-3 py-3 text-[10.5px] leading-relaxed text-muted-foreground">
                    尚无历史版本。首次修改或恢复前，系统会保留原内容。
                  </div>
                )}
                {versionsState === "ready" && (
                  <div className="mt-3 divide-y divide-border border-y border-border">
                    {versions.map((version) => {
                      const canRestore = canRestoreDocumentVersion(
                        canWrite,
                        isLocked,
                        sourceReadOnly,
                        doc.version,
                        version.version,
                      );
                      return (
                        <div key={version.id} className="flex items-start gap-3 py-3">
                          <div className="w-9 shrink-0 font-mono text-[11px] font-semibold text-gold">
                            v{version.version}
                          </div>
                          <div className="min-w-0 flex-1">
                            <div className="truncate text-[11.5px] font-medium text-foreground">
                              {version.title}
                            </div>
                            <div className="mt-0.5 text-[9.5px] text-muted-foreground">
                              {new Date(version.created_at).toLocaleString()} · {version.file_size}{" "}
                              B
                            </div>
                            <div className="mt-0.5 truncate text-[9.5px] text-muted-foreground">
                              {version.note || "修改前自动保存"} · 操作者{" "}
                              {compactEvidenceId(version.created_by)}
                            </div>
                          </div>
                          {canRestore && (
                            <button
                              type="button"
                              onClick={() => handleRestoreVersion(version)}
                              disabled={restoringVersionId !== null}
                              className="shrink-0 rounded-md border border-border px-2 py-1 text-[10px] font-medium text-foreground hover:border-gold/40 hover:bg-gold/5 disabled:opacity-50"
                            >
                              {restoringVersionId === version.id ? "恢复中…" : "恢复"}
                            </button>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </section>

              <section className="px-5 py-4">
                <div className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.1em] text-muted-foreground">
                  <Blocks className="h-3.5 w-3.5 text-gold" /> 解析产物
                </div>

                {parseArtifactsState === "loading" && (
                  <div className="mt-3 flex items-center gap-2 text-[11px] text-muted-foreground">
                    <RefreshCw className="h-3.5 w-3.5 animate-spin" /> 读取真实 ParseArtifact…
                  </div>
                )}
                {parseArtifactsState === "error" && (
                  <div className="mt-3 rounded-md border border-destructive/25 bg-destructive/5 px-3 py-2 text-[10.5px] text-destructive">
                    解析来源读取失败：{parseArtifactsError}
                  </div>
                )}
                {parseArtifactsState === "empty" && (
                  <div className="mt-3 rounded-md border border-dashed border-border px-3 py-3 text-[10.5px] leading-relaxed text-muted-foreground">
                    尚无解析产物。历史手工文档不会被伪装成本地扫描结果。
                  </div>
                )}
                {parseArtifactsState === "ready" && (
                  <div className="mt-3 space-y-3">
                    {parseArtifacts.map((artifact) => (
                      <article key={artifact.id} className="border-l-2 border-gold/40 pl-3">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-mono text-[10.5px] font-semibold text-foreground">
                            {artifact.parser_name} {artifact.parser_version}
                          </span>
                          <span className="rounded border border-border bg-surface px-1.5 py-0.5 text-[9px] text-muted-foreground">
                            {artifact.status}
                          </span>
                          <span className="text-[9.5px] text-muted-foreground">
                            {artifact.source_extension}
                          </span>
                        </div>
                        <div className="mt-1 text-[9.5px] text-muted-foreground">
                          {new Date(artifact.created_at).toLocaleString()} · 质量{" "}
                          {Math.round(artifact.quality_score * 100)}%
                          {artifact.duration_ms !== null ? ` · ${artifact.duration_ms} ms` : ""}
                        </div>
                        <dl className="mt-2 grid grid-cols-[46px_minmax(0,1fr)] gap-x-2 gap-y-1 font-mono text-[9px] text-muted-foreground">
                          <dt>source</dt>
                          <dd className="truncate" title={artifact.source_file_id || ""}>
                            {compactEvidenceId(artifact.source_file_id)}
                          </dd>
                          <dt>job</dt>
                          <dd className="truncate" title={artifact.ingestion_job_id || ""}>
                            {compactEvidenceId(artifact.ingestion_job_id)}
                          </dd>
                          <dt>hash</dt>
                          <dd className="truncate" title={artifact.content_hash}>
                            {artifact.content_hash.slice(0, 16)}
                          </dd>
                        </dl>
                        {artifact.warnings && artifact.warnings.length > 0 && (
                          <div className="mt-2 rounded border border-warning/25 bg-warning/5 px-2 py-1.5 text-[9.5px] leading-relaxed text-warning">
                            {artifact.warnings.map(evidenceWarning).join("；")}
                          </div>
                        )}
                      </article>
                    ))}
                  </div>
                )}
              </section>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}

function ActionBtn({ children, active }: { children: React.ReactNode; active?: boolean }) {
  return (
    <button
      className={cn(
        "flex h-7 w-7 items-center justify-center rounded-md transition",
        active
          ? "text-gold bg-gold/10"
          : "text-muted-foreground hover:bg-surface-2 hover:text-foreground",
      )}
    >
      {children}
    </button>
  );
}
