import { useEffect, useMemo, useState, useRef } from "react";
import { cn } from "@/lib/utils";
import { useAuth } from "@/lib/auth/AuthProvider";
import {
  docAPI,
  sourceAPI,
  type DataSource,
  type Document as ApiDocument,
  type Folder as ApiFolder,
  type CloudProvider,
  type CloudDrive,
  type CloudSite,
  type IngestionJob,
  type SourceFile,
} from "@/lib/api/client";
import {
  ChevronRight,
  ChevronDown,
  Search,
  Plus,
  Upload,
  FileText,
  SortDesc,
  FolderTree,
  X,
  Wand2,
  Loader2,
  Cloud,
  Trash2,
  RotateCcw,
  ArrowRight,
  ExternalLink,
  ShieldCheck,
  RefreshCw,
  Library,
  Unplug,
  Check,
  Clock3,
} from "lucide-react";
import { toast } from "sonner";
import { DocumentDraftEditor } from "./DocumentDraftEditor";
import { DocumentUploadQueue } from "./DocumentUploadQueue";
import { cancelDocumentDraft, openNewDocumentDraft, type DocumentDraft } from "./document-draft";
import { saveUnsavedDocumentDraft } from "./document-save";
import {
  activeDocumentAfterProcessing,
  failUploadItem,
  presentUploadResult,
  startUploadItem,
  updateUploadProcessing,
  type UploadQueueItem,
} from "./upload-state";
import {
  beginOrRecoverSourceSync,
  contentPolicyBadge,
  createIngestionPollingRegistry,
  createLocalSourceRefreshCoordinator,
  createLocalSourceRefreshHandler,
  currentSourceFailureCount,
  ingestionJobPresentation,
  localSourceTrace,
  pollIngestionJobAndRefresh,
  type LocalSourceCapability,
} from "@/lib/local-source-capability";
import { DesktopLocalSourcePanel } from "./DesktopLocalSourcePanel";

type Props = {
  docs: ApiDocument[];
  folders: ApiFolder[];
  activeDocId: string;
  onSelect: (doc: ApiDocument) => void;
  onDocsChange: (docs: ApiDocument[]) => void;
  onOrganize?: () => void;
  organizing?: boolean;
  pendingReviewCount?: number;
  onOpenReviews?: () => void;
  upgradeableCount?: number;
  onOpenStructureUpgrade?: () => void;
};

const tagColorMap: Record<string, string> = {
  战略规划: "gold",
  战略: "chart-1",
  市场: "chart-2",
  财务: "chart-4",
  人力: "chart-3",
  文化: "chart-2",
};

type ConnectorSource = {
  provider: string;
  code: string;
  name: string;
  detail: string;
  auth: string;
  requirements: readonly string[];
  setupUrl?: string;
  setupLabel?: string;
};

const cloudSourceCatalog: readonly ConnectorSource[] = [
  {
    provider: "microsoft_graph",
    code: "M",
    name: "OneDrive / SharePoint",
    detail: "Microsoft 365 文档库",
    auth: "OAuth 2.0 / Microsoft Graph",
    requirements: ["注册 Microsoft Entra 应用", "配置 OAuth 回调地址", "申请只读文件权限"],
    setupUrl: "https://learn.microsoft.com/en-us/entra/identity-platform/quickstart-register-app",
  },
  {
    provider: "google_drive",
    code: "G",
    name: "Google Drive",
    detail: "个人与共享云端硬盘",
    auth: "OAuth 2.0 / Drive API",
    requirements: ["启用 Google Drive API", "配置 OAuth 同意屏幕", "申请只读文件权限"],
    setupUrl: "https://developers.google.com/workspace/drive/api/guides/api-specific-auth",
  },
  {
    provider: "dropbox",
    code: "D",
    name: "Dropbox",
    detail: "团队文件与共享目录",
    auth: "OAuth 2.0 / Dropbox API",
    requirements: ["创建 Dropbox App", "配置 OAuth 回调地址", "选择文件访问范围"],
    setupUrl: "https://developers.dropbox.com/oauth-guide",
  },
  {
    provider: "box",
    code: "B",
    name: "Box",
    detail: "企业内容与权限管理",
    auth: "OAuth 2.0 / Box API",
    requirements: ["创建 Box Platform App", "配置 OAuth 回调地址", "启用只读内容权限"],
    setupUrl: "https://developer.box.com/guides/getting-started/first-application",
  },
] as const;

export function KnowledgeBrowser({
  docs,
  folders,
  activeDocId,
  onSelect,
  onDocsChange,
  onOrganize,
  organizing,
  pendingReviewCount = 0,
  onOpenReviews,
  upgradeableCount = 0,
  onOpenStructureUpgrade,
}: Props) {
  const { org, permissions } = useAuth();
  const [treeOpen, setTreeOpen] = useState(true);
  const [selectedFolder, setSelectedFolder] = useState<string>("all");
  const [query, setQuery] = useState("");
  const canWrite = permissions?.can_write !== false;

  const [documentDraft, setDocumentDraft] = useState<DocumentDraft | null>(null);

  // Upload
  const fileInputRef = useRef<HTMLInputElement>(null);
  const activeDocIdRef = useRef(activeDocId);
  const [uploadItems, setUploadItems] = useState<UploadQueueItem[]>([]);
  const uploadPollTimersRef = useRef<Map<string, number>>(new Map());
  const uploading = uploadItems.some((item) => item.stage === "uploading");

  useEffect(() => {
    activeDocIdRef.current = activeDocId;
  }, [activeDocId]);

  // Cloud drive sources
  const [showSources, setShowSources] = useState(false);
  const [sources, setSources] = useState<DataSource[]>([]);
  const [localSources, setLocalSources] = useState<DataSource[]>([]);
  const [localCapability, setLocalCapability] = useState<LocalSourceCapability | null>(null);
  const [localFiles, setLocalFiles] = useState<Record<string, SourceFile[]>>({});
  const [localJobs, setLocalJobs] = useState<Record<string, IngestionJob>>({});
  const [sourceBusy, setSourceBusy] = useState<string | null>(null);
  const [providerStatuses, setProviderStatuses] = useState<CloudProvider[]>([]);
  const [selectedConnector, setSelectedConnector] = useState<ConnectorSource | null>(null);
  const [scopeSourceId, setScopeSourceId] = useState<string | null>(null);
  const [scopeDrives, setScopeDrives] = useState<CloudDrive[]>([]);
  const [scopeSites, setScopeSites] = useState<CloudSite[]>([]);
  const [scopeSite, setScopeSite] = useState<CloudSite | null>(null);
  const [scopeQuery, setScopeQuery] = useState("");
  const [scopeBusy, setScopeBusy] = useState(false);
  const connectorPanelRef = useRef<HTMLElement>(null);
  const localPollingRef = useRef(createIngestionPollingRegistry());
  const localSourceRefreshCoordinatorRef = useRef(createLocalSourceRefreshCoordinator());
  const sourcePanelGenerationRef = useRef(0);
  const [showTrash, setShowTrash] = useState(false);
  const [trashedDocs, setTrashedDocs] = useState<ApiDocument[]>([]);
  const [restoringId, setRestoringId] = useState<string | null>(null);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.has("source_connected")) {
      toast.success("云盘已连接，可以开始增量同步");
    } else if (params.has("source_error")) {
      toast.error("云盘授权未完成，请检查服务端配置或重新授权");
    } else {
      return;
    }
    window.history.replaceState({}, "", window.location.pathname);
  }, []);

  const currentFolderLabel = useMemo(() => {
    if (selectedFolder === "all") return "全部文档";
    const f = folders.find((f) => f.id === selectedFolder);
    return f?.name || "全部文档";
  }, [selectedFolder, folders]);

  const providerStatusFor = (provider: string) =>
    providerStatuses.find((item) => item.provider === provider)?.status ?? "planned";

  const localTrace = useMemo(() => {
    if (!localCapability) return [];
    const heartbeatTimes = localSources
      .map((source) => source.last_heartbeat_at)
      .filter((value): value is string => Boolean(value))
      .sort();
    const scanTimes = localSources
      .map((source) => source.last_scan_at)
      .filter((value): value is string => Boolean(value))
      .sort();
    const files = Object.values(localFiles).flat();
    return localSourceTrace({
      capability: localCapability,
      lastHeartbeatAt: heartbeatTimes.at(-1),
      lastScanAt: scanTimes.at(-1),
      fileCount: files.length,
      failedCount: currentSourceFailureCount(files),
    });
  }, [localCapability, localFiles, localSources]);

  useEffect(
    () => () => {
      sourcePanelGenerationRef.current += 1;
      localPollingRef.current.cancelAll();
      localSourceRefreshCoordinatorRef.current.invalidate();
      uploadPollTimersRef.current.forEach((timer) => window.clearTimeout(timer));
      uploadPollTimersRef.current.clear();
    },
    [],
  );

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return docs.filter((d) => {
      if (q)
        return d.title.toLowerCase().includes(q) || (d.content || "").toLowerCase().includes(q);
      if (selectedFolder === "all") return true;
      return d.folder_id === selectedFolder;
    });
  }, [query, selectedFolder, docs]);

  const handleCreateDoc = async (draft: DocumentDraft) => {
    if (!org) throw new Error("当前组织不可用");
    await saveUnsavedDocumentDraft({
      draft,
      create: (payload) => docAPI.create(org.id, payload),
      onSaved: (doc) => {
        onDocsChange([doc, ...docs.filter((item) => item.id !== doc.id)]);
        onSelect(doc);
        setDocumentDraft(null);
        toast.success("文档已保存，正在建立索引");
      },
    });
  };

  const refreshUploadedDocument = async (documentId: string) => {
    if (!org) return;
    const updatedDocs = await docAPI.list(org.id);
    onDocsChange(updatedDocs);
    const activeDocument = activeDocumentAfterProcessing(
      updatedDocs,
      documentId,
      activeDocIdRef.current,
    );
    if (activeDocument) onSelect(activeDocument);
  };

  const scheduleUploadPolling = (key: string, documentId: string, attempt = 0) => {
    const existing = uploadPollTimersRef.current.get(key);
    if (existing !== undefined) window.clearTimeout(existing);
    if (attempt >= 40 || !org) return;
    const timer = window.setTimeout(() => {
      void docAPI
        .processing(org.id, documentId)
        .then((processing) => {
          setUploadItems((current) =>
            current.map((item) =>
              item.key === key ? updateUploadProcessing(item, processing) : item,
            ),
          );
          if (processing.status === "processing") {
            scheduleUploadPolling(key, documentId, attempt + 1);
          } else {
            uploadPollTimersRef.current.delete(key);
            void refreshUploadedDocument(documentId).catch(() => {
              toast.error("文档处理已结束，但刷新内容失败，请重新打开文档");
            });
          }
        })
        .catch(() => scheduleUploadPolling(key, documentId, attempt + 1));
    }, 1200);
    uploadPollTimersRef.current.set(key, timer);
  };

  const handleUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file || !org) return;
    const pending = startUploadItem(file.name);
    setUploadItems((current) => [pending, ...current]);
    try {
      const res = await docAPI.upload(
        org.id,
        file,
        selectedFolder !== "all" ? selectedFolder : undefined,
      );
      if (res.duplicate && res.existing_title) {
        toast.warning(
          `检测到重复文档「${res.existing_title}」（相似度 ${Math.round((res.similarity ?? 1) * 100)}%），未重复上传`,
        );
        return;
      }
      const presented = { ...presentUploadResult(file.name, res), key: pending.key };
      setUploadItems((current) =>
        current.map((item) => (item.key === pending.key ? presented : item)),
      );
      const updatedDocs = await docAPI.list(org.id);
      onDocsChange(updatedDocs);
      const uploaded = res.id ? updatedDocs.find((item) => item.id === res.id) : null;
      if (uploaded) onSelect(uploaded);
      if (res.id && res.processing?.status === "processing") {
        scheduleUploadPolling(pending.key, res.id);
      }
      toast.success(`原文件已保存：${file.name}`);
    } catch (error) {
      setUploadItems((current) =>
        current.map((item) =>
          item.key === pending.key
            ? failUploadItem(item, error instanceof Error ? error.message : "upload_failed")
            : item,
        ),
      );
      toast.error(error instanceof Error ? error.message : "上传失败");
    } finally {
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const retryUploadProcessing = async (item: UploadQueueItem) => {
    if (!org || !item.documentId) return;
    try {
      const processing = await docAPI.retryProcessing(org.id, item.documentId);
      setUploadItems((current) =>
        current.map((currentItem) =>
          currentItem.key === item.key
            ? updateUploadProcessing(currentItem, processing)
            : currentItem,
        ),
      );
      scheduleUploadPolling(item.key, item.documentId);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "重试失败");
    }
  };

  const openUploadedDocument = async (item: UploadQueueItem) => {
    if (!org || !item.documentId) return;
    const current = docs.find((document) => document.id === item.documentId);
    if (current) {
      onSelect(current);
      return;
    }
    try {
      onSelect(await docAPI.get(org.id, item.documentId));
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "读取文档失败");
    }
  };

  const refreshLocalSourceState = createLocalSourceRefreshHandler({
    coordinator: localSourceRefreshCoordinatorRef.current,
    currentDialogGeneration: () => sourcePanelGenerationRef.current,
    loadFiles: async (sourceId: string) => {
      if (!org) throw new Error("当前组织不可用");
      return sourceAPI.files(org.id, sourceId);
    },
    loadSnapshot: async () => {
      if (!org) throw new Error("当前组织不可用");
      const [updatedSources, updatedDocs] = await Promise.all([
        sourceAPI.list(org.id),
        docAPI.list(org.id),
      ]);
      return { updatedSources, updatedDocs };
    },
    commitFiles: (sourceId, files) =>
      setLocalFiles((current) => ({ ...current, [sourceId]: files })),
    commitSnapshot: ({ updatedSources, updatedDocs }) => {
      setLocalSources(updatedSources.filter((item) => item.kind === "local_directory"));
      setSources(updatedSources.filter((item) => item.kind !== "local_directory"));
      onDocsChange(updatedDocs);
    },
  });

  const openSources = async () => {
    if (!org) return;
    localPollingRef.current.cancelAll();
    localSourceRefreshCoordinatorRef.current.invalidate();
    const generation = sourcePanelGenerationRef.current + 1;
    sourcePanelGenerationRef.current = generation;
    setLocalCapability(null);
    setLocalSources([]);
    setLocalFiles({});
    setLocalJobs({});
    setShowSources(true);
    setSelectedConnector(null);
    try {
      const [sourceRows, providers, capabilities] = await Promise.all([
        sourceAPI.list(org.id),
        sourceAPI.providers(org.id),
        sourceAPI.capabilities(org.id),
      ]);
      const localRows = sourceRows.filter((source) => source.kind === "local_directory");
      const localDirectory = capabilities.local_directory;
      if (!localDirectory) throw new Error("服务端没有返回电脑文档索引能力");
      const latestHeartbeat = localRows
        .map((source) => source.last_heartbeat_at)
        .filter((value): value is string => Boolean(value))
        .map((value) => new Date(value).valueOf())
        .filter(Number.isFinite)
        .sort((a, b) => a - b)
        .at(-1);
      const heartbeatWindowMs = Math.max(localDirectory.rescan_seconds ?? 30, 30) * 2 * 1000;
      const agentOnline =
        localDirectory.reason === "desktop_profile"
          ? localDirectory.available
          : Boolean(
              localDirectory.available &&
              latestHeartbeat &&
              Date.now() - latestHeartbeat <= heartbeatWindowMs,
            );
      const [fileRows, jobRows] = await Promise.all([
        Promise.all(
          localRows.map(
            async (source) => [source.id, await sourceAPI.files(org.id, source.id)] as const,
          ),
        ),
        Promise.all(
          localRows.map(
            async (source) => [source.id, await sourceAPI.latestJob(org.id, source.id)] as const,
          ),
        ),
      ]);
      if (sourcePanelGenerationRef.current !== generation) return;
      setLocalSources(localRows);
      setLocalFiles(Object.fromEntries(fileRows));
      setLocalJobs(
        Object.fromEntries(
          jobRows.filter((row): row is readonly [string, IngestionJob] => row[1] !== null),
        ),
      );
      setLocalCapability({
        available: localDirectory.available,
        reason: localDirectory.reason,
        status: localDirectory.status,
        agentOnline,
      });
      setSources(sourceRows.filter((source) => source.kind !== "local_directory"));
      setProviderStatuses(providers);
      for (const [sourceId, job] of jobRows) {
        if (!job || !ingestionJobPresentation(job.status).active) continue;
        void localPollingRef.current
          .run(sourceId, (signal) =>
            pollIngestionJobAndRefresh(
              job,
              (jobId) => sourceAPI.job(org.id, jobId),
              () => refreshLocalSourceState(sourceId, generation, signal),
              {
                signal,
                onUpdate: (nextJob) =>
                  setLocalJobs((current) => ({ ...current, [sourceId]: nextJob })),
              },
            ),
          )
          .catch((error) => {
            if (!(error instanceof DOMException && error.name === "AbortError")) {
              toast.error(error instanceof Error ? error.message : "刷新同步状态失败");
            }
          });
      }
    } catch (error) {
      if (sourcePanelGenerationRef.current === generation) {
        toast.error(error instanceof Error ? error.message : "读取文档源失败");
      }
    }
  };

  const syncLocalSource = async (source: DataSource) => {
    if (!org || !localCapability?.agentOnline) return;
    const generation = sourcePanelGenerationRef.current;
    setSourceBusy(source.id);
    try {
      const job = await localPollingRef.current.run(source.id, async (signal) => {
        const initial = await beginOrRecoverSourceSync({
          start: () => sourceAPI.sync(org.id, source.id),
          latest: () => sourceAPI.latestJob(org.id, source.id),
        });
        return pollIngestionJobAndRefresh(
          initial,
          (jobId) => sourceAPI.job(org.id, jobId),
          () => refreshLocalSourceState(source.id, generation, signal),
          {
            signal,
            onUpdate: (nextJob) =>
              setLocalJobs((current) => ({ ...current, [source.id]: nextJob })),
          },
        );
      });
      const status = ingestionJobPresentation(job.status);
      if (status.active) {
        toast.info("同步仍在后台运行，状态会在下次打开文档源时刷新");
      } else if (status.tone === "success") {
        toast.success(`同步完成：处理 ${job.processed_count}，跳过 ${job.skipped_count}`);
      } else if (status.tone === "warning") {
        toast.warning(`同步完成，但有 ${job.failed_count} 个文件失败`);
      } else {
        toast.error(job.error_summary || "电脑文档同步失败");
      }
    } catch (error) {
      if (!(error instanceof DOMException && error.name === "AbortError")) {
        toast.error(error instanceof Error ? error.message : "电脑文档同步失败");
      }
    } finally {
      setSourceBusy(null);
    }
  };

  const closeSources = () => {
    sourcePanelGenerationRef.current += 1;
    localPollingRef.current.cancelAll();
    localSourceRefreshCoordinatorRef.current.invalidate();
    setSourceBusy(null);
    setShowSources(false);
  };

  const selectConnector = (source: ConnectorSource) => {
    setSelectedConnector(source);
    window.setTimeout(() => {
      connectorPanelRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }, 0);
  };

  const connectCloudSource = async (source: ConnectorSource) => {
    if (!org || source.provider !== "microsoft_graph") return;
    setSourceBusy(source.provider);
    try {
      const result = await sourceAPI.authorizeMicrosoft(org.id, { name: source.name });
      window.location.assign(result.authorization_url);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "无法开始云盘授权");
    } finally {
      setSourceBusy(null);
    }
  };

  const disconnectSource = async (source: DataSource) => {
    if (
      !org ||
      !window.confirm(
        `断开“${source.name}”？MDOS 将清除保存的授权令牌和同步游标，已导入文档会保留。`,
      )
    )
      return;
    try {
      await sourceAPI.disconnect(org.id, source.id);
      setSources((current) =>
        current.map((item) =>
          item.id === source.id
            ? {
                ...item,
                enabled: false,
                status: "disconnected",
                credential_expires_at: null,
                connected_at: null,
              }
            : item,
        ),
      );
      if (scopeSourceId === source.id) setScopeSourceId(null);
      toast.success("云盘已断开，授权凭据已清除，知识库文档已保留");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "断开失败");
    }
  };

  const loadScopeDrives = async (source: DataSource, site: CloudSite | null = null) => {
    if (!org) return;
    setScopeBusy(true);
    try {
      setScopeDrives(await sourceAPI.drives(org.id, source.id, site?.id));
      setScopeSite(site);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "读取文档库失败");
    } finally {
      setScopeBusy(false);
    }
  };

  const openScope = async (source: DataSource) => {
    if (scopeSourceId === source.id) {
      setScopeSourceId(null);
      return;
    }
    setScopeSourceId(source.id);
    setScopeSites([]);
    setScopeSite(null);
    setScopeQuery("");
    await loadScopeDrives(source);
  };

  const searchSharePointSites = async (source: DataSource) => {
    if (!org || !scopeQuery.trim()) return;
    setScopeBusy(true);
    try {
      setScopeSites(await sourceAPI.sites(org.id, source.id, scopeQuery.trim()));
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "搜索 SharePoint 站点失败");
    } finally {
      setScopeBusy(false);
    }
  };

  const selectScopeDrive = async (source: DataSource, drive: CloudDrive) => {
    if (!org) return;
    setScopeBusy(true);
    try {
      const updated = await sourceAPI.updateScope(org.id, source.id, drive.id, scopeSite?.id);
      setSources((current) => current.map((item) => (item.id === source.id ? updated : item)));
      setScopeSourceId(null);
      toast.success(`同步范围已切换到“${drive.name}”`);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "切换文档库失败");
    } finally {
      setScopeBusy(false);
    }
  };

  const updateSourceSchedule = async (
    source: DataSource,
    enabled: boolean,
    intervalMinutes = source.sync_interval_minutes || 60,
  ) => {
    if (!org) return;
    setScopeBusy(true);
    try {
      const updated = await sourceAPI.updateSchedule(org.id, source.id, enabled, intervalMinutes);
      setSources((current) => current.map((item) => (item.id === source.id ? updated : item)));
      toast.success(enabled ? "已开启自动增量同步" : "已关闭自动增量同步");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "更新自动同步失败");
    } finally {
      setScopeBusy(false);
    }
  };

  const syncCloudSource = async (source: DataSource) => {
    if (!org) return;
    setSourceBusy(source.id);
    try {
      let job = await sourceAPI.sync(org.id, source.id);
      const deadline = Date.now() + 5 * 60 * 1000;
      while (["queued", "running"].includes(job.status) && Date.now() < deadline) {
        await new Promise((resolve) => window.setTimeout(resolve, 1000));
        job = await sourceAPI.job(org.id, job.id);
      }
      if (["queued", "running"].includes(job.status)) {
        toast.info("同步仍在后台运行，稍后可重新打开文档源查看状态");
      } else if (job.status === "completed") {
        toast.success(`同步完成：更新 ${job.processed_count}，跳过 ${job.skipped_count}`);
      } else if (job.status === "completed_with_errors") {
        toast.warning(`同步完成，但有 ${job.failed_count} 个文件处理失败`);
      } else {
        throw new Error(job.error_summary || "云盘同步失败");
      }
      const [sourceRows, updatedDocs] = await Promise.all([
        sourceAPI.list(org.id),
        docAPI.list(org.id),
      ]);
      setSources(sourceRows.filter((item) => item.kind !== "local_directory"));
      onDocsChange(updatedDocs);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "云盘同步失败");
    } finally {
      setSourceBusy(null);
    }
  };

  const openTrash = async () => {
    if (!org) return;
    try {
      setTrashedDocs(await docAPI.trash(org.id));
      setShowTrash(true);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "读取回收站失败");
    }
  };

  const restoreDocument = async (doc: ApiDocument) => {
    if (!org) return;
    setRestoringId(doc.id);
    try {
      const restored = await docAPI.restoreDeleted(org.id, doc.id);
      setTrashedDocs((current) => current.filter((item) => item.id !== doc.id));
      onDocsChange([restored, ...docs]);
      toast.success(`已恢复“${doc.title}”`);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "恢复失败");
    } finally {
      setRestoringId(null);
    }
  };

  return (
    <div className="flex h-full w-[280px] shrink-0 flex-col border-r border-border bg-surface-2/40">
      {/* Header */}
      <div className="px-4 pt-4 pb-3 border-b border-border">
        <div className="flex items-center justify-between">
          <div className="min-w-0">
            <div className="text-[10.5px] font-semibold uppercase tracking-[0.14em] text-gold">
              Knowledge Base
            </div>
            <h2 className="mt-0.5 font-display text-[18px] leading-none tracking-tight truncate">
              企业知识库
            </h2>
          </div>
          <button
            onClick={onOrganize}
            disabled={organizing}
            title="AI 一键整理：合并重复文档、优化分类与备注"
            className="flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground hover:bg-surface hover:text-foreground transition disabled:opacity-50"
          >
            {organizing ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin text-gold" />
            ) : (
              <Wand2 className="h-3.5 w-3.5 text-gold" />
            )}
          </button>
          <button
            title="排序"
            className="flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground hover:bg-surface hover:text-foreground transition"
          >
            <SortDesc className="h-3.5 w-3.5" />
          </button>
        </div>

        <div className="relative mt-3">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索文档、标签、成员…"
            className="h-8 w-full rounded-md border border-border bg-surface pl-8 pr-2 text-[12.5px] outline-none focus:border-ring focus:ring-2 focus:ring-ring/20"
          />
        </div>

        <div className="mt-3 flex gap-2">
          {canWrite ? (
            <>
              <button
                onClick={() =>
                  setDocumentDraft(
                    openNewDocumentDraft(selectedFolder !== "all" ? selectedFolder : ""),
                  )
                }
                className="flex-1 inline-flex items-center justify-center gap-1 rounded-md bg-primary px-2 py-1.5 text-[12px] font-medium text-primary-foreground hover:opacity-90"
              >
                <Plus className="h-3 w-3" /> 新建
              </button>
              <button
                onClick={() => fileInputRef.current?.click()}
                disabled={uploading}
                className="flex-1 inline-flex items-center justify-center gap-1 rounded-md border border-border bg-surface px-2 py-1.5 text-[12px] font-medium hover:bg-surface-2 disabled:opacity-50"
              >
                <Upload className="h-3 w-3" /> {uploading ? "上传中..." : "上传"}
              </button>
              <input
                ref={fileInputRef}
                type="file"
                accept=".md,.txt,.pdf,.docx,.xlsx,.pptx"
                onChange={handleUpload}
                className="hidden"
              />
            </>
          ) : (
            <div className="flex-1 rounded-md border border-border bg-surface-2/60 px-2 py-1.5 text-[11px] text-muted-foreground text-center">
              只读模式
            </div>
          )}
        </div>
        <DocumentUploadQueue
          items={uploadItems}
          onRetry={(item) => void retryUploadProcessing(item)}
          onOpen={(item) => void openUploadedDocument(item)}
          onDismiss={(item) =>
            setUploadItems((current) => current.filter((candidate) => candidate.key !== item.key))
          }
        />
        {pendingReviewCount > 0 && (
          <button
            onClick={onOpenReviews}
            className="mt-2 flex w-full items-center justify-between rounded-md border border-gold/30 bg-gold/5 px-2.5 py-1.5 text-[11px] text-foreground hover:bg-gold/10"
          >
            <span>待审核分类与标签</span>
            <span className="rounded-full bg-gold/15 px-1.5 py-0.5 font-medium text-gold">
              {pendingReviewCount}
            </span>
          </button>
        )}
        {canWrite && (
          <div className="mt-2 space-y-2">
            <button
              onClick={onOrganize}
              disabled={organizing}
              className="flex w-full items-center justify-center gap-1 rounded-md border border-border bg-surface px-2 py-1.5 text-[12px] font-medium hover:bg-surface-2 disabled:opacity-50"
            >
              {organizing ? (
                <Loader2 className="h-3 w-3 animate-spin" />
              ) : (
                <Wand2 className="h-3 w-3" />
              )}
              一键AI 整理
            </button>
            {upgradeableCount > 0 && (
              <button
                onClick={onOpenStructureUpgrade}
                className="flex w-full items-center justify-between rounded-md border border-warning/30 bg-warning/5 px-2 py-1.5 text-[12px] font-medium text-warning hover:bg-warning/10"
              >
                <span className="inline-flex items-center gap-1">
                  <RefreshCw className="h-3 w-3" /> 升级旧文档索引
                </span>
                <span className="rounded-full bg-warning/15 px-1.5 py-0.5 text-[10px]">
                  {upgradeableCount}
                </span>
              </button>
            )}
            {permissions?.can_manage_members && (
              <button
                onClick={openSources}
                className="flex w-full items-center justify-center gap-1 rounded-md border border-border bg-surface px-2 py-1.5 text-[12px] font-medium hover:bg-surface-2"
              >
                <Cloud className="h-3 w-3" /> 文档源
              </button>
            )}
          </div>
        )}
      </div>

      {/* Folder tree */}
      <div className="border-b border-border">
        <button
          onClick={() => setTreeOpen((v) => !v)}
          className="w-full px-4 py-2 flex items-center gap-2 text-[10.5px] font-semibold uppercase tracking-[0.14em] text-muted-foreground hover:text-foreground transition"
        >
          <FolderTree className="h-3 w-3" />
          <span className="flex-1 text-left">文档分类</span>
          <span className="normal-case tracking-normal text-[11px] font-normal text-foreground/70 truncate max-w-[130px]">
            {currentFolderLabel}
          </span>
          {treeOpen ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
        </button>
        {treeOpen && (
          <div className="max-h-[240px] overflow-y-auto pb-2">
            <FolderRow
              label="全部文档"
              emoji="📚"
              count={docs.length}
              active={selectedFolder === "all"}
              onClick={() => setSelectedFolder("all")}
            />
            {folders.map((f) => (
              <FolderRow
                key={f.id}
                label={f.name}
                emoji={f.icon || "📁"}
                count={docs.filter((d) => d.folder_id === f.id).length}
                active={selectedFolder === f.id}
                onClick={() => setSelectedFolder(f.id)}
                noCloud={Boolean(contentPolicyBadge(f.ai_content_policy))}
              />
            ))}
          </div>
        )}
      </div>

      {/* Doc list */}
      <div className="flex-1 min-h-0 overflow-y-auto">
        <div className="px-4 py-2 text-[10.5px] uppercase tracking-wider text-muted-foreground flex items-center justify-between">
          <span>{query ? "搜索结果" : "本目录"}</span>
          <span className="tabular-nums">{filtered.length}</span>
        </div>
        {filtered.length === 0 && (
          <div className="px-3 py-8 text-center text-[12px] text-muted-foreground">
            {query ? "没有匹配的文档" : "该目录下暂无文档"}
          </div>
        )}
        {filtered.map((d) => {
          const tagColor = tagColorMap[d.tags?.category || ""] || "chart-1";
          return (
            <button
              key={d.id}
              onClick={() => onSelect(d)}
              className={cn(
                "w-full text-left px-4 py-2.5 border-l-2 transition group",
                activeDocId === d.id
                  ? "border-l-gold bg-surface"
                  : "border-l-transparent hover:bg-surface/60",
              )}
            >
              <div className="flex items-start gap-2">
                <FileText className={cn("h-3.5 w-3.5 mt-0.5 shrink-0", `text-${tagColor}`)} />
                <div className="min-w-0 flex-1">
                  <div className="flex items-start gap-1.5">
                    <div className="min-w-0 flex-1 text-[12.5px] font-medium leading-snug text-foreground line-clamp-2">
                      {d.title}
                    </div>
                    {contentPolicyBadge(d.ai_content_policy, d.effective_ai_content_policy) && (
                      <span className="shrink-0 rounded border border-gold/30 bg-gold/10 px-1 py-0.5 text-[8.5px] font-medium text-gold">
                        {contentPolicyBadge(d.ai_content_policy, d.effective_ai_content_policy)}
                      </span>
                    )}
                  </div>
                  <div className="mt-1 text-[10.5px] text-muted-foreground">
                    {new Date(d.updated_at).toLocaleDateString()} · {Math.round(d.file_size / 1024)}
                    KB
                  </div>
                  {d.tags?.category && (
                    <div className="mt-1 flex items-center gap-1.5 flex-wrap">
                      <span
                        className={cn(
                          "inline-flex rounded px-1.5 py-0.5 text-[9.5px] font-medium border",
                          `text-${tagColor} border-${tagColor}/25 bg-${tagColor}/8`,
                        )}
                      >
                        {d.tags.category}
                      </span>
                      {d.tags?.confidence && (
                        <span className="inline-flex rounded px-1.5 py-0.5 text-[9.5px] text-muted-foreground border border-border bg-surface">
                          AI {Math.round(Number(d.tags.confidence) * 100)}%
                        </span>
                      )}
                      {typeof d.tags?.confirmed === "boolean" && !d.tags.confirmed && (
                        <span className="inline-flex rounded px-1.5 py-0.5 text-[9.5px] text-warning border border-warning/30 bg-warning/10">
                          待确认
                        </span>
                      )}
                      {Array.isArray(d.tags?.labels) &&
                        d.tags.labels.slice(0, 2).map((label: string) => (
                          <span
                            key={label}
                            className="inline-flex rounded px-1.5 py-0.5 text-[9.5px] text-muted-foreground border border-border bg-surface"
                          >
                            #{label}
                          </span>
                        ))}
                    </div>
                  )}
                </div>
              </div>
            </button>
          );
        })}
      </div>

      {/* Footer */}
      <div className="border-t border-border px-4 py-2.5 flex items-center justify-between text-[11px] text-muted-foreground">
        <span>共 {docs.length} 篇</span>
        <button onClick={openTrash} className="hover:text-foreground">
          回收站
        </button>
      </div>

      {documentDraft && (
        <DocumentDraftEditor
          draft={documentDraft}
          folders={folders}
          onChange={setDocumentDraft}
          onSave={handleCreateDoc}
          onCancel={() => setDocumentDraft(cancelDocumentDraft(documentDraft))}
        />
      )}

      {showSources && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
          <div className="flex max-h-[82vh] w-full max-w-2xl flex-col rounded-xl border border-border bg-card shadow-2xl">
            <div className="flex items-start justify-between border-b border-border px-6 py-4">
              <div>
                <h3 className="text-[16px] font-semibold text-foreground">文档源</h3>
                <p className="mt-1 text-[12px] text-muted-foreground">
                  查看当前部署可用的文档入口，再执行真实可用的同步操作。
                </p>
              </div>
              <button onClick={closeSources} className="rounded-md p-1 hover:bg-muted">
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="flex-1 space-y-4 overflow-y-auto p-6">
              {localCapability && (
                <DesktopLocalSourcePanel
                  capability={localCapability}
                  sources={localSources}
                  files={localFiles}
                  jobs={localJobs}
                  busySourceId={sourceBusy}
                  trace={localTrace}
                  onSync={syncLocalSource}
                  onRefresh={openSources}
                />
              )}

              <div className="rounded-lg border border-gold/30 bg-gold/5 p-4">
                <div className="flex items-start gap-3">
                  <Cloud className="mt-0.5 h-5 w-5 shrink-0 text-gold" />
                  <div>
                    <div className="text-[13px] font-medium text-foreground">云盘只读同步</div>
                    <ul className="mt-2 space-y-1 text-[11px] leading-relaxed text-muted-foreground">
                      <li>· MDOS 只申请读取文档所需的权限，不反写或删除云盘原文件。</li>
                      <li>· OAuth 令牌由服务端加密保存，断开连接后停止后续同步。</li>
                      <li>· 文档统一转换为 Markdown，再进入分类、拆分和可信索引。</li>
                    </ul>
                  </div>
                </div>
              </div>

              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <div className="inline-flex items-center gap-1.5 text-[11px] font-medium text-foreground">
                    <Cloud className="h-3.5 w-3.5 text-muted-foreground" /> 企业云盘
                  </div>
                  <span className="text-[10px] text-muted-foreground">点击查看接入方式</span>
                </div>
                <div className="grid gap-2 sm:grid-cols-2">
                  {cloudSourceCatalog.map((source) => (
                    <button
                      type="button"
                      key={source.name}
                      onClick={() => selectConnector(source)}
                      className={cn(
                        "group flex items-center gap-3 rounded-lg border bg-background px-3 py-2.5 text-left transition hover:border-gold/50 hover:bg-gold/5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gold/50",
                        selectedConnector?.name === source.name
                          ? "border-gold/60 bg-gold/5"
                          : "border-border",
                      )}
                      aria-label={`查看 ${source.name} 接入方式`}
                    >
                      <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-border bg-surface font-mono text-[10px] font-semibold text-foreground">
                        {source.code}
                      </div>
                      <div className="min-w-0 flex-1">
                        <div className="truncate text-[11.5px] font-medium text-foreground">
                          {source.name}
                        </div>
                        <div className="truncate text-[10px] text-muted-foreground">
                          {source.detail}
                        </div>
                        <div className="mt-1 text-[9.5px] text-muted-foreground">
                          {providerStatusFor(source.provider) === "available"
                            ? "可以连接"
                            : providerStatusFor(source.provider) === "needs_configuration"
                              ? "服务端待配置"
                              : "待接入"}
                        </div>
                      </div>
                      <ArrowRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground transition group-hover:translate-x-0.5 group-hover:text-gold" />
                    </button>
                  ))}
                </div>
              </div>

              {selectedConnector && (
                <section
                  ref={connectorPanelRef}
                  aria-live="polite"
                  className="overflow-hidden rounded-lg border border-gold/35 bg-gold/5"
                >
                  <div className="flex items-start justify-between gap-4 border-b border-gold/20 px-4 py-3">
                    <div className="flex min-w-0 items-start gap-3">
                      <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md border border-gold/30 bg-background font-mono text-[10px] font-semibold text-gold">
                        {selectedConnector.code}
                      </div>
                      <div className="min-w-0">
                        <div className="text-[13px] font-semibold text-foreground">
                          {selectedConnector.name} 接入配置
                        </div>
                        <div className="mt-0.5 text-[10.5px] text-muted-foreground">
                          {selectedConnector.auth}
                        </div>
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => setSelectedConnector(null)}
                      className="rounded-md p-1 text-muted-foreground hover:bg-background hover:text-foreground"
                      aria-label="关闭接入说明"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </div>
                  <div className="grid gap-4 px-4 py-3 sm:grid-cols-[1fr_auto] sm:items-end">
                    <div>
                      <div className="flex items-center gap-1.5 text-[10.5px] font-medium text-foreground">
                        <ShieldCheck className="h-3.5 w-3.5 text-gold" /> 接入前需要完成
                      </div>
                      <ul className="mt-2 grid gap-1 text-[10.5px] leading-relaxed text-muted-foreground sm:grid-cols-3">
                        {selectedConnector.requirements.map((requirement, index) => (
                          <li key={requirement} className="flex gap-1.5">
                            <span className="font-mono text-gold">0{index + 1}</span>
                            <span>{requirement}</span>
                          </li>
                        ))}
                      </ul>
                      <p className="mt-2 text-[10px] leading-relaxed text-muted-foreground">
                        {selectedConnector.provider === "microsoft_graph"
                          ? "授权、令牌加密、增量同步和文档库范围选择已接入；连接后可选择个人 OneDrive 或 SharePoint 文档库。"
                          : "该云盘仍在待接入队列，不会显示虚假的连接状态。"}
                      </p>
                    </div>
                    {providerStatusFor(selectedConnector.provider) === "available" ? (
                      <button
                        type="button"
                        onClick={() => connectCloudSource(selectedConnector)}
                        disabled={sourceBusy === selectedConnector.provider}
                        className="inline-flex h-9 shrink-0 items-center justify-center gap-1.5 rounded-md bg-primary px-3 text-[11px] font-medium text-primary-foreground transition hover:opacity-90 disabled:opacity-50"
                      >
                        {sourceBusy === selectedConnector.provider && (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        )}
                        连接 {selectedConnector.name}
                      </button>
                    ) : selectedConnector.setupUrl ? (
                      <a
                        href={selectedConnector.setupUrl}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex h-9 shrink-0 items-center justify-center gap-1.5 rounded-md bg-primary px-3 text-[11px] font-medium text-primary-foreground transition hover:opacity-90"
                      >
                        {providerStatusFor(selectedConnector.provider) === "needs_configuration"
                          ? "配置服务端应用"
                          : (selectedConnector.setupLabel ?? "查看官方接入说明")}
                        <ExternalLink className="h-3 w-3" />
                      </a>
                    ) : (
                      <span className="inline-flex h-9 shrink-0 items-center justify-center rounded-md border border-border bg-background px-3 text-[10.5px] text-muted-foreground">
                        站内凭据表单待开发
                      </span>
                    )}
                  </div>
                </section>
              )}

              <div className="space-y-2">
                <div className="text-[11px] font-medium text-muted-foreground">已连接云盘</div>
                {sources.length === 0 && (
                  <div className="rounded-lg border border-dashed border-border py-8 text-center text-[12px] text-muted-foreground">
                    尚未连接云盘
                  </div>
                )}
                {sources.map((source) => (
                  <div key={source.id} className="rounded-lg border border-border p-3">
                    <div className="flex items-start gap-3">
                      <Cloud className="mt-0.5 h-4 w-4 text-gold" />
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2">
                          <span className="text-[13px] font-medium">{source.name}</span>
                          <span className="rounded bg-surface-2 px-1.5 py-0.5 text-[10px] text-muted-foreground">
                            {source.status}
                          </span>
                        </div>
                        <div className="mt-1 truncate text-[10.5px] text-muted-foreground">
                          {source.connection_config?.drive_name ?? source.kind}
                        </div>
                        {source.last_scan_at && (
                          <div className="mt-1 text-[10.5px] text-muted-foreground">
                            上次同步：{new Date(source.last_scan_at).toLocaleString()}
                          </div>
                        )}
                        {source.auto_sync && source.next_sync_at && (
                          <div className="mt-1 flex items-center gap-1 text-[10.5px] text-muted-foreground">
                            <Clock3 className="h-3 w-3" /> 下次同步：
                            {new Date(source.next_sync_at).toLocaleString()}
                          </div>
                        )}
                        {source.last_error && (
                          <div className="mt-1 text-[10.5px] text-destructive">
                            {source.last_error}
                          </div>
                        )}
                      </div>
                      {source.enabled &&
                        providerStatuses.find((provider) => provider.provider === source.kind)
                          ?.supports_incremental_sync && (
                          <button
                            onClick={() => syncCloudSource(source)}
                            disabled={sourceBusy === source.id}
                            title="增量同步"
                            className="rounded-md p-1.5 text-muted-foreground hover:bg-gold/10 hover:text-gold disabled:opacity-50"
                          >
                            {sourceBusy === source.id ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <RefreshCw className="h-3.5 w-3.5" />
                            )}
                          </button>
                        )}
                      {source.enabled && (
                        <>
                          <button
                            onClick={() => openScope(source)}
                            disabled={scopeBusy && scopeSourceId === source.id}
                            title="选择同步文档库"
                            className="rounded-md p-1.5 text-muted-foreground hover:bg-gold/10 hover:text-gold disabled:opacity-50"
                          >
                            <Library className="h-3.5 w-3.5" />
                          </button>
                          <button
                            onClick={() => disconnectSource(source)}
                            title="断开云盘连接"
                            className="rounded-md p-1.5 text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
                          >
                            <Unplug className="h-3.5 w-3.5" />
                          </button>
                        </>
                      )}
                    </div>
                    {scopeSourceId === source.id && source.enabled && (
                      <div className="mt-3 space-y-3 border-t border-border pt-3">
                        <div className="flex items-center gap-2 rounded-md border border-border bg-background p-2">
                          <Clock3 className="h-3.5 w-3.5 text-gold" />
                          <div className="min-w-0 flex-1 text-[10.5px] font-medium">
                            自动增量同步
                          </div>
                          <select
                            value={source.sync_interval_minutes || 60}
                            onChange={(event) =>
                              updateSourceSchedule(source, true, Number(event.target.value))
                            }
                            disabled={scopeBusy}
                            className="h-7 rounded border border-border bg-surface px-1.5 text-[10px]"
                            aria-label="自动同步间隔"
                          >
                            <option value={15}>每 15 分钟</option>
                            <option value={60}>每小时</option>
                            <option value={360}>每 6 小时</option>
                            <option value={1440}>每天</option>
                          </select>
                          <button
                            type="button"
                            onClick={() => updateSourceSchedule(source, !source.auto_sync)}
                            disabled={scopeBusy}
                            className={cn(
                              "h-7 rounded-md px-2 text-[10px] font-medium transition disabled:opacity-50",
                              source.auto_sync
                                ? "bg-emerald-500/15 text-emerald-600 hover:bg-emerald-500/20"
                                : "border border-border text-muted-foreground hover:bg-surface",
                            )}
                          >
                            {source.auto_sync ? "已开启" : "开启"}
                          </button>
                        </div>
                        <div className="flex items-center justify-between gap-2">
                          <div className="text-[10.5px] font-medium text-foreground">
                            选择同步文档库
                          </div>
                          <button
                            type="button"
                            onClick={() => loadScopeDrives(source)}
                            disabled={scopeBusy}
                            className="rounded border border-border px-2 py-1 text-[10px] text-muted-foreground hover:bg-surface"
                          >
                            我的 OneDrive
                          </button>
                        </div>
                        <div className="flex gap-2">
                          <input
                            value={scopeQuery}
                            onChange={(event) => setScopeQuery(event.target.value)}
                            onKeyDown={(event) => {
                              if (event.key === "Enter") searchSharePointSites(source);
                            }}
                            placeholder="搜索 SharePoint 站点"
                            className="h-8 min-w-0 flex-1 rounded-md border border-border bg-background px-2 text-[11px] outline-none focus:border-gold/60"
                          />
                          <button
                            type="button"
                            onClick={() => searchSharePointSites(source)}
                            disabled={scopeBusy || !scopeQuery.trim()}
                            className="h-8 rounded-md border border-border px-2.5 text-[10.5px] hover:bg-surface disabled:opacity-50"
                          >
                            搜索
                          </button>
                        </div>
                        {scopeSites.length > 0 && (
                          <div className="flex flex-wrap gap-1.5">
                            {scopeSites.map((site) => (
                              <button
                                type="button"
                                key={site.id}
                                onClick={() => loadScopeDrives(source, site)}
                                disabled={scopeBusy}
                                className={cn(
                                  "rounded-md border px-2 py-1 text-[10px] transition",
                                  scopeSite?.id === site.id
                                    ? "border-gold/60 bg-gold/10 text-foreground"
                                    : "border-border text-muted-foreground hover:bg-surface",
                                )}
                              >
                                {site.display_name}
                              </button>
                            ))}
                          </div>
                        )}
                        <div className="space-y-1.5">
                          {scopeBusy && (
                            <div className="flex items-center gap-1.5 py-2 text-[10.5px] text-muted-foreground">
                              <Loader2 className="h-3 w-3 animate-spin" /> 读取可用文档库…
                            </div>
                          )}
                          {!scopeBusy && scopeDrives.length === 0 && (
                            <div className="py-2 text-[10.5px] text-muted-foreground">
                              当前范围没有可用文档库
                            </div>
                          )}
                          {!scopeBusy &&
                            scopeDrives.map((drive) => {
                              const selected = source.connection_config?.drive_id === drive.id;
                              return (
                                <button
                                  type="button"
                                  key={drive.id}
                                  onClick={() => !selected && selectScopeDrive(source, drive)}
                                  disabled={selected}
                                  className="flex w-full items-center gap-2 rounded-md border border-border bg-background px-2.5 py-2 text-left hover:border-gold/40 disabled:cursor-default disabled:bg-gold/5"
                                >
                                  <Library className="h-3.5 w-3.5 shrink-0 text-gold" />
                                  <span className="min-w-0 flex-1 truncate text-[11px]">
                                    {drive.name}
                                  </span>
                                  <span className="text-[9.5px] text-muted-foreground">
                                    {drive.drive_type}
                                  </span>
                                  {selected && <Check className="h-3.5 w-3.5 text-emerald-500" />}
                                </button>
                              );
                            })}
                        </div>
                        <p className="text-[9.5px] leading-relaxed text-muted-foreground">
                          为避免旧索引混入新范围，首次同步后请新建连接，而不是切换文档库。
                        </p>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}

      {showTrash && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
          <div className="flex max-h-[72vh] w-full max-w-lg flex-col rounded-xl border border-border bg-card shadow-2xl">
            <div className="flex items-center justify-between border-b border-border px-5 py-4">
              <div>
                <h3 className="text-[16px] font-semibold">回收站</h3>
                <p className="mt-1 text-[11px] text-muted-foreground">
                  删除及 AI 合并归档的文档可在这里恢复。
                </p>
              </div>
              <button onClick={() => setShowTrash(false)} className="rounded-md p-1 hover:bg-muted">
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="flex-1 space-y-2 overflow-y-auto p-4">
              {trashedDocs.length === 0 && (
                <div className="py-10 text-center text-[12px] text-muted-foreground">
                  回收站为空
                </div>
              )}
              {trashedDocs.map((doc) => (
                <div
                  key={doc.id}
                  className="flex items-center gap-3 rounded-lg border border-border px-3 py-2.5"
                >
                  <FileText className="h-4 w-4 text-muted-foreground" />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[12.5px] font-medium">{doc.title}</div>
                    <div className="mt-0.5 text-[10.5px] text-muted-foreground">
                      {doc.deletion_reason || "用户删除"}
                      {doc.deleted_at ? ` · ${new Date(doc.deleted_at).toLocaleString()}` : ""}
                    </div>
                  </div>
                  <button
                    onClick={() => restoreDocument(doc)}
                    disabled={restoringId === doc.id}
                    className="inline-flex items-center gap-1 rounded-md border border-border px-2.5 py-1.5 text-[11px] hover:bg-surface disabled:opacity-50"
                  >
                    {restoringId === doc.id ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <RotateCcw className="h-3 w-3" />
                    )}
                    恢复
                  </button>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function FolderRow({
  label,
  emoji,
  count,
  active,
  onClick,
  noCloud = false,
}: {
  label: string;
  emoji: string;
  count: number;
  active: boolean;
  onClick: () => void;
  noCloud?: boolean;
}) {
  return (
    <div
      onClick={onClick}
      className={cn(
        "flex items-center gap-2 pl-3 pr-3 py-1.5 cursor-pointer text-[12.5px]",
        active
          ? "bg-surface text-foreground font-medium"
          : "text-muted-foreground hover:bg-surface/60",
      )}
    >
      <span className="w-3" />
      <span>{emoji}</span>
      <span className="flex-1 truncate">{label}</span>
      {noCloud && (
        <span className="rounded border border-gold/30 bg-gold/10 px-1 py-0.5 text-[8px] font-medium text-gold">
          永不外发
        </span>
      )}
      <span className="text-[10px] tabular-nums opacity-60">{count}</span>
    </div>
  );
}
