// Keep browser requests same-origin in local development. Vite proxies /api to
// the FastAPI server, avoiding cross-port/CORS restrictions in embedded browsers.
import type { ProductCapabilities } from "../product-capabilities";
import { readOrganizeStream, type OrganizeProgress } from "../organize-stream.ts";

const API_BASE = "/api/v1";
let desktopApiBase: string | null = null;
let desktopAccessToken: string | null = null;

export function configureDesktopAPI(apiBase: string, accessToken: string): void {
  const url = new URL(apiBase);
  const port = Number(url.port);
  if (
    url.protocol !== "http:" ||
    url.hostname !== "127.0.0.1" ||
    !url.port ||
    !Number.isInteger(port) ||
    port < 1 ||
    port > 65535 ||
    url.pathname !== "/" ||
    url.search ||
    url.hash ||
    url.username ||
    url.password ||
    !accessToken
  ) {
    throw new Error("desktop_api_configuration_invalid");
  }
  desktopApiBase = url.origin;
  desktopAccessToken = accessToken;
}

export function clearDesktopAPI(): void {
  desktopApiBase = null;
  desktopAccessToken = null;
}

export function isDesktopAPIConfigured(): boolean {
  return desktopApiBase !== null;
}

export class APIError extends Error {
  readonly status: number;
  readonly code: string | null;
  readonly recoveryAction: string | null;
  readonly retryable: boolean | null;
  readonly workflowId: string | null;
  readonly researchJobId: string | null;

  constructor(
    message: string,
    status: number,
    code: string | null = null,
    recoveryAction: string | null = null,
    workflowRecovery: { retryable?: boolean; workflowId?: string; researchJobId?: string } = {},
  ) {
    super(message);
    this.name = "APIError";
    this.status = status;
    this.code = code;
    this.recoveryAction = recoveryAction;
    this.retryable = workflowRecovery.retryable ?? null;
    this.workflowId = workflowRecovery.workflowId ?? null;
    this.researchJobId = workflowRecovery.researchJobId ?? null;
  }
}

export function parseAPIErrorPayload(payload: unknown, status: number): APIError {
  const fallback = `API error: ${status}`;
  if (!payload || typeof payload !== "object") {
    return new APIError(fallback, status);
  }

  const record = payload as Record<string, unknown>;
  const envelope = record.error ?? record.detail;
  if (envelope && typeof envelope === "object") {
    const error = envelope as Record<string, unknown>;
    return new APIError(
      typeof error.message === "string" ? error.message : fallback,
      status,
      typeof error.code === "string" ? error.code : null,
      typeof error.recovery_action === "string" ? error.recovery_action : null,
      {
        retryable: typeof error.retryable === "boolean" ? error.retryable : undefined,
        workflowId: typeof error.workflow_id === "string" ? error.workflow_id : undefined,
        researchJobId:
          typeof error.research_job_id === "string" ? error.research_job_id : undefined,
      },
    );
  }

  return new APIError(typeof record.detail === "string" ? record.detail : fallback, status);
}

export type DocumentEvidenceState = "loading" | "error" | "empty" | "ready";
export type DocumentVisibility = "organization" | "private";

export function documentEvidenceState(
  loading: boolean,
  error: string | null,
  itemCount: number,
): DocumentEvidenceState {
  if (loading) return "loading";
  if (error) return "error";
  return itemCount === 0 ? "empty" : "ready";
}

export function canRestoreDocumentVersion(
  canWrite: boolean,
  isLocked: boolean,
  sourceReadOnly: boolean,
  currentVersion: number,
  targetVersion: number,
): boolean {
  return canWrite && !isLocked && !sourceReadOnly && targetVersion < currentVersion;
}

export async function confirmDocumentVersionRestore<T>({
  allowed,
  confirm,
  restore,
  onRestored,
}: {
  allowed: boolean;
  confirm: () => boolean;
  restore: () => Promise<T>;
  onRestored: (value: T) => void;
}): Promise<{ status: "forbidden" | "cancelled" } | { status: "restored"; value: T }> {
  if (!allowed) return { status: "forbidden" };
  if (!confirm()) return { status: "cancelled" };
  const value = await restore();
  onRestored(value);
  return { status: "restored", value };
}

function apiUrl(path: string): URL {
  if (desktopApiBase) return new URL(`${API_BASE}${path}`, `${desktopApiBase}/`);
  const origin = typeof window === "undefined" ? "http://localhost" : window.location.origin;
  return new URL(`${API_BASE}${path}`, origin);
}

function getToken(): string | null {
  if (desktopApiBase) return desktopAccessToken;
  if (typeof window === "undefined") return null;
  return localStorage.getItem("mdos_token");
}

function setToken(token: string) {
  if (desktopApiBase) {
    desktopAccessToken = token;
    return;
  }
  if (typeof window === "undefined") return;
  localStorage.setItem("mdos_token", token);
}

function clearToken() {
  if (desktopApiBase) {
    desktopAccessToken = null;
    return;
  }
  if (typeof window === "undefined") return;
  localStorage.removeItem("mdos_token");
}

function recoverFromUnauthorized(): void {
  const desktop = isDesktopAPIConfigured();
  clearToken();
  if (typeof window === "undefined") return;
  if (desktop) {
    window.dispatchEvent(new Event("mdos:desktop-rebootstrap"));
  } else {
    window.location.href = "/login";
  }
}

async function request<T>(
  method: string,
  path: string,
  options: { body?: any; params?: Record<string, string | number | boolean | undefined> } = {},
): Promise<T> {
  const url = apiUrl(path);
  if (options.params) {
    Object.entries(options.params).forEach(([k, v]) => {
      if (v !== undefined) url.searchParams.set(k, String(v));
    });
  }

  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const token = getToken();
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(url.toString(), {
    method,
    headers,
    body: options.body ? JSON.stringify(options.body) : undefined,
  });

  if (res.status === 401 && path !== "/auth/login") {
    recoverFromUnauthorized();
  }

  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw parseAPIErrorPayload(err, res.status);
  }

  if (res.status === 204) return undefined as T;
  return res.json();
}

// Auth
export const authAPI = {
  login: (email: string, password: string, totpCode?: string) =>
    request<{ access_token: string; user: User }>("POST", "/auth/login", {
      body: { email, password, totp_code: totpCode },
    }),
  register: (email: string, password: string, full_name: string) =>
    request<{ access_token: string; user: User }>("POST", "/auth/register", {
      body: { email, password, full_name },
    }),
  me: () => request<User>("GET", "/auth/me"),
  updateMe: (data: { full_name?: string; position?: string; phone?: string }) =>
    request<User>("PUT", "/auth/me", { body: data }),
  changePassword: (data: { current_password: string; new_password: string }) =>
    request<{ message: string }>("PUT", "/auth/password", { body: data }),
  organizations: () => request<Organization[]>("GET", "/auth/organizations"),
  twoFaStatus: () => request<{ enabled: boolean }>("GET", "/auth/2fa/status"),
  twoFaSetup: () => request<{ secret: string; otpauth_url: string }>("GET", "/auth/2fa/setup"),
  twoFaVerify: (code: string) =>
    request<{ message: string; enabled: boolean }>("POST", "/auth/2fa/verify", {
      body: { code },
    }),
  twoFaDisable: (code: string) =>
    request<{ message: string; enabled: boolean }>("POST", "/auth/2fa/disable", {
      body: { code },
    }),
  acceptInvitation: (token: string, password: string, fullName: string) =>
    request<{ access_token: string; user: User }>("POST", "/auth/invitations/accept", {
      body: { token, password, full_name: fullName },
    }),
};

// Organizations
export const orgAPI = {
  list: () => request<Organization[]>("GET", "/organizations"),
  get: (id: string) => request<Organization>("GET", `/organizations/${id}`),
  update: (id: string, data: { name?: string; description?: string }) =>
    request<Organization>("PUT", `/organizations/${id}`, { body: data }),
  members: (id: string) => request<Member[]>("GET", `/organizations/${id}/members`),
  myRole: (id: string) => request<MemberMeResponse>("GET", `/organizations/${id}/members/me`),
  addMember: (id: string, data: { email: string; role?: string; department?: string }) =>
    request<MemberInviteResult>("POST", `/organizations/${id}/members`, { body: data }),
  updateMember: (id: string, memberId: string, data: { role?: string; department?: string }) =>
    request<Member>("PUT", `/organizations/${id}/members/${memberId}`, { body: data }),
  removeMember: (id: string, memberId: string) =>
    request<void>("DELETE", `/organizations/${id}/members/${memberId}`),
  getSettings: (id: string) =>
    request<OrganizationSettings>("GET", `/organizations/${id}/settings`),
  updateSettings: (id: string, data: Partial<OrganizationSettingsUpdate>) =>
    request<OrganizationSettings>("PUT", `/organizations/${id}/settings`, { body: data }),
  testSmtp: (id: string) =>
    request<{ success: boolean; message: string }>(
      "POST",
      `/organizations/${id}/settings/test-email`,
    ),
  testIntegration: (id: string, integration: string) =>
    request<{ success: boolean; message: string }>(
      "POST",
      `/organizations/${id}/settings/test-integration`,
      { params: { integration } },
    ),
  exportData: (id: string) =>
    request<Record<string, unknown>>("GET", `/organizations/${id}/export`),
  importData: (id: string, data: Record<string, unknown>, overwrite = false) =>
    request<{ ok: boolean; stats: Record<string, number> }>("POST", `/organizations/${id}/import`, {
      params: { overwrite },
      body: data,
    }),
};

export const settingsAPI = {
  get: (orgId: string) => request<OrganizationSettings>("GET", `/organizations/${orgId}/settings`),
  aiCapability: (orgId: string) =>
    request<AICapabilitySnapshot>("GET", `/organizations/${orgId}/settings/ai-capability`),
  updateAIExecution: (orgId: string, data: AIExecutionSettingsUpdate) =>
    request<OrganizationSettings>("PUT", `/organizations/${orgId}/settings`, { body: data }),
};

export const capabilitiesAPI = {
  get: () => request<ProductCapabilities>("GET", "/capabilities"),
};

// Documents
export const docAPI = {
  listFolders: (orgId: string, parentId?: string) =>
    request<Folder[]>("GET", "/documents/folders", {
      params: { org_id: orgId, parent_id: parentId },
    }),
  createFolder: (orgId: string, data: { name: string; parent_id?: string; icon?: string }) =>
    request<Folder>("POST", "/documents/folders", { params: { org_id: orgId }, body: data }),
  list: (orgId: string, folderId?: string) =>
    request<Document[]>("GET", "/documents", { params: { org_id: orgId, folder_id: folderId } }),
  get: (orgId: string, docId: string) =>
    request<Document>("GET", `/documents/${docId}`, { params: { org_id: orgId } }),
  create: (
    orgId: string,
    data: {
      title: string;
      folder_id?: string;
      content?: string;
      file_type?: string;
      tags?: Record<string, any>;
      visibility?: DocumentVisibility;
      allowed_user_ids?: string[];
    },
  ) => request<Document>("POST", "/documents", { params: { org_id: orgId }, body: data }),
  update: (
    orgId: string,
    docId: string,
    data: {
      title?: string;
      content?: string;
      folder_id?: string;
      tags?: Record<string, any>;
      visibility?: DocumentVisibility;
      allowed_user_ids?: string[];
    },
  ) => request<Document>("PUT", `/documents/${docId}`, { params: { org_id: orgId }, body: data }),
  updateAIContentPolicy: (orgId: string, docId: string, policy: AIContentPolicy) =>
    request<Document>("PUT", `/documents/${docId}`, {
      params: { org_id: orgId },
      body: { ai_content_policy: policy },
    }),
  setLocked: async (
    orgId: string,
    docId: string,
    locked: boolean,
    existingTags: Record<string, any> = {},
  ) => {
    try {
      return await request<Document>("POST", `/documents/${docId}/lock`, {
        params: { org_id: orgId },
        body: { locked },
      });
    } catch (error) {
      if (!/not found/i.test(error instanceof Error ? error.message : "")) throw error;
      return request<Document>("PUT", `/documents/${docId}`, {
        params: { org_id: orgId },
        body: { tags: { ...existingTags, locked } },
      });
    }
  },
  delete: (orgId: string, docId: string) =>
    request<void>("DELETE", `/documents/${docId}`, { params: { org_id: orgId } }),
  trash: (orgId: string) =>
    request<Document[]>("GET", "/documents/trash", { params: { org_id: orgId } }),
  restoreDeleted: (orgId: string, docId: string) =>
    request<Document>("POST", `/documents/${docId}/restore-deleted`, {
      params: { org_id: orgId },
    }),
  listVersions: (orgId: string, docId: string) =>
    request<DocumentVersion[]>("GET", `/documents/${docId}/versions`, {
      params: { org_id: orgId },
    }),
  restoreVersion: (orgId: string, docId: string, versionId: string) =>
    request<Document>("POST", `/documents/${docId}/versions/${versionId}/restore`, {
      params: { org_id: orgId },
    }),
  organize: (orgId: string) =>
    request<OrganizePlan>("POST", "/documents/organize", { params: { org_id: orgId } }),
  organizeStream: async (
    orgId: string,
    onProgress: (event: OrganizeProgress) => void,
    signal: AbortSignal,
  ) => {
    const url = apiUrl("/documents/organize/stream");
    url.searchParams.set("org_id", orgId);
    const token = getToken();
    const response = await fetch(url, {
      method: "POST",
      signal,
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (response.status === 401) recoverFromUnauthorized();
    if (!response.ok)
      throw parseAPIErrorPayload(await response.json().catch(() => null), response.status);
    return readOrganizeStream(response, onProgress);
  },
  organizeApply: (orgId: string, groups: OrganizeApplyGroup[]) =>
    request<{
      applied: {
        master_id: string;
        master_title: string;
        version: number;
        removed_ids: string[];
      }[];
    }>("POST", "/documents/organize/apply", { params: { org_id: orgId }, body: { groups } }),
  pendingReviews: (orgId: string) =>
    request<{ items: PendingKnowledgeReview[] }>("GET", "/documents/reviews/pending", {
      params: { org_id: orgId },
    }),
  confirmAllPendingReviews: (orgId: string) =>
    request<{ requested: number; confirmed: number; skipped_locked: number }>(
      "POST",
      "/documents/reviews/confirm-all",
      { params: { org_id: orgId } },
    ),
  audit: (orgId: string) =>
    request<{ items: KnowledgeAuditEvent[] }>("GET", "/documents/audit", {
      params: { org_id: orgId },
    }),
  parseArtifacts: (orgId: string, docId: string) =>
    request<ParseArtifact[]>("GET", `/documents/${docId}/parse-artifacts`, {
      params: { org_id: orgId },
    }),
  processing: (orgId: string, docId: string) =>
    request<DocumentProcessingState>("GET", `/documents/${docId}/processing`, {
      params: { org_id: orgId },
    }),
  retryProcessing: (orgId: string, docId: string) =>
    request<DocumentProcessingState>("POST", `/documents/${docId}/processing/retry`, {
      params: { org_id: orgId },
    }),
  analysis: (orgId: string, docId: string) =>
    request<DocumentAnalysisState>("GET", `/documents/${docId}/analysis`, {
      params: { org_id: orgId },
    }),
  retryAnalysis: (orgId: string, docId: string) =>
    request<DocumentAnalysisState>("POST", `/documents/${docId}/analysis/retry`, {
      params: { org_id: orgId },
    }),
  structure: (orgId: string, docId: string) =>
    request<DocumentStructure>("GET", `/documents/${docId}/structure`, {
      params: { org_id: orgId },
    }),
  rebuildStructure: (orgId: string, docId: string) =>
    request<DocumentStructure>("POST", `/documents/${docId}/structure/rebuild`, {
      params: { org_id: orgId },
    }),
  structureUpgradePlan: (orgId: string) =>
    request<DocumentStructureUpgradePlan>("GET", "/documents/structure-upgrade/plan", {
      params: { org_id: orgId },
    }),
  applyStructureUpgrade: (orgId: string, documentIds: string[]) =>
    request<DocumentStructureUpgradeResult>("POST", "/documents/structure-upgrade/apply", {
      params: { org_id: orgId },
      body: { document_ids: documentIds },
    }),
  relations: (orgId: string, docId: string) =>
    request<DocumentRelation[]>("GET", `/documents/${docId}/relations`, {
      params: { org_id: orgId },
    }),
  analyzeRelations: (orgId: string, docId: string) =>
    request<DocumentRelation[]>("POST", `/documents/${docId}/relations/analyze`, {
      params: { org_id: orgId },
    }),
  reviewRelation: (
    orgId: string,
    docId: string,
    relationId: string,
    status: "confirmed" | "dismissed",
  ) =>
    request<DocumentRelation>("PATCH", `/documents/${docId}/relations/${relationId}`, {
      params: { org_id: orgId },
      body: { status },
    }),
  upload: async (orgId: string, file: File, folderId?: string) => {
    const formData = new FormData();
    formData.append("file", file);
    const url = apiUrl("/documents/upload");
    url.searchParams.set("org_id", orgId);
    if (folderId) url.searchParams.set("folder_id", folderId);
    const headers: Record<string, string> = {};
    const token = getToken();
    if (token) headers["Authorization"] = `Bearer ${token}`;
    const response = await fetch(url.toString(), { method: "POST", headers, body: formData });
    if (response.status === 401) {
      recoverFromUnauthorized();
    }
    const payload = await response.json().catch(() => ({ detail: response.statusText }));
    if (!response.ok) {
      throw parseAPIErrorPayload(payload, response.status);
    }
    return payload as UploadResult;
  },
};

export const sourceAPI = {
  list: (orgId: string) => request<DataSource[]>("GET", "/sources", { params: { org_id: orgId } }),
  providers: (orgId: string) =>
    request<CloudProvider[]>("GET", "/sources/providers", { params: { org_id: orgId } }),
  capabilities: (_orgId: string) =>
    request<ConnectorCapabilities>("GET", "/sources/connector-capabilities"),
  authorizeMicrosoft: (orgId: string, data: { name: string }) =>
    request<CloudAuthorizeResponse>("POST", "/sources/providers/microsoft_graph/authorize", {
      params: { org_id: orgId },
      body: data,
    }),
  sync: (orgId: string, sourceId: string) =>
    request<IngestionJob>("POST", `/sources/${sourceId}/sync`, {
      params: { org_id: orgId },
    }),
  job: (orgId: string, jobId: string) =>
    request<IngestionJob>("GET", `/sources/jobs/${jobId}`, { params: { org_id: orgId } }),
  latestJob: (orgId: string, sourceId: string) =>
    request<IngestionJob | null>("GET", `/sources/${sourceId}/jobs/latest`, {
      params: { org_id: orgId },
    }),
  files: (orgId: string, sourceId: string) =>
    request<SourceFile[]>("GET", `/sources/${sourceId}/files`, { params: { org_id: orgId } }),
  sites: (orgId: string, sourceId: string, query: string) =>
    request<CloudSite[]>("GET", `/sources/${sourceId}/scope/sites`, {
      params: { org_id: orgId, query },
    }),
  drives: (orgId: string, sourceId: string, siteId?: string) =>
    request<CloudDrive[]>("GET", `/sources/${sourceId}/scope/drives`, {
      params: { org_id: orgId, site_id: siteId },
    }),
  updateScope: (orgId: string, sourceId: string, driveId: string, siteId?: string) =>
    request<DataSource>("PUT", `/sources/${sourceId}/scope`, {
      params: { org_id: orgId },
      body: { drive_id: driveId, site_id: siteId },
    }),
  updateSchedule: (orgId: string, sourceId: string, enabled: boolean, intervalMinutes: number) =>
    request<DataSource>("PUT", `/sources/${sourceId}/schedule`, {
      params: { org_id: orgId },
      body: { enabled, interval_minutes: intervalMinutes },
    }),
  retry: (orgId: string, jobId: string) =>
    request<IngestionJob>("POST", `/sources/jobs/${jobId}/retry`, {
      params: { org_id: orgId },
    }),
  disconnect: (orgId: string, sourceId: string) =>
    request<void>("DELETE", `/sources/${sourceId}`, { params: { org_id: orgId } }),
};

// Chat
export const chatAPI = {
  startResearch: (
    orgId: string,
    data: { request_id: string; message: string; project_id: string },
  ) => request<ResearchJob>("POST", "/chat/research", { params: { org_id: orgId }, body: data }),
  researchJobs: (orgId: string) =>
    request<ResearchJob[]>("GET", "/chat/research", { params: { org_id: orgId } }),
  researchJob: (orgId: string, jobId: string) =>
    request<ResearchJob>("GET", `/chat/research/${jobId}`, { params: { org_id: orgId } }),
  runResearch: (orgId: string, jobId: string) =>
    request<ChatResponse>("POST", `/chat/research/${jobId}/run`, { params: { org_id: orgId } }),
  conversations: (orgId: string) =>
    request<Conversation[]>("GET", "/chat/conversations", { params: { org_id: orgId } }),
  messages: (orgId: string, convId: string) =>
    request<Message[]>("GET", `/chat/conversations/${convId}/messages`, {
      params: { org_id: orgId },
    }),
  send: (
    orgId: string,
    data: {
      message: string;
      conversation_id?: string;
      agent_id?: string;
      document_id?: string;
      analysis_mode?: "answer" | "research";
    },
  ) => request<ChatResponse>("POST", "/chat/send", { params: { org_id: orgId }, body: data }),
  deleteConversation: (orgId: string, convId: string) =>
    request<void>("DELETE", `/chat/conversations/${convId}`, { params: { org_id: orgId } }),
};

// Agents
export const agentAPI = {
  list: (orgId: string) => request<Agent[]>("GET", "/agents", { params: { org_id: orgId } }),
  startConversation: (orgId: string, agentId: string) =>
    request<Conversation>("POST", `/agents/${agentId}/conversations`, {
      params: { org_id: orgId },
    }),
  create: (
    orgId: string,
    data: {
      name: string;
      slug: string;
      system_prompt: string;
      description?: string;
      icon?: string;
      category?: string;
      model?: string;
    },
  ) => request<Agent>("POST", "/agents", { params: { org_id: orgId }, body: data }),
};

// Comments
export const commentAPI = {
  list: (docId: string, orgId: string) =>
    request<Comment[]>("GET", `/comments/document/${docId}`, { params: { org_id: orgId } }),
  create: (
    docId: string,
    orgId: string,
    data: { content: string; parent_id?: string; mentions?: string[] },
  ) =>
    request<Comment>("POST", `/comments/document/${docId}`, {
      params: { org_id: orgId },
      body: data,
    }),
  delete: (commentId: string, orgId: string) =>
    request<void>("DELETE", `/comments/${commentId}`, { params: { org_id: orgId } }),
  members: (orgId: string) =>
    request<{ id: string; name: string; email: string; role: string }[]>(
      "GET",
      "/comments/members",
      { params: { org_id: orgId } },
    ),
  streamTicket: (docId: string, orgId: string) =>
    request<{ ticket: string }>("POST", `/comments/stream-ticket/${docId}`, {
      params: { org_id: orgId },
    }),
};

// Projects
export const projectAPI = {
  list: (orgId: string) => request<Project[]>("GET", "/projects", { params: { org_id: orgId } }),
  get: (orgId: string, projectId: string) =>
    request<Project>("GET", `/projects/${projectId}`, { params: { org_id: orgId } }),
  create: (
    orgId: string,
    data: { code: string; name: string; quarter?: string; health?: string; budget?: string },
  ) => request<Project>("POST", "/projects", { params: { org_id: orgId }, body: data }),
  update: (
    orgId: string,
    projectId: string,
    data: {
      code?: string;
      name?: string;
      quarter?: string;
      health?: string;
      budget?: string;
      progress?: number;
      members?: string[];
    },
  ) => request<Project>("PUT", `/projects/${projectId}`, { params: { org_id: orgId }, body: data }),
  delete: (orgId: string, projectId: string) =>
    request<void>("DELETE", `/projects/${projectId}`, { params: { org_id: orgId } }),
  tasks: (orgId: string, projectId: string) =>
    request<ProjectTask[]>("GET", `/projects/${projectId}/tasks`, { params: { org_id: orgId } }),
  createTask: (
    orgId: string,
    projectId: string,
    data: {
      title: string;
      description?: string;
      status?: string;
      priority?: string;
      assignee_user_id?: string;
      reviewers?: string[];
      due_label?: string;
      start_date?: string | null;
      due_date?: string | null;
      tags?: string[];
      progress?: number;
    },
  ) =>
    request<ProjectTask>("POST", `/projects/${projectId}/tasks`, {
      params: { org_id: orgId },
      body: data,
    }),
  updateTask: (
    orgId: string,
    projectId: string,
    taskId: string,
    data: {
      title?: string;
      description?: string;
      status?: string;
      priority?: string;
      assignee_user_id?: string;
      reviewers?: string[];
      due_label?: string;
      start_date?: string | null;
      due_date?: string | null;
      tags?: string[];
      progress?: number;
    },
  ) =>
    request<ProjectTask>("PUT", `/projects/${projectId}/tasks/${taskId}`, {
      params: { org_id: orgId },
      body: data,
    }),
  deleteTask: (orgId: string, projectId: string, taskId: string) =>
    request<void>("DELETE", `/projects/${projectId}/tasks/${taskId}`, {
      params: { org_id: orgId },
    }),
  reorderTasks: (orgId: string, projectId: string, taskIds: string[]) =>
    request<{ ok: boolean }>("PUT", `/projects/${projectId}/tasks/reorder`, {
      params: { org_id: orgId },
      body: { task_ids: taskIds },
    }),
  taskComments: (orgId: string, projectId: string, taskId: string) =>
    request<TaskComment[]>("GET", `/projects/${projectId}/tasks/${taskId}/comments`, {
      params: { org_id: orgId },
    }),
  addTaskComment: (orgId: string, projectId: string, taskId: string, content: string) =>
    request<TaskComment>("POST", `/projects/${projectId}/tasks/${taskId}/comments`, {
      params: { org_id: orgId },
      body: { content },
    }),
  markTaskCommentsRead: (orgId: string, projectId: string, taskId: string) =>
    request<{ ok: boolean }>("POST", `/projects/${projectId}/tasks/${taskId}/comments/read`, {
      params: { org_id: orgId },
    }),
};

export const workflowAPI = {
  list: (orgId: string, purpose?: WorkflowPurpose) =>
    request<WorkflowRun[]>("GET", "/workflows", {
      params: { org_id: orgId, purpose },
    }),
  runMeetingSummary: (orgId: string, data: { document_id: string; project_id: string }) =>
    request<WorkflowRun>("POST", "/workflows/meeting-summary", {
      params: { org_id: orgId },
      body: data,
    }),
  confirmCandidates: (orgId: string, workflowId: string, candidateIds: string[]) =>
    request<WorkflowRun>("POST", `/workflows/${workflowId}/confirm`, {
      params: { org_id: orgId },
      body: { candidate_ids: candidateIds },
    }),
  textToTasks: (orgId: string, data: WorkflowTextToTasksRequest) =>
    request<WorkflowRun>("POST", "/workflows/text-to-tasks", {
      params: { org_id: orgId },
      body: data,
    }),
};

export interface WorkflowTextToTasksRequest {
  project_id: string;
  conversation_id: string;
  message_id: string;
  purpose?: WorkflowPurpose;
}

export const searchAPI = {
  search: (orgId: string, q: string) =>
    request<SearchResult>("GET", "/search", { params: { org_id: orgId, q } }),
};

export const billingAPI = {
  plans: () => request<Plan[]>("GET", "/billing/plans"),
  subscription: (orgId: string) =>
    request<{ subscription: Subscription; plan: Plan | null }>("GET", "/billing/subscription", {
      params: { org_id: orgId },
    }),
  usage: (orgId: string) =>
    request<BillingUsage>("GET", "/billing/usage", { params: { org_id: orgId } }),
};

// Memories
export const memoryAPI = {
  pipelineStatus: (orgId: string) =>
    request<MemoryPipelineStatus>("GET", "/continuity/pipeline-status", {
      params: { org_id: orgId },
    }),
  confirmed: (orgId: string, opts?: { memory_type?: string; limit?: number; offset?: number }) =>
    request<{ items: Memory[] }>("GET", "/memories/confirmed", {
      params: { org_id: orgId, ...opts },
    }),
  candidates: (orgId: string, opts?: { memory_type?: string; limit?: number }) =>
    request<{ items: Memory[] }>("GET", "/memories/candidates", {
      params: { org_id: orgId, ...opts },
    }),
  deadlines: (orgId: string, withinDays = 7) =>
    request<{ items: Memory[] }>("GET", "/memories/deadlines", {
      params: { org_id: orgId, within_days: withinDays },
    }),
  graph: async (orgId: string, opts?: { person?: string; project?: string }) => {
    const res = await request<any>("GET", "/memories/graph", {
      params: { org_id: orgId, ...opts },
    });
    if (res && Array.isArray(res.nodes)) return res as MemoryGraph;
    return { nodes: [], edges: [] } as MemoryGraph;
  },
  stats: (orgId: string) =>
    request<MemoryStats>("GET", "/memories/stats", {
      params: { org_id: orgId },
    }),
  search: (orgId: string, keyword: string, memoryType?: string) =>
    request<{ items: Memory[] }>("GET", "/memories/search", {
      params: { org_id: orgId, keyword, memory_type: memoryType },
    }),
  timeline: (orgId: string, days = 30) =>
    request<{ items: MemoryTimelineItem[] }>("GET", "/memories/timeline", {
      params: { org_id: orgId, days },
    }),
  riskOverview: async (orgId: string) => {
    const response = await request<
      Omit<RiskOpportunityOverview, "summary"> & {
        summary: {
          active_risks: number;
          active_opportunities: number;
          pending_decisions: number;
        };
      }
    >("GET", "/memories/risk-overview", { params: { org_id: orgId } });
    return {
      ...response,
      summary: {
        total_risks: response.summary.active_risks,
        total_opportunities: response.summary.active_opportunities,
        total_pending_decisions: response.summary.pending_decisions,
      },
    } satisfies RiskOpportunityOverview;
  },
  confirm: (orgId: string, memoryId: string) =>
    request<{ status: string; memory_id: string }>("POST", "/memories/confirm", {
      params: { org_id: orgId },
      body: { memory_id: memoryId },
    }),
  confirmBatch: (orgId: string, memoryIds: string[]) =>
    request<{ confirmed: number; skipped: number; errors: string[] }>(
      "POST",
      "/memories/confirm-batch",
      {
        params: { org_id: orgId },
        body: { memory_ids: memoryIds },
      },
    ),
  reject: (orgId: string, memoryId: string, reason?: string) =>
    request<{ status: string }>("POST", "/memories/reject", {
      params: { org_id: orgId },
      body: { memory_id: memoryId, reason: reason || "用户拒绝" },
    }),
};

export interface MemoryPipelineStatus {
  source_count: number;
  parse_pending_count: number;
  index_pending_count: number;
  analysis_pending_count: number;
  candidate_count: number;
  confirmed_count: number;
  parse_failed_count: number;
  index_failed_count: number;
  analysis_failed_count: number;
  failed_count: number;
  blocking_reason: string | null;
  recovery_action: string | null;
  ai_reason: string;
  checked_at: string;
  last_activity_at: string | null;
}

// Daily Actions
export const dailyActionAPI = {
  today: (orgId: string) =>
    request<{ actions: DailyAction[]; briefing: DailyBriefing | null }>("GET", "/actions/today", {
      params: { org_id: orgId },
    }),
  generate: (orgId: string, topN = 5) =>
    request<{ actions: DailyAction[]; briefing: DailyBriefing | null }>(
      "POST",
      "/actions/generate",
      { params: { org_id: orgId, top_n: topN } },
    ),
  detail: (orgId: string, actionId: string) =>
    request<DailyAction>("GET", `/actions/${actionId}`, { params: { org_id: orgId } }),
  edit: (
    orgId: string,
    actionId: string,
    changes: { title?: string | null; description?: string | null; deadline?: string | null },
  ) =>
    request<DailyAction>("PATCH", `/actions/${actionId}`, {
      params: { org_id: orgId },
      body: changes,
    }),
  history: (orgId: string, days = 7) =>
    request<{ items: DailyAction[] }>("GET", "/actions/history", {
      params: { org_id: orgId, days },
    }),
  accept: (orgId: string, actionId: string, feedback?: string) =>
    request<{ status: string; action: DailyAction }>("POST", `/actions/${actionId}/accept`, {
      params: { org_id: orgId },
      body: { feedback },
    }),
  postpone: (orgId: string, actionId: string, until: string, feedback?: string) =>
    request<{ status: string; action: DailyAction }>("POST", `/actions/${actionId}/postpone`, {
      params: { org_id: orgId },
      body: { until, feedback },
    }),
  dismiss: (orgId: string, actionId: string, category: DismissalCategory, feedback?: string) =>
    request<{ status: string; action: DailyAction }>("POST", `/actions/${actionId}/dismiss`, {
      params: { org_id: orgId },
      body: { category, feedback },
    }),
  complete: (orgId: string, actionId: string, result?: string) =>
    request<{ status: string; action: DailyAction }>("POST", `/actions/${actionId}/complete`, {
      params: { org_id: orgId },
      body: { result },
    }),
  refresh: (orgId: string) =>
    request<{ actions: DailyAction[]; briefing: DailyBriefing | null }>(
      "POST",
      "/actions/refresh",
      {
        params: { org_id: orgId },
      },
    ),
  stats: (orgId: string, days = 30) =>
    request<ActionStats>("GET", "/actions/stats", {
      params: { org_id: orgId, days },
    }),
  todayBriefing: (orgId: string) =>
    request<{ briefing: DailyBriefing | null }>("GET", "/briefings/today", {
      params: { org_id: orgId },
    }),
  weeklyBriefings: (orgId: string, week?: string) =>
    request<{ briefings: DailyBriefing[]; summary: any }>("GET", "/briefings/weekly", {
      params: { org_id: orgId, week },
    }),
};

export const workSecretaryAPI = {
  overview: (orgId: string) =>
    request<SecretaryOverview>("GET", "/work-secretary/overview", {
      params: { org_id: orgId, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone },
    }),
  prepare: (orgId: string) =>
    request<WorkSecretaryPreparation>("POST", "/work-secretary/prepare", {
      params: { org_id: orgId },
    }),
  preparationStatus: (orgId: string, preparationId: string) =>
    request<WorkSecretaryPreparation>(
      "GET",
      `/work-secretary/preparation/${encodeURIComponent(preparationId)}`,
      { params: { org_id: orgId } },
    ),
  dashboard: (orgId: string, date?: string) =>
    request<WorkSecretaryDashboard>("GET", "/work-secretary/dashboard", {
      params: { org_id: orgId, date },
    }),
  generate: (orgId: string, date?: string) =>
    request<WorkSecretaryGeneration>("POST", "/work-secretary/generate", {
      params: { org_id: orgId, date },
    }),
  createTaskDraft: (orgId: string, actionId: string, data: TaskDraftInput) =>
    request<TaskDraftResult>("POST", `/work-secretary/actions/${actionId}/task-draft`, {
      params: { org_id: orgId },
      body: data,
    }),
};

export const dashboardAPI = {
  stats: (orgId: string) =>
    request<DashboardStats>("GET", "/dashboard/stats", {
      params: { org_id: orgId },
    }),
};

// Decisions
export const decisionAPI = {
  list: (
    orgId: string,
    opts?: {
      status?: string;
      project_id?: string;
      needs_reassessment?: boolean;
      limit?: number;
      offset?: number;
    },
  ) =>
    request<{ items: Decision[] }>("GET", "/decisions", {
      params: { org_id: orgId, ...opts },
    }),
  create: (
    orgId: string,
    data: {
      title: string;
      question: string;
      context?: string;
      project_id?: string;
      related_persons?: string[];
      related_goals?: string[];
      deadline?: string;
      visibility?: "private" | "organization";
      allowed_user_ids?: string[];
    },
  ) =>
    request<{ decision: Decision }>("POST", "/decisions", {
      params: { org_id: orgId },
      body: data,
    }),
  get: (orgId: string, decisionId: string) =>
    request<DecisionDetail>("GET", `/decisions/${decisionId}`, { params: { org_id: orgId } }),
  update: (
    orgId: string,
    decisionId: string,
    data: {
      expected_version: number;
      title?: string;
      question?: string;
      context?: string | null;
      deadline?: string | null;
      visibility?: "private" | "organization";
      allowed_user_ids?: string[];
    },
  ) =>
    request<{ decision: Decision }>("PUT", `/decisions/${decisionId}`, {
      params: { org_id: orgId },
      body: data,
    }),
  addEvidence: (
    orgId: string,
    decisionId: string,
    data: {
      memory_id: string;
      memory_evidence_id: string;
      stance: EvidenceType;
      note?: string | null;
      expected_version: number;
    },
  ) =>
    request<{ evidence_id: string; version: number }>("POST", `/decisions/${decisionId}/evidence`, {
      params: { org_id: orgId },
      body: data,
    }),
  detachEvidence: (orgId: string, decisionId: string, evidenceId: string, version: number) =>
    request<void>("DELETE", `/decisions/${decisionId}/evidence/${evidenceId}`, {
      params: { org_id: orgId, expected_version: version },
    }),
  addAssumption: (
    orgId: string,
    decisionId: string,
    data: {
      kind: "assumption" | "unknown";
      content: string;
      review_due_at?: string | null;
      expected_version: number;
    },
  ) =>
    request<{ assumption: DecisionAssumption; version: number }>(
      "POST",
      `/decisions/${decisionId}/assumptions`,
      { params: { org_id: orgId }, body: data },
    ),
  resolveAssumption: (
    orgId: string,
    decisionId: string,
    assumptionId: string,
    data: {
      status: "confirmed" | "refuted" | "retired";
      resolution_evidence_id?: string | null;
      expected_version: number;
    },
  ) =>
    request<{ assumption: DecisionAssumption; version: number }>(
      "PUT",
      `/decisions/${decisionId}/assumptions/${assumptionId}`,
      { params: { org_id: orgId }, body: data },
    ),
  addOption: (
    orgId: string,
    decisionId: string,
    data: {
      title: string;
      description?: string;
      pros?: string[];
      cons?: string[];
      cost_estimate?: string;
      risk_level?: "low" | "medium" | "high";
      reversibility?: "reversible" | "irreversible";
      expected_outcome?: string;
      tradeoffs?: string[];
      expected_version: number;
    },
  ) =>
    request<{ option: DecisionOption; version: number }>(
      "POST",
      `/decisions/${decisionId}/options`,
      {
        params: { org_id: orgId },
        body: data,
      },
    ),
  updateOption: (orgId: string, decisionId: string, optionId: string, data: DecisionOptionInput) =>
    request<{ option: DecisionOption; version: number }>(
      "PUT",
      `/decisions/${decisionId}/options/${optionId}`,
      { params: { org_id: orgId }, body: data },
    ),
  analyze: (orgId: string, decisionId: string, expectedVersion: number) =>
    request<DecisionAnalysis>("POST", `/decisions/${decisionId}/analysis`, {
      params: { org_id: orgId },
      body: { expected_version: expectedVersion },
    }),
  decide: (
    orgId: string,
    decisionId: string,
    data: {
      expected_version: number;
      option_id: string;
      decision: string;
      rationale: string;
      expected_outcome: string;
      next_review_at: string;
      acknowledge_no_opposition: boolean;
      follow_ups: { title: string; owner_id: string; due_at?: string | null }[];
      no_action_reason?: string | null;
    },
  ) =>
    request<{ decision: Decision }>("POST", `/decisions/${decisionId}/decide`, {
      params: { org_id: orgId },
      body: data,
    }),
  completeFollowUp: (
    orgId: string,
    decisionId: string,
    followUpId: string,
    expectedVersion: number,
  ) =>
    request<{ follow_up: DecisionFollowUp }>(
      "POST",
      `/decisions/${decisionId}/follow-ups/${followUpId}/complete`,
      { params: { org_id: orgId }, body: { expected_version: expectedVersion } },
    ),
  retrospect: (
    orgId: string,
    decisionId: string,
    data: {
      expected_version: number;
      actual_outcome: string;
      result: "better" | "as_expected" | "worse" | "inconclusive";
      assumptions_confirmed?: string[];
      assumptions_refuted?: string[];
      what_worked?: string | null;
      what_failed?: string | null;
      lessons_learned: string;
      applicable_situation?: string | null;
      anti_pattern?: string | null;
      next_review_at?: string | null;
    },
  ) =>
    request<{ retrospective: DecisionRetrospective }>(
      "POST",
      `/decisions/${decisionId}/retrospectives`,
      {
        params: { org_id: orgId },
        body: data,
      },
    ),
  archive: (orgId: string, decisionId: string, expectedVersion: number) =>
    request<{ decision: Decision }>("POST", `/decisions/${decisionId}/archive`, {
      params: { org_id: orgId },
      body: { expected_version: expectedVersion },
    }),
  stats: (orgId: string, days = 30) =>
    request<DecisionStats>("GET", "/decisions/stats", {
      params: { org_id: orgId, days },
    }),
};

// ── Continuity inputs (Stage E, provider read-only) ───────────────

export type MicrosoftContinuityChannel = "email" | "calendar";
export type LocalContinuityChannel = MicrosoftContinuityChannel | "reminder";
export type ContinuityChannel = MicrosoftContinuityChannel;
export type EvidenceStatus = "available" | "evidence_unavailable";
export type AwaitingParty = "self" | "other" | "none" | "uncertain";

export interface ContinuityProvider {
  provider: "microsoft_graph" | string;
  channels: ContinuityChannel[];
  authorization_code_pkce?: boolean;
  /** Fail closed when an older backend omits the truthful runtime status. */
  availability?: "available" | "unavailable" | "needs_configuration";
  configured?: boolean;
}

export interface ContinuityAccount {
  id: string;
  provider: string;
  primary_email: string | null;
  display_name: string | null;
  channels: LocalContinuityChannel[];
  status: string;
  connected_at: string | null;
  disconnect_policy?: "keep_imported" | "delete_imported" | null;
  disconnect_cleanup_status?: "pending" | "running" | "completed" | "failed" | null;
  disconnect_cleanup_started_at?: string | null;
  disconnect_cleanup_completed_at?: string | null;
  disconnect_cleanup_error_code?: string | null;
  disconnect_cleanup_retryable?: boolean;
  provider_revoke_status?:
    "pending" | "completed" | "unsupported" | "failed" | "needs_user_action" | null;
  provider_revoke_attempted_at?: string | null;
  provider_revoke_completed_at?: string | null;
  provider_revoke_error_code?: string | null;
  provider_authorization_management_url?: string | null;
}

export interface ContinuityCollection {
  account_id: string;
  id: string;
  name: string;
  channel: LocalContinuityChannel;
  web_url: string | null;
  local_source_id: string | null;
}

export type ContinuityLinkCandidateKind = "document" | "email" | "calendar" | "reminder";

export interface ContinuityLinkCandidate {
  source_kind: ContinuityLinkCandidateKind;
  source_record_id: string;
  document_id: string;
  label: string;
  occurred_at: string | null;
  current_status: "available";
}

export interface ContinuityLinkCandidatePage {
  items: ContinuityLinkCandidate[];
  next_cursor: string | null;
}

export interface ContinuityScopeUpdate {
  expected_scope_version: string;
  email_collection_ids: string[];
  calendar_collection_ids: string[];
  reminder_collection_ids?: string[];
  initial_sync_since: string;
  sync_until?: string | null;
  include_contacts?: string[];
  exclude_contacts?: string[];
  include_domains?: string[];
  exclude_domains?: string[];
  analysis_enabled: boolean;
  auto_sync: boolean;
  sync_interval_minutes: number;
  confirm_rebuild?: boolean;
}

export interface ContinuityScopeSnapshot {
  email_collection_ids: string[];
  calendar_collection_ids: string[];
  reminder_collection_ids: string[];
  initial_sync_since: string | null;
  sync_until: string | null;
  include_contacts: string[];
  exclude_contacts: string[];
  include_domains: string[];
  exclude_domains: string[];
  analysis_enabled: boolean;
  auto_sync: boolean;
  sync_interval_minutes: number;
  scope_version: string;
}

export interface ContinuityScopeResult {
  reauthorization_required: boolean;
  requested_channels: LocalContinuityChannel[];
  checkpoint_reset_required: boolean;
  affected_checkpoint_ids: string[];
  remote_grant_unchanged: boolean;
  scope_version: string;
}

export interface ContinuitySyncStart {
  job_id: string;
  job_ids: string[];
}

export interface ContinuitySyncJob {
  id: string;
  status: "queued" | "running" | "succeeded" | "partial" | "failed" | "cancelled";
  source_kind?: LocalContinuityChannel;
  discovered_count?: number;
  created_count?: number;
  updated_count?: number;
  deleted_count?: number;
  skipped_count?: number;
  failed_count?: number;
  retry_count?: number;
  error_code?: string | null;
  started_at?: string | null;
  completed_at?: string | null;
}

export interface ContinuityDisconnectPreview {
  source_documents: number;
  candidate_memories: number;
  confirmed_memories: number;
  actions: number;
  decisions: number;
  continuity_items: number;
  active_jobs: number;
  retention_policies?: ("keep_imported" | "delete_imported")[];
}

export interface ContinuityDisconnectResult {
  status: "disconnected";
  policy: "keep_imported" | "delete_imported";
  cleanup_status: "pending" | "running" | "completed" | "failed";
  cleanup_error_code: string | null;
  provider_revoke_status: "pending" | "completed" | "unsupported" | "failed" | "needs_user_action";
  provider_revoke_error_code: string | null;
  provider_authorization_management_url?: string | null;
}

export interface ContinuityThreadSummary {
  id: string;
  title: string;
  project_id: string | null;
  status: "candidate" | "confirmed" | "archived" | string;
  visibility: "private" | "organization" | string;
  created_by: string | null;
  confirmed_at: string | null;
  updated_at: string | null;
}

export interface ContinuityThreadPage {
  items: ContinuityThreadSummary[];
  next_cursor: string | null;
  page_size: number;
}

export interface ContinuityTimelineItem {
  id: string;
  source_kind:
    "document" | "email" | "calendar" | "reminder" | "memory" | "action" | "decision" | string;
  occurred_at: string | null;
  evidence_status: EvidenceStatus;
  source_record_id: string | null;
  document_id: string | null;
  document_title: string | null;
  open_target: string | null;
}

export interface ContinuityThreadDetail extends ContinuityThreadSummary {
  allowed_user_ids: string[];
  confirmed_by: string | null;
  archived_at: string | null;
  created_at: string | null;
  items: ContinuityTimelineItem[];
  next_cursor: string | null;
  page_size: number;
}

export interface ContinuityThreadItemInput {
  source_kind: "document" | "email" | "calendar" | "reminder" | "memory" | "action" | "decision";
  source_record_id: string;
  document_id: string;
  occurred_at?: string | null;
}

export const continuityAPI = {
  listProviders: (orgId: string) =>
    request<ContinuityProvider[]>("GET", "/continuity/providers", {
      params: { org_id: orgId },
    }),
  authorizeMicrosoft: (orgId: string, channels: MicrosoftContinuityChannel[]) =>
    request<{ authorization_url: string; expires_in: number; state_id: string }>(
      "POST",
      "/continuity/oauth/microsoft/authorize",
      { params: { org_id: orgId }, body: { channels } },
    ),
  listAccounts: (orgId: string) =>
    request<ContinuityAccount[]>("GET", "/continuity/accounts", { params: { org_id: orgId } }),
  getAccount: (orgId: string, accountId: string) =>
    request<ContinuityAccount>("GET", `/continuity/accounts/${accountId}`, {
      params: { org_id: orgId },
    }),
  listCollections: (orgId: string, accountId: string) =>
    request<ContinuityCollection[]>("GET", `/continuity/accounts/${accountId}/collections`, {
      params: { org_id: orgId },
    }),
  getScope: (orgId: string, accountId: string) =>
    request<ContinuityScopeSnapshot>("GET", `/continuity/accounts/${accountId}/scope`, {
      params: { org_id: orgId },
    }),
  updateScope: (orgId: string, accountId: string, scope: ContinuityScopeUpdate) =>
    request<ContinuityScopeResult>("PUT", `/continuity/accounts/${accountId}/scope`, {
      params: { org_id: orgId },
      body: scope,
    }),
  syncAccount: (orgId: string, accountId: string) =>
    request<ContinuitySyncStart>("POST", `/continuity/accounts/${accountId}/sync`, {
      params: { org_id: orgId },
    }),
  // Task 12 supplies these backend routes. Keeping typed handling here avoids fake local states.
  getSyncJob: (orgId: string, jobId: string) =>
    request<ContinuitySyncJob>("GET", `/continuity/sync-jobs/${jobId}`, {
      params: { org_id: orgId },
    }),
  disconnectPreview: (orgId: string, accountId: string) =>
    request<ContinuityDisconnectPreview>(
      "GET",
      `/continuity/accounts/${accountId}/disconnect-preview`,
      { params: { org_id: orgId } },
    ),
  disconnect: (orgId: string, accountId: string, policy: "keep_imported" | "delete_imported") =>
    request<ContinuityDisconnectResult>("POST", `/continuity/accounts/${accountId}/disconnect`, {
      params: { org_id: orgId },
      body: { policy },
    }),
  listThreads: (
    orgId: string,
    status?: "candidate" | "confirmed" | "archived",
    filters: { search?: string; cursor?: string; page_size?: number } = {},
  ) =>
    request<ContinuityThreadPage>("GET", "/continuity/threads", {
      params: { org_id: orgId, status, ...filters },
    }),
  listLinkCandidates: (
    orgId: string,
    filters: {
      source_kind?: ContinuityLinkCandidateKind;
      search?: string;
      cursor?: string;
      page_size?: number;
    } = {},
  ) =>
    request<ContinuityLinkCandidatePage>("GET", "/continuity/link-candidates", {
      params: { org_id: orgId, ...filters },
    }),
  getThread: (
    orgId: string,
    threadId: string,
    filters: { cursor?: string; page_size?: number } = {},
  ) =>
    request<ContinuityThreadDetail>("GET", `/continuity/threads/${threadId}`, {
      params: { org_id: orgId, ...filters },
    }),
  confirmThread: (orgId: string, threadId: string) =>
    request<ContinuityThreadSummary>("POST", `/continuity/threads/${threadId}/confirm`, {
      params: { org_id: orgId },
    }),
  rejectThread: (orgId: string, threadId: string) =>
    request<ContinuityThreadSummary>("POST", `/continuity/threads/${threadId}/reject`, {
      params: { org_id: orgId },
    }),
  addThreadItem: (orgId: string, threadId: string, item: ContinuityThreadItemInput) =>
    request<ContinuityTimelineItem>("POST", `/continuity/threads/${threadId}/items`, {
      params: { org_id: orgId },
      body: item,
    }),
  removeThreadItem: (orgId: string, threadId: string, itemId: string) =>
    request<void>("DELETE", `/continuity/threads/${threadId}/items/${itemId}`, {
      params: { org_id: orgId },
    }),
};

export type LocalSourceKind = "apple_mail" | "macos_calendar" | "macos_reminder";
export type LocalPermissionState = "not_determined" | "denied" | "authorized";

export interface LocalPermissionStatus {
  source_kind: LocalSourceKind;
  channel: LocalContinuityChannel;
  permission: LocalPermissionState;
  available: boolean;
}

export interface LocalContinuityStatus {
  bridge_available: boolean;
  sources: LocalPermissionStatus[];
  error_code: "bridge_unavailable" | null;
}

export interface LocalContinuityAccount {
  id: string;
  provider: "macos_local";
  device_id: string;
  display_name: string | null;
  channels: LocalContinuityChannel[];
  status: string;
  connected_at: string | null;
}

export interface LocalCollectionPreview {
  id: string;
  name: string;
  channel: LocalContinuityChannel;
  estimated_count: number | null;
}

export interface LocalContinuityPreview {
  account_id: string;
  initial_sync_since: string;
  collections: LocalCollectionPreview[];
}

export interface LocalPermissionRequestResult {
  source_kind: LocalSourceKind;
  channel: LocalContinuityChannel;
  request_supported: boolean;
  prompt_attempted: boolean;
  permission: LocalPermissionState | null;
  available: boolean;
  action_required: "open_mail_and_retry" | null;
  error_code: "bridge_unavailable" | null;
}

export interface LocalChannelJobStatus {
  id: string;
  status: ContinuitySyncJob["status"];
  failed_count: number;
  created_at: string | null;
  started_at: string | null;
  completed_at: string | null;
}

export interface LocalChannelStatus {
  source_kind: LocalSourceKind;
  channel: LocalContinuityChannel;
  source_ids: string[];
  sync_enabled: boolean | null;
  last_sync_at: string | null;
  record_count: number | null;
  latest_job: LocalChannelJobStatus | null;
}

export interface LocalChannelAccountStatus {
  account_id: string;
  provider: "macos_local";
  status: string;
  cleanup_status: "pending" | "running" | "completed" | "failed" | null;
  cleanup_error_code: string | null;
  cleanup_retryable: boolean;
  channels: LocalChannelStatus[];
}

export interface LocalChannelRescanResult extends LocalChannelStatus {
  job_ids: string[];
}

export const localContinuityAPI = {
  status: (orgId: string) =>
    request<LocalContinuityStatus>("GET", "/continuity/local-macos/status", {
      params: { org_id: orgId },
    }),
  connect: (orgId: string) =>
    request<LocalContinuityAccount>("POST", "/continuity/local-macos/connect", {
      params: { org_id: orgId },
      body: {},
    }),
  preview: (orgId: string, accountId: string, initialSyncSince: string) =>
    request<LocalContinuityPreview>("POST", "/continuity/local-macos/preview", {
      params: { org_id: orgId },
      body: { account_id: accountId, initial_sync_since: initialSyncSince },
    }),
  requestPermission: (orgId: string, sourceKind: LocalSourceKind) =>
    request<LocalPermissionRequestResult>(
      "POST",
      `/continuity/local-macos/permissions/${sourceKind}/request`,
      { params: { org_id: orgId } },
    ),
  channels: (orgId: string, accountId: string) =>
    request<LocalChannelAccountStatus>(
      "GET",
      `/continuity/local-macos/accounts/${accountId}/channels`,
      { params: { org_id: orgId } },
    ),
  setChannelEnabled: (
    orgId: string,
    accountId: string,
    sourceKind: LocalSourceKind,
    syncEnabled: boolean,
  ) =>
    request<LocalChannelStatus>(
      "PUT",
      `/continuity/local-macos/accounts/${accountId}/channels/${sourceKind}`,
      { params: { org_id: orgId }, body: { sync_enabled: syncEnabled } },
    ),
  rescanChannel: (orgId: string, accountId: string, sourceKind: LocalSourceKind) =>
    request<LocalChannelRescanResult>(
      "POST",
      `/continuity/local-macos/accounts/${accountId}/channels/${sourceKind}/rescan`,
      { params: { org_id: orgId } },
    ),
};

export interface EmailMessageSummary {
  id: string;
  email_source_id: string;
  account_id: string;
  provider_message_id: string;
  conversation_id: string | null;
  subject?: string | null;
  from_address?: string | null;
  sent_at?: string | null;
  received_at?: string | null;
  direction: "inbound" | "outbound" | "self" | null;
  folder: string | null;
  category: string | null;
  awaiting_party: AwaitingParty | null;
  evidence_status: EvidenceStatus;
  web_url: string | null;
  document_id: string;
}

export interface EmailAttachment {
  id: string;
  provider_attachment_id: string | null;
  name: string | null;
  mime_type: string | null;
  size_bytes: number | null;
  is_inline: boolean | null;
  status: string;
  document_id: string | null;
  evidence_status: EvidenceStatus;
}

export interface EmailMessageDetail extends EmailMessageSummary {
  internet_message_id: string | null;
  to_addresses: string[];
  cc_addresses: string[];
  markdown: string;
  content_hash: string;
  attachments: EmailAttachment[];
}

export interface EmailMessagePage {
  items: EmailMessageSummary[];
  next_cursor: string | null;
  page_size: number;
}

export interface EmailThreadDetail {
  email_source_id: string;
  conversation_id: string;
  awaiting_party: AwaitingParty;
  latest_message_id: string | null;
  messages: Array<{
    id: string;
    provider_message_id: string;
    subject: string | null;
    from_address: string | null;
    sent_at: string | null;
    direction: "inbound" | "outbound" | "self" | null;
    evidence_status: EvidenceStatus;
    markdown: string | null;
    document_id: string | null;
  }>;
}

export interface ContinuityAnalysisResult {
  status: string;
  memory_ids: string[];
  continuity_thread_id: string | null;
  error_code: string | null;
}

export const emailAPI = {
  listMessages: (
    orgId: string,
    opts: {
      search?: string;
      account_id?: string;
      folder?: string;
      category?: string;
      date_from?: string;
      date_to?: string;
      awaiting?: AwaitingParty;
      cursor?: string;
      page_size?: number;
    } = {},
  ) =>
    request<EmailMessagePage>("GET", "/email/messages", {
      params: { org_id: orgId, ...opts },
    }),
  getMessage: (orgId: string, messageId: string) =>
    request<EmailMessageDetail>("GET", `/email/messages/${messageId}`, {
      params: { org_id: orgId },
    }),
  getThread: (orgId: string, sourceId: string, conversationId: string) =>
    request<EmailThreadDetail>("GET", `/email/threads/${encodeURIComponent(conversationId)}`, {
      params: { org_id: orgId, source_id: sourceId },
    }),
  analyzeMessage: (orgId: string, messageId: string) =>
    request<ContinuityAnalysisResult>("POST", `/email/messages/${messageId}/analyze`, {
      params: { org_id: orgId },
    }),
};

export interface CalendarEventSummary {
  id: string;
  calendar_source_id: string | null;
  account_id: string | null;
  external_id: string | null;
  title: string | null;
  start_time: string | null;
  end_time: string | null;
  start_time_zone: string | null;
  end_time_zone: string | null;
  all_day: boolean | null;
  location: string | null;
  status: string | null;
  cancellation_state: "scheduled" | "cancelled" | "deleted";
  related_project: string | null;
  evidence_status: EvidenceStatus;
  web_url: string | null;
  document_id: string | null;
}

export interface CalendarEventDetail extends CalendarEventSummary {
  description: string | null;
  organizer: { email: string | null; name: string | null; response_status: string | null } | null;
  attendees: Array<{ email: string | null; name: string | null; response_status: string | null }>;
  recurrence: {
    master_external_id: string | null;
    original_start_time: string | null;
    original_start_time_zone: string | null;
    is_instance: boolean;
  } | null;
  source: {
    account_id: string;
    calendar_id: string;
    calendar_name: string;
    provider: string;
    provider_collection_id: string | null;
    provider_external_id: string;
    provider_etag: string | null;
    provider_updated_at: string | null;
    web_url: string | null;
  } | null;
  content_hash: string | null;
  document_version: number | null;
  index_generation: string | null;
  related_memories: Array<{ id: string; title: string; memory_type: string; status: string }>;
  continuity_items: Array<{
    id: string;
    thread_id: string;
    thread_title: string;
    thread_status: string;
  }>;
  pre_meeting_candidates: Array<{
    document_id: string;
    title: string | null;
    evidence_status: EvidenceStatus;
  }>;
}

export interface CalendarEventPage {
  items: CalendarEventSummary[];
  next_cursor: string | null;
  page_size: number;
}

export const calendarAPI = {
  listEvents: (
    orgId: string,
    opts: {
      account_id?: string;
      calendar_id?: string;
      from_time?: string;
      to_time?: string;
      project?: string;
      status?: string;
      cursor?: string;
      page_size?: number;
    } = {},
  ) =>
    request<CalendarEventPage>("GET", "/calendar/events", {
      params: { org_id: orgId, ...opts },
    }),
  getEvent: (orgId: string, eventId: string) =>
    request<CalendarEventDetail>("GET", `/calendar/events/${eventId}`, {
      params: { org_id: orgId },
    }),
  analyzeEvent: (orgId: string, eventId: string) =>
    request<ContinuityAnalysisResult>("POST", `/calendar/events/${eventId}/analyze`, {
      params: { org_id: orgId },
    }),
};

// ── Meetings (Stage F) ──────────────────────────────────────────

export interface MeetingNote {
  id: string;
  title: string;
  meeting_date?: string | null;
  duration_minutes?: number | null;
  attendees?: { name?: string; email?: string; role?: string }[];
  agenda?: string[];
  ai_summary?: string | null;
  ai_action_items?: { title: string; assignee?: string; deadline?: string }[];
  ai_decisions?: { title: string; rationale?: string }[];
  ai_promises?: { title: string; promisor?: string; deadline?: string }[];
  status?: string;
  created_at?: string | null;
}

export const meetingAPI = {
  listNotes: (orgId: string) =>
    request<{ items: MeetingNote[] }>("GET", "/meeting-notes", {
      params: { org_id: orgId },
    }),
  createNote: (orgId: string, data: any) =>
    request<{ note: MeetingNote }>("POST", "/meeting-notes", {
      params: { org_id: orgId },
      body: data,
    }),
  getNote: (noteId: string, orgId: string) =>
    request<{ note: MeetingNote; related_memories: any[] }>("GET", `/meeting-notes/${noteId}`, {
      params: { org_id: orgId },
    }),
  finalizeNote: (noteId: string) =>
    request<{ note: { id: string; status: string } }>("POST", `/meeting-notes/${noteId}/finalize`),
};

// ── Executions (Stage G) ─────────────────────────────────────────

export interface ExecutionTask {
  id: string;
  title: string;
  description?: string | null;
  priority?: string;
  due_date?: string | null;
  draft_type?: string | null;
  draft_content?: Record<string, any> | null;
  draft_status?: string | null;
  status?: string;
  approved_at?: string | null;
  sent_at?: string | null;
  external_id?: string | null;
  created_at?: string | null;
}

export interface AuditLog {
  id: string;
  execution_task_id?: string | null;
  action: string;
  detail?: string | null;
  created_at?: string | null;
}

export const executionAPI = {
  listTasks: (orgId: string, opts?: { status?: string }) =>
    request<{ items: ExecutionTask[] }>("GET", "/executions", {
      params: { org_id: orgId, ...opts } as any,
    }),
  createTask: (orgId: string, data: any) =>
    request<{ task: ExecutionTask }>("POST", "/executions", {
      params: { org_id: orgId },
      body: data,
    }),
  getTask: (taskId: string, orgId: string) =>
    request<{ task: ExecutionTask; audit_logs: AuditLog[] }>("GET", `/executions/${taskId}`, {
      params: { org_id: orgId },
    }),
  approveTask: (taskId: string) =>
    request<{ task: ExecutionTask }>("POST", `/executions/${taskId}/approve`),
  sendTask: (taskId: string) =>
    request<{ task: ExecutionTask }>("POST", `/executions/${taskId}/send`),
  completeTask: (taskId: string, data?: { result?: string }) =>
    request<{ task: ExecutionTask }>("POST", `/executions/${taskId}/complete`, {
      body: data || {},
    }),
};

// ── Growth (Stage H) ─────────────────────────────────────────────

export interface GrowthDashboard {
  stats: { total_reflections: number; total_experiences: number; active_patterns: number };
  recent_reflections: { id: string; title: string; type: string; created_at?: string }[];
  top_experiences: {
    id: string;
    title: string;
    type: string;
    confidence: number;
    times_applied: number;
  }[];
  patterns: {
    id: string;
    name: string;
    bias_type: string;
    frequency: number;
    impact_level: string;
    mitigation: string;
  }[];
}

export interface Reflection {
  id: string;
  title: string;
  type: string;
  content?: string;
  ai_insights?: string | null;
  ai_patterns?: any[];
  ai_suggestions?: any[];
  created_at?: string | null;
}

export interface Experience {
  id: string;
  title: string;
  type: string;
  content: string;
  confidence?: number;
  times_applied?: number;
  success_rate?: number | null;
  status?: string;
  created_at?: string | null;
}

export interface JudgmentPattern {
  id: string;
  name: string;
  bias_type?: string;
  frequency?: number;
  impact?: string;
  mitigation?: string;
}

export const growthAPI = {
  getDashboard: (orgId: string) =>
    request<GrowthDashboard>("GET", "/growth/dashboard", {
      params: { org_id: orgId },
    }),
  createReflection: (orgId: string, data: any) =>
    request<{ reflection: Reflection }>("POST", "/reflections", {
      params: { org_id: orgId },
      body: data,
    }),
  listReflections: (orgId: string) =>
    request<{ items: Reflection[] }>("GET", "/reflections", {
      params: { org_id: orgId },
    }),
  listExperiences: (orgId: string) =>
    request<{ items: Experience[] }>("GET", "/experiences", {
      params: { org_id: orgId },
    }),
  listPatterns: (orgId: string) =>
    request<{ items: JudgmentPattern[] }>("GET", "/judgment-patterns", {
      params: { org_id: orgId },
    }),
};

// ── Executive (Stage I) ──────────────────────────────────────────

export interface ExecutiveDashboard {
  goals: { total: number; avg_progress: number; completed: number };
  dependencies: { total: number; blocked: number; pending: number };
  insights: { total: number; critical: number; high: number };
  team_health: { total_departments: number; total_members: number };
}

export interface TeamGoal {
  id: string;
  title: string;
  goal_type?: string;
  period?: string;
  target_value?: number;
  current_value?: number;
  unit?: string;
  status?: string;
  progress?: number;
  created_at?: string | null;
}

export interface Dependency {
  id: string;
  title: string;
  requesting_dept_id?: string;
  providing_dept_id?: string;
  status?: string;
  due_date?: string | null;
  created_at?: string | null;
}

export interface ExecutiveInsight {
  id: string;
  type?: string;
  title: string;
  content?: string;
  severity?: string;
  evidence_count?: number;
  source_projects?: any;
  source_departments?: any;
  created_at?: string | null;
}

export const executiveAPI = {
  getDashboard: (orgId: string) =>
    request<ExecutiveDashboard>("GET", "/executive/dashboard", {
      params: { org_id: orgId },
    }),
  listInsights: (orgId: string) =>
    request<{ items: ExecutiveInsight[] }>("GET", "/executive/insights", {
      params: { org_id: orgId },
    }),
  listGoals: (orgId: string) =>
    request<{ items: TeamGoal[] }>("GET", "/team-goals", {
      params: { org_id: orgId },
    }),
  listDependencies: (orgId: string) =>
    request<{ items: Dependency[] }>("GET", "/dependencies", {
      params: { org_id: orgId },
    }),
};

export const analyticsAPI = {
  overview: (orgId: string) =>
    request<AnalyticsOverview>("GET", "/analytics/overview", { params: { org_id: orgId } }),
  insights: (orgId: string) =>
    request<{ insights: AnalyticsInsight[] }>("GET", "/analytics/insights", {
      params: { org_id: orgId },
    }),
  llmInsight: (orgId: string) =>
    request<{ content: string }>("POST", "/analytics/llm-insight", {
      params: { org_id: orgId },
    }),
  businessMetrics: (orgId: string) =>
    request<{ items: BusinessMetric[] }>("GET", "/analytics/business-metrics", {
      params: { org_id: orgId },
    }),
  createBusinessMetric: (orgId: string, data: Omit<BusinessMetric, "id" | "created_at">) =>
    request<BusinessMetric>("POST", "/analytics/business-metrics", {
      params: { org_id: orgId },
      body: data,
    }),
};

export const notificationAPI = {
  list: (orgId: string, offset = 0, limit = 30, unreadOnly = false) =>
    request<NotificationList>("GET", "/notifications", {
      params: { org_id: orgId, offset, limit, unread_only: unreadOnly },
    }),
  markRead: (orgId: string, notificationId: string) =>
    request<{ ok: boolean }>("POST", `/notifications/${notificationId}/read`, {
      params: { org_id: orgId },
    }),
  markAllRead: (orgId: string) =>
    request<{ ok: boolean }>("POST", "/notifications/read-all", { params: { org_id: orgId } }),
  delete: (orgId: string, notificationId: string) =>
    request<{ ok: boolean }>("DELETE", `/notifications/${notificationId}`, {
      params: { org_id: orgId },
    }),
  deleteAll: (orgId: string) =>
    request<{ ok: boolean }>("DELETE", "/notifications", { params: { org_id: orgId } }),
  preferences: () => request<NotificationPreferences>("GET", "/notifications/preferences"),
  updatePreferences: (data: Partial<NotificationPreferences>) =>
    request<NotificationPreferences>("PUT", "/notifications/preferences", { body: data }),
  streamTicket: (orgId: string) =>
    request<{ ticket: string }>("POST", "/notifications/stream-ticket", {
      params: { org_id: orgId },
    }),
};

// Types
export interface User {
  id: string;
  email: string;
  full_name: string;
  position?: string;
  phone?: string;
  avatar_url?: string;
  is_active: boolean;
  created_at?: string;
}

export interface Organization {
  id: string;
  name: string;
  slug: string;
  description?: string;
  logo_url?: string;
  plan: string;
  max_users: number;
  max_storage_mb: number;
  ai_credits_monthly: number;
  created_at?: string;
}

export interface Member {
  id: string;
  user_id: string;
  full_name?: string;
  email?: string;
  role: string;
  department?: string;
  joined_at: string;
}

export interface MemberInviteResult {
  id: string;
  user_id?: string | null;
  full_name?: string | null;
  email?: string | null;
  role: string;
  department?: string | null;
  joined_at?: string | null;
  message: string;
  invitation_token?: string | null;
  expires_at?: string | null;
}

export interface MemberMeResponse {
  organization_id: string;
  user_id: string;
  role: string;
  department?: string;
  permissions: {
    can_write: boolean;
    can_manage: boolean;
    can_manage_members: boolean;
    is_owner: boolean;
  };
}

export interface Folder {
  id: string;
  name: string;
  parent_id: string | null;
  icon: string | null;
  sort_order: number;
  ai_content_policy: AIContentPolicy;
  created_at: string;
}

export interface Document {
  id: string;
  organization_id: string;
  folder_id: string | null;
  uploaded_by: string;
  visibility: DocumentVisibility;
  allowed_user_ids: string[];
  project_id: string | null;
  department: string | null;
  ai_content_policy: AIContentPolicy;
  effective_ai_content_policy: AIContentPolicy;
  title: string;
  file_type: string;
  file_size: number;
  content: string | null;
  summary: string | null;
  tags: Record<string, any> | null;
  chunk_count: number;
  is_processed: boolean;
  version: number;
  deleted_at: string | null;
  deletion_reason: string | null;
  merged_into_id: string | null;
  processing?: DocumentProcessingState | null;
  created_at: string;
  updated_at: string;
}

export type DocumentProcessingStatus =
  "ready" | "processing" | "index_pending" | "parse_failed" | "index_failed";

export interface DocumentProcessingState {
  status: DocumentProcessingStatus;
  job_id: string | null;
  error_code: string | null;
  retryable: boolean;
}

export type DocumentAnalysisStatus =
  | "waiting_for_index"
  | "not_scheduled"
  | "processing"
  | "review_required"
  | "ready"
  | "stale"
  | "failed";

export interface DocumentAnalysisState {
  status: DocumentAnalysisStatus;
  job_id: string | null;
  candidate_count: number;
  error_code: string | null;
  retryable: boolean;
}

export interface DocumentVersion {
  id: string;
  document_id: string;
  version: number;
  title: string;
  content: string | null;
  file_size: number;
  created_by: string | null;
  note: string | null;
  created_at: string;
}

export interface UploadResult {
  id?: string;
  title: string;
  file_type?: string;
  file_size?: number;
  message: string;
  duplicate?: boolean;
  existing_doc_id?: string;
  existing_title?: string;
  similarity?: number;
  processing?: DocumentProcessingState | null;
}

export interface DataSource {
  id: string;
  organization_id: string;
  name: string;
  kind: string;
  root_path: string;
  device_id: string | null;
  sync_mode: string;
  last_heartbeat_at: string | null;
  ai_content_policy: AIContentPolicy;
  include_patterns: string[] | null;
  exclude_patterns: string[] | null;
  read_only: boolean;
  enabled: boolean;
  status: string;
  last_scan_at: string | null;
  last_error: string | null;
  connection_config: Record<string, string | null> | null;
  credential_expires_at: string | null;
  auto_sync: boolean;
  sync_interval_minutes: number;
  next_sync_at: string | null;
  connected_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface CloudProvider {
  provider: string;
  name: string;
  status: "available" | "needs_configuration" | "planned";
  auth_type: string;
  supports_incremental_sync: boolean;
}

export interface ConnectorCapability {
  available: boolean;
  status:
    | "available"
    | "unavailable_in_saas"
    | "disabled"
    | "safe_traversal_unavailable"
    | "needs_authorized_root"
    | "authorized_root_registry_unavailable"
    | "unknown_deployment_profile";
  reason: "desktop_profile" | "private_profile" | "development_profile" | "saas_forbidden";
  rescan_seconds: number | null;
}

export type ConnectorCapabilities = Record<string, ConnectorCapability>;

export interface CloudAuthorizeResponse {
  provider: string;
  authorization_url: string;
  expires_in: number;
}

export interface CloudSite {
  id: string;
  name: string;
  display_name: string;
  web_url?: string | null;
}

export interface CloudDrive {
  id: string;
  name: string;
  drive_type: string;
  web_url?: string | null;
  owner_name?: string | null;
}

export interface IngestionJob {
  id: string;
  source_id: string | null;
  document_id: string | null;
  job_kind: "source_sync" | "document_process";
  retry_of_id: string | null;
  root_job_id: string | null;
  attempt: number;
  status: string;
  discovered_count: number;
  processed_count: number;
  skipped_count: number;
  failed_count: number;
  result: Record<string, any> | null;
  error_summary: string | null;
  attempt_count: number;
  max_attempts: number;
  last_attempt_at: string | null;
  last_success_at: string | null;
  duration_ms: number | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
}

export interface SourceFile {
  id: string;
  document_id: string | null;
  relative_path: string;
  remote_item_id: string | null;
  remote_etag: string | null;
  content_hash: string;
  size_bytes: number;
  modified_ns: number;
  status: string;
  missing_since: string | null;
  failure_count: number;
  last_error: Record<string, unknown> | null;
  last_attempt_at: string | null;
  last_success_at: string | null;
  last_seen_at: string;
  created_at: string;
  updated_at: string;
}

export interface ParseArtifact {
  id: string;
  document_id: string | null;
  source_file_id: string | null;
  ingestion_job_id: string | null;
  status: string;
  parser_name: string;
  parser_version: string;
  source_extension: string;
  source_mime_type: string | null;
  content_hash: string;
  metadata_: Record<string, unknown> | null;
  warnings: unknown[] | null;
  quality_score: number;
  duration_ms: number | null;
  error: Record<string, unknown> | null;
  created_at: string;
}

export interface DocumentChunkStructure {
  id: string;
  index: number;
  heading: string;
  heading_path: string[];
  line_start?: number | null;
  line_end?: number | null;
  block_types: string[];
  token_count: number;
  content_preview: string;
}

export interface DocumentStructure {
  document_id: string;
  status: "ready" | "legacy" | "empty";
  chunk_count: number;
  total_tokens: number;
  parser_name?: string | null;
  parser_version?: string | null;
  parse_quality_score?: number | null;
  parse_warnings: string[];
  embedding_provider?: string | null;
  embedding_model?: string | null;
  chunks: DocumentChunkStructure[];
}

export interface DocumentStructureUpgradeItem {
  document_id: string;
  title: string;
  file_type: string;
  version: number;
  status: "ready" | "legacy" | "empty";
  current_chunk_count: number;
  has_parse_artifact: boolean;
  provenance_after_upgrade: "parse_artifact" | "legacy_content";
  locked: boolean;
  source_read_only: boolean;
}

export interface DocumentStructureUpgradePlan {
  total_documents: number;
  ready_count: number;
  legacy_count: number;
  empty_count: number;
  upgradeable_count: number;
  items: DocumentStructureUpgradeItem[];
}

export interface DocumentStructureUpgradeResult {
  upgraded: DocumentStructureUpgradeItem[];
  skipped: { document_id: string; title?: string; reason: string }[];
  failed: { document_id: string; title?: string; reason: string }[];
  plan: DocumentStructureUpgradePlan;
}

export interface DocumentRelationEvidence {
  source_document_id: string;
  source_document_title: string;
  source_chunk_id: string;
  source_heading?: string;
  source_line_start?: number | null;
  source_line_end?: number | null;
  source_excerpt: string;
  target_document_id: string;
  target_document_title: string;
  target_chunk_id: string;
  target_heading?: string;
  target_line_start?: number | null;
  target_line_end?: number | null;
  target_excerpt: string;
}

export interface DocumentRelation {
  id: string;
  document_id: string;
  related_document_id: string;
  related_document_title: string;
  relation_type: "support" | "complementary" | "contradiction" | "duplicate";
  confidence: number;
  summary: string;
  evidence: DocumentRelationEvidence[];
  status: "pending" | "confirmed" | "dismissed";
  stale: boolean;
  analysis_model?: string | null;
  source_version: number;
  target_version: number;
  reviewed_by?: string | null;
  reviewed_at?: string | null;
  created_at: string;
  updated_at: string;
}

export interface OrganizeDuplicate {
  id: string;
  title: string;
  similarity: number;
  reason: string;
}

export interface OrganizeGroup {
  group_id: string;
  master: { id: string; title: string };
  duplicates: OrganizeDuplicate[];
  merged_content: string;
  add_count: number;
  del_count: number;
  note: string;
  classification: Record<string, any>;
}

export interface OrganizePlan {
  summary: string;
  groups: OrganizeGroup[];
  title_suggestions: { id: string; title: string }[];
}

export interface OrganizeApplyGroup {
  group_id: string;
  master: { id: string; title: string };
  duplicates: OrganizeDuplicate[];
  merged_content: string;
  note: string;
  classification: Record<string, any>;
}

export interface Conversation {
  id: string;
  title: string;
  agent_id?: string | null;
  context_type: string;
  created_at: string;
  updated_at: string;
}

export interface Message {
  id: string;
  conversation_id: string;
  role: string;
  content: string;
  model?: string;
  sources?: CitationSource[];
  created_at: string;
}

export interface ResearchJob {
  id: string;
  organization_id: string;
  user_id: string;
  conversation_id: string;
  project_id: string | null;
  question: string;
  status: "ready" | "running" | "retryable" | "failed" | "completed" | "stale";
  stage: string;
  started_at: string;
  updated_at: string;
  elapsed_seconds: number;
  retryable: boolean;
  error_code: string | null;
  message_id: string | null;
}

export interface ChatResponse {
  conversation_id: string;
  message_id: string;
  content: string;
  model: string;
  sources: CitationSource[];
  token_count?: number;
}

export interface CitationSource {
  citation_id: string;
  document_id: string;
  document_title: string;
  chunk_index: number;
  chunk_id?: string | null;
  index_generation?: string | null;
  chunk_heading: string;
  heading_path?: string[];
  chunk_content: string;
  line_start?: number | null;
  line_end?: number | null;
  parser_name?: string | null;
  parser_version?: string | null;
  embedding_provider?: string | null;
  embedding_model?: string | null;
  relevance_score: number;
}

export interface Agent {
  id: string;
  name: string;
  slug: string;
  description?: string;
  icon?: string;
  category: string;
  capabilities?: any;
  model: string;
  is_active: boolean;
  is_builtin: boolean;
  created_at: string;
}

export interface Comment {
  id: string;
  document_id: string;
  user_id: string | null;
  parent_id: string | null;
  content: string;
  mentions: string[];
  created_at: string;
  updated_at: string;
  user_name: string | null;
  user_email: string | null;
  replies: Comment[];
}

export interface OrganizationSettings {
  id: string;
  organization_id: string;
  openai_api_key?: string | null;
  anthropic_api_key?: string | null;
  deepseek_api_key?: string | null;
  ai_mode: AIExecutionMode;
  local_ai_base_url?: string | null;
  local_ai_model?: string | null;
  local_ai_api_key_configured: boolean;
  notifications_email: boolean;
  notifications_ai: boolean;
  notifications_comments: boolean;
  notifications_tasks: boolean;
  notifications_updates: boolean;
  smtp_host?: string | null;
  smtp_port?: number;
  smtp_user?: string | null;
  smtp_password?: string | null;
  smtp_from?: string | null;
  smtp_tls?: boolean;
  digest_enabled?: boolean;
  digest_hour?: number;
  slack_webhook?: string | null;
  feishu_webhook?: string | null;
  github_token?: string | null;
  notion_webhook?: string | null;
  theme_mode: string;
  accent_color: string;
  auto_confirm_threshold: number;
}

export interface OrganizationSettingsUpdate {
  openai_api_key?: string | null;
  anthropic_api_key?: string | null;
  deepseek_api_key?: string | null;
  ai_mode?: AIExecutionMode;
  local_ai_base_url?: string | null;
  local_ai_model?: string | null;
  local_ai_api_key?: string | null;
  notifications_email?: boolean;
  notifications_ai?: boolean;
  notifications_comments?: boolean;
  notifications_tasks?: boolean;
  notifications_updates?: boolean;
  smtp_host?: string | null;
  smtp_port?: number | null;
  smtp_user?: string | null;
  smtp_password?: string | null;
  smtp_from?: string | null;
  smtp_tls?: boolean;
  digest_enabled?: boolean;
  digest_hour?: number | null;
  slack_webhook?: string | null;
  feishu_webhook?: string | null;
  github_token?: string | null;
  notion_webhook?: string | null;
  theme_mode?: string;
  accent_color?: string;
}

export type AIExecutionMode = "mdos_cloud" | "local" | "disabled";
export type AIContentPolicy = "inherit" | "allow_cloud" | "local_only";

export interface AICapabilitySnapshot {
  mode: AIExecutionMode;
  executable: boolean;
  reason: string;
  recovery_action: string | null;
  checked_at: string;
}

export interface AIExecutionSettingsUpdate {
  ai_mode: AIExecutionMode;
  local_ai_base_url?: string | null;
  local_ai_model?: string | null;
  local_ai_api_key?: string | null;
  auto_confirm_threshold?: number;
}

export interface Project {
  id: string;
  organization_id: string;
  owner_user_id?: string | null;
  owner_name?: string | null;
  code: string;
  name: string;
  quarter?: string | null;
  progress: number;
  health: "on_track" | "at_risk" | "off_track";
  budget?: string | null;
  members?: string[] | null;
  member_names?: Record<string, string>;
}

export interface ProjectTask {
  id: string;
  project_id: string;
  title: string;
  description?: string | null;
  status: "backlog" | "todo" | "doing" | "review" | "done";
  priority: "P0" | "P1" | "P2" | "P3";
  assignee_user_id?: string | null;
  assignee_name?: string | null;
  assignee_email?: string | null;
  reviewers?: string[] | null;
  reviewer_names?: string[];
  due_label?: string | null;
  start_date?: string | null;
  due_date?: string | null;
  tags?: string[] | null;
  progress: number;
  order_index?: number;
  comments: number;
  unread_comments?: number;
  attachments: number;
  subtasks?: { done: number; total: number } | null;
  linked_docs?: string[] | null;
}

export interface TaskComment {
  id: string;
  task_id: string;
  user_id?: string | null;
  author_name?: string | null;
  content: string;
  created_at?: string | null;
}

export interface WorkflowRun {
  id: string;
  organization_id: string;
  document_id?: string | null;
  project_id?: string | null;
  triggered_by?: string | null;
  workflow_type: string;
  status: string;
  input_payload?: WorkflowInputPayload | null;
  result_summary?: string | null;
  result_tasks?: WorkflowTaskCandidate[] | null;
  task_candidates?: WorkflowTaskCandidate[] | null;
  publication_blocker?: string | null;
  stale_message?: string | null;
  created_at?: string | null;
}

export type WorkflowPurpose = "general" | "daily_secretary";

export interface WorkflowResearchFinding {
  statement: string;
  citation_ids: string[];
}

export interface WorkflowResearchConflict {
  description: string;
  citation_ids: string[];
}

export interface WorkflowResearchInference {
  statement: string;
  basis_citation_ids: string[];
  uncertainty: string;
}

export interface WorkflowResearchRecommendation {
  action: string;
  basis_citation_ids: string[];
}

export interface WorkflowResearchReport {
  conclusion: string;
  conclusion_citation_ids: string[];
  findings: WorkflowResearchFinding[];
  conflicts: WorkflowResearchConflict[];
  inferences: WorkflowResearchInference[];
  missing_information: string[];
  recommended_actions: WorkflowResearchRecommendation[];
}

export interface WorkflowResearchConstraint {
  id: string;
  kind: "conflict" | "inference" | "missing_information";
  text: string;
  uncertainty?: string | null;
  allowed_citation_ids: string[];
}

export interface WorkflowResearchAction {
  id: string;
  action: string;
  basis_citation_ids: string[];
}

export interface WorkflowInputPayload extends Record<string, unknown> {
  purpose?: WorkflowPurpose;
  server_day?: string;
  project_name?: string;
  conversation_id?: string;
  message_id?: string;
  report?: WorkflowResearchReport;
  research_constraints?: WorkflowResearchConstraint[];
  research_actions?: WorkflowResearchAction[];
  unresolved_constraint_ids?: string[];
  publication_blocker?: string | null;
}

export interface WorkflowTaskCandidate {
  id: string;
  status: "candidate" | "confirmed";
  title: string;
  description?: string | null;
  priority: string;
  tags: string[];
  objective?: string;
  next_step?: string;
  suggested_owner?: string | null;
  due_date?: string | null;
  estimated_minutes?: number | null;
  dependency_candidate_ids?: string[];
  acceptance_criteria?: string[];
  risk?: string | null;
  uncertainty?: string | null;
  source_citation_ids?: string[];
  research_action_ids?: string[];
  addresses_constraint_ids?: string[];
  blocked_by_constraint_ids?: string[];
  task_id?: string | null;
  project_task_id?: string | null;
  task_status?: ProjectTask["status"] | null;
  evidence?: Record<string, unknown> & {
    source_quote?: string;
    sources?: Array<{
      citation_id: string;
      document_id: string;
      document_title: string;
    }>;
  };
}

export interface SearchResult {
  query: string;
  documents: {
    id: string;
    title: string;
    summary?: string | null;
    category?: string | null;
    type: string;
    score?: number;
  }[];
  agents: { id: string; name: string; description?: string | null; category: string }[];
  members: { id: string; name: string; email: string; position?: string | null }[];
  projects: { id: string; code: string; name: string; health: string; progress: number }[];
  tasks: { id: string; project_id: string; title: string; status: string; priority: string }[];
}

export interface Plan {
  id: string;
  code: string;
  name: string;
  user_limit: number;
  document_limit: number;
  ai_call_limit_monthly: number;
  storage_limit_mb: number;
  price_monthly: number;
  is_active: boolean;
}

export interface Subscription {
  id: string;
  organization_id: string;
  plan_id: string;
  status: string;
  started_at?: string | null;
  ends_at?: string | null;
}

export interface BillingUsage {
  documents_used: number;
  document_limit: number | null;
  members_used: number;
  member_limit: number | null;
  ai_calls_used: number;
  ai_call_limit_monthly: number | null;
  storage_used_mb: number;
  storage_limit_mb: number | null;
}

export interface AnalyticsOverview {
  kpis: {
    documents: number;
    conversations: number;
    messages: number;
    agents: number;
    members: number;
    comments: number;
    projects: number;
    tasks: number;
    tasks_done: number;
  };
  task_status: { key: string; label: string; count: number }[];
  task_priority: { key: string; count: number }[];
  project_health: { key: string; label: string; count: number }[];
  doc_types: { type: string; count: number }[];
  agents: { id: string; name: string; category: string; is_builtin: boolean }[];
  activity: { date: string; count: number }[];
  projects: {
    id: string;
    code: string;
    name: string;
    health: string;
    progress: number;
    tasks: number;
    quarter?: string | null;
  }[];
}

export interface AnalyticsInsight {
  tone: "danger" | "warning" | "success";
  title: string;
  body: string;
  sources: string[];
  kind: string;
}

export interface PendingKnowledgeReview {
  id: string;
  title: string;
  category: string;
  labels: string[];
  updated_at: string;
}

export interface KnowledgeAuditEvent {
  id: string;
  document_id?: string | null;
  action: string;
  detail?: string | null;
  payload?: Record<string, unknown> | null;
  created_at: string;
}

export interface BusinessMetric {
  id: string;
  metric_key: string;
  label: string;
  value: number;
  unit: string;
  period: string;
  created_at?: string;
}

export interface AppNotification {
  id: string;
  organization_id: string;
  user_id: string;
  type: string;
  title: string;
  body?: string | null;
  link?: string | null;
  actor_name?: string | null;
  is_read: boolean;
  created_at?: string | null;
}

export interface NotificationList {
  unread: number;
  total: number;
  offset: number;
  limit: number;
  has_more: boolean;
  items: AppNotification[];
}

export interface NotificationPreferences {
  user_id: string;
  notifications_email: boolean;
  notifications_ai: boolean;
  notifications_comments: boolean;
  notifications_tasks: boolean;
  notifications_updates: boolean;
}

export interface Memory {
  id: string;
  memory_type:
    | "person"
    | "organization"
    | "project"
    | "event"
    | "fact"
    | "promise"
    | "decision"
    | "risk"
    | "opportunity"
    | "action";
  title: string;
  content: string;
  source_quote?: string | null;
  confidence: number;
  status: "candidate" | "confirmed" | "expired" | "revoked";
  event_time?: string | null;
  deadline?: string | null;
  related_person?: string | null;
  related_organization?: string | null;
  related_project?: string | null;
  related_goal?: string | null;
  confirmed_by?: string | null;
  confirmed_at?: string | null;
  document_id?: string | null;
  created_at?: string | null;
  metadata_?: Record<string, any> | null;
  evidence: MemoryEvidence[];
  can_confirm: boolean;
  conflicts: MemoryConflict[];
}

export interface MemoryEvidence {
  memory_evidence_id?: string;
  memory_id?: string;
  document_id: string;
  document_title: string;
  document_version: number;
  document_content_hash: string;
  index_generation?: string | null;
  source_quote: string;
  quote_start: number;
  quote_end: number;
  quote_hash: string;
  is_current: boolean;
  open_target: string;
}

export interface MemoryConflict {
  memory_id: string;
  title: string;
  content: string;
  deadline?: string | null;
  event_time?: string | null;
  evidence: MemoryEvidence[];
}

export interface MemoryStats {
  total: number;
  by_status: Record<string, number>;
  by_type: Record<string, number>;
  auto_confirmed_count?: number;
}

export interface MemoryGraph {
  nodes: { id: string; memory_type: string; title: string; confidence: number }[];
  edges: { source: string; target: string; relation_type: string }[];
}

export interface MemoryTimelineItem {
  id: string;
  memory_type: string;
  title: string;
  date: string;
  confidence: number;
}

export interface RiskOpportunityOverview {
  risks: Memory[];
  opportunities: Memory[];
  pending_decisions: Memory[];
  summary: { total_risks: number; total_opportunities: number; total_pending_decisions: number };
}

export type ActionType =
  | "deadline"
  | "risk"
  | "decision"
  | "opportunity"
  | "stale_project"
  | "waiting_reply"
  | "goal_deviation";
export type ActionStatus = "pending" | "accepted" | "postponed" | "dismissed" | "completed";
export type DismissalCategory = "not_relevant" | "wrong_priority" | "already_handled" | "other";

export interface DailyActionEvidence {
  memory_id: string;
  memory_evidence_id: string;
  document_id: string;
  document_title: string;
  source_quote: string;
  document_version: number;
  index_generation?: string | null;
  open_target: string;
}

export interface DailyAction {
  id: string;
  action_type: ActionType;
  title: string;
  description?: string | null;
  original_title?: string | null;
  original_description?: string | null;
  original_deadline?: string | null;
  user_edited: boolean;
  final_score: number;
  score_explanation?: {
    components?: Record<string, number>;
    reasons?: string[];
    provider_confidence?: number;
  } | null;
  uncertainty_reason?: string | null;
  action_date: string;
  deadline?: string | null;
  status: ActionStatus;
  feedback_category?: DismissalCategory | null;
  postponed_until?: string | null;
  evidence: DailyActionEvidence[];
  can_execute: boolean;
  invalidation_reason?: string | null;
}

export interface DailyBriefing {
  id: string;
  briefing_date: string;
  summary?: string | null;
  stats?: {
    risk_count?: number;
    opportunity_count?: number;
    total_actions?: number;
  } | null;
}

export type WorkSecretaryActionGroup =
  | "top_priorities"
  | "decisions"
  | "commitments"
  | "waiting_replies"
  | "stalled_projects"
  | "risks"
  | "opportunities"
  | "meeting_preparation"
  | "information_changes";

export interface WorkSecretaryAction extends DailyAction {
  primary_group: WorkSecretaryActionGroup;
  secondary_tags: string[];
}

export interface WorkSecretaryDashboard {
  dashboard_date: string;
  source_health: MemoryPipelineStatus;
  briefing: DailyBriefing | null;
  actions: WorkSecretaryAction[];
  groups: Record<WorkSecretaryActionGroup, WorkSecretaryAction[]>;
  blocking_reason?: string | null;
  recovery_action?: string | null;
  generation_id?: string | null;
  generation_fingerprint?: string | null;
  generated_at?: string | null;
  is_fresh: boolean;
}

export interface SecretarySignal {
  id: string;
  kind:
    | "reply_needed"
    | "waiting_other"
    | "review_thread"
    | "meeting"
    | "conflict"
    | "reminder"
    | "completion_review"
    | "evidence_review";
  title: string;
  detail: string;
  occurred_at: string | null;
  document_ids: string[];
  action_id: string | null;
  can_complete: boolean;
}

export interface SecretaryOverview {
  generated_at: string;
  timezone: string;
  automation_status: "running" | "disabled" | "local_model_required" | "not_running";
  refresh_seconds: number;
  signals: SecretarySignal[];
  weekly_review: {
    since: string;
    through: string;
    completed: number;
    open: number;
    overdue: number;
    dismissed: number;
    completion_rate: number | null;
    summary: string;
  };
  scope_notes: string[];
}

export interface WorkSecretaryGeneration {
  generation_id: string;
  fingerprint: string;
  reused: boolean;
  dashboard: WorkSecretaryDashboard;
}

export type WorkSecretaryPreparationStage =
  "indexing" | "analysis" | "review_required" | "ready" | "blocked" | "failed";

export interface WorkSecretaryPreparation {
  preparation_id: string;
  stage: WorkSecretaryPreparationStage;
  document_count: number;
  index_scheduled_count: number;
  index_active_count: number;
  index_failed_count: number;
  analysis_scheduled_count: number;
  analysis_active_count: number;
  analysis_failed_count: number;
  analysis_ready_count: number;
  review_required_count: number;
  confirmed_memory_count: number;
  blockers: string[];
  failures: WorkSecretaryPreparationFailure[];
}

export interface WorkSecretaryPreparationFailure {
  document_id: string;
  document_title: string;
  stage: "indexing" | "analysis";
  error_code: string;
  retryable: boolean;
}

export interface DashboardStats {
  documents: number;
  conversations: number;
  messages: number;
  agents: number;
  members: number;
  projects: number;
  tasks: number;
  tasks_done: number;
  recent_documents: { id: string; title: string; updated_at: string; file_type: string }[];
  recent_conversations: { id: string; title: string; updated_at: string }[];
}

export interface TaskDraftInput {
  project_id: string;
  title: string;
  description?: string | null;
  assignee_user_id?: string | null;
  due_date?: string | null;
  priority?: "P0" | "P1" | "P2" | "P3";
  selected_evidence_ids: string[];
}

export interface TaskDraftResult {
  id: string;
  action_id: string;
  project_id: string;
  title: string;
  description?: string | null;
  assignee_user_id?: string | null;
  due_date?: string | null;
  status: string;
  priority: string;
  linked_docs: string[];
  selected_evidence_ids: string[];
}

export interface ActionStats {
  period_days: number;
  total: number;
  accepted: number;
  completed: number;
  dismissed: number;
  postponed: number;
  acceptance_rate: number;
  completion_rate: number;
  dismissal_reasons: Record<DismissalCategory, number>;
}

export type DecisionStatus = "open" | "decided" | "retrospected" | "archived";
export type EvidenceType = "support" | "against" | "neutral";
export type ReassessmentReason =
  | "evidence_revoked"
  | "evidence_stale"
  | "assumption_due"
  | "assumption_refuted"
  | "review_overdue"
  | "follow_up_overdue"
  | "new_conflicting_evidence";

export interface Decision {
  id: string;
  organization_id: string;
  title: string;
  question: string;
  context?: string | null;
  project_id?: string | null;
  related_persons?: string[] | null;
  related_goals?: string[] | null;
  deadline?: string | null;
  decided_at?: string | null;
  status: DecisionStatus;
  visibility: "private" | "organization";
  allowed_user_ids: string[];
  version: number;
  decision?: string | null;
  decision_maker?: string | null;
  selected_option_id?: string | null;
  decision_rationale?: string | null;
  decided_by?: string | null;
  expected_outcome?: string | null;
  next_review_at?: string | null;
  needs_reassessment?: boolean;
  reassessment_reasons?: ReassessmentReason[];
  can_manage?: boolean;
  created_by?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface DecisionEvidence {
  id: string;
  stance: EvidenceType;
  provenance_status: "verified" | "legacy_unverified";
  current: boolean;
  invalidation_reason?: "evidence_revoked" | "evidence_stale" | "legacy_unverified" | null;
  title: string;
  content?: string | null;
  source_quote?: string | null;
  memory_id?: string | null;
  memory_evidence_id?: string | null;
  document_id?: string | null;
  document_title?: string | null;
  document_version?: number | null;
  index_generation?: string | null;
  open_target?: string | null;
  note?: string | null;
  created_at?: string | null;
}

export interface DecisionOptionInput {
  title: string;
  description?: string;
  pros?: string[];
  cons?: string[];
  cost_estimate?: string;
  risk_level?: "low" | "medium" | "high";
  reversibility?: "reversible" | "irreversible";
  expected_outcome?: string;
  tradeoffs?: string[];
  expected_version: number;
}

export interface DecisionOption {
  id: string;
  decision_id: string;
  title: string;
  description?: string | null;
  pros?: string[] | null;
  cons?: string[] | null;
  cost_estimate?: string | null;
  risk_level?: string | null;
  reversibility?: string | null;
  expected_outcome?: string | null;
  tradeoffs: string[];
  is_selected: boolean;
  selection_reason?: string | null;
  created_at?: string | null;
}

export interface DecisionAssumption {
  id: string;
  kind: "assumption" | "unknown";
  content: string;
  status: "open" | "confirmed" | "refuted" | "retired";
  review_due_at?: string | null;
  resolved_at?: string | null;
  resolution_evidence_id?: string | null;
  created_at?: string | null;
}

export interface DecisionFollowUp {
  id: string;
  title: string;
  owner_id?: string | null;
  due_at?: string | null;
  status: "pending" | "completed" | "cancelled";
  completed_at?: string | null;
}

export interface DecisionRetrospective {
  id: string;
  expected_outcome?: string | null;
  actual_outcome: string;
  result: "better" | "as_expected" | "worse" | "inconclusive";
  assumptions_confirmed: string[];
  assumptions_refuted: string[];
  what_worked?: string | null;
  what_failed?: string | null;
  lessons_learned: string;
  next_review_at?: string | null;
  created_by?: string | null;
  created_at?: string | null;
}

export interface DecisionLessonCandidate {
  id: string;
  artifact_type: "decision_lesson_candidate";
  is_memory: false;
  decision_id: string;
  retrospective_id: string;
  lesson: string;
  applicable_situation?: string | null;
  anti_pattern?: string | null;
  created_at?: string | null;
}

export interface DecisionAnalysis {
  id: string;
  decision_version: number;
  stale: boolean;
  redacted?: boolean;
  execution_mode: "mdos_cloud" | "local";
  provider: string;
  model: string;
  evidence_summary: string;
  option_tradeoffs: {
    option_id: string;
    benefits: string[];
    costs: string[];
    risks: string[];
    reversibility_analysis: string;
  }[];
  counterargument: string;
  missing_information: string[];
  citation_ids: string[];
  created_at?: string | null;
}

export interface DecisionTimelineEvent {
  id: string;
  decision_version: number;
  event_type: string;
  payload: Record<string, unknown>;
  actor_id?: string | null;
  created_at?: string | null;
}

export interface DecisionDetail {
  decision: Decision;
  evidence: DecisionEvidence[];
  options: DecisionOption[];
  assumptions: DecisionAssumption[];
  follow_ups: DecisionFollowUp[];
  retrospectives: DecisionRetrospective[];
  lesson_candidates: DecisionLessonCandidate[];
  analyses: DecisionAnalysis[];
  timeline: DecisionTimelineEvent[];
  needs_reassessment: boolean;
  reassessment_reasons: ReassessmentReason[];
  history_counts?: {
    retrospectives: number;
    lesson_candidates: number;
    retrospectives_truncated: boolean;
    lesson_candidates_truncated?: boolean;
  };
  history_limits?: { timeline: number; analyses: number; retrospectives: number };
}

export interface DecisionStats {
  period_days: number;
  visible_total: number;
  by_status: Record<string, number>;
  reviews_due: number;
  overdue_follow_ups: number;
  review_results: Record<string, number>;
}

// ── Timeline ─────────────────────────────────────────────────────

export interface TimelineEvent {
  id: string;
  source_type: string;
  source_id?: string;
  source_title?: string;
  title: string;
  description?: string;
  event_time?: string;
  event_type?: string;
  entity_key?: string;
  entity_type?: string;
  ai_category?: string;
  ai_importance?: number;
  created_at?: string;
}

export interface TimelineStats {
  total: number;
  by_source: Record<string, number>;
  by_category: Record<string, number>;
}

export const timelineAPI = {
  list: (
    orgId: string,
    opts?: {
      source_type?: string;
      entity_key?: string;
      start_time?: string;
      end_time?: string;
      limit?: number;
      offset?: number;
    },
  ) =>
    request<{ items: TimelineEvent[] }>("GET", "/timeline", {
      params: { org_id: orgId, ...opts } as any,
    }),
  getEntityTimeline: (entityKey: string, orgId: string) =>
    request<{ entity_key: string; events: TimelineEvent[] }>(
      "GET",
      `/timeline/entity/${entityKey}`,
      { params: { org_id: orgId } },
    ),
  getStats: (orgId: string) =>
    request<TimelineStats>("GET", "/timeline/stats", {
      params: { org_id: orgId },
    }),
};

export { getToken, setToken, clearToken, API_BASE };
