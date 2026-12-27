import { createFileRoute } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";
import { Sidebar } from "@/components/os/Sidebar";
import { TopBar } from "@/components/os/TopBar";
import { ContinuityConnectionPanel } from "@/components/continuity/ContinuityConnectionPanel";
import { LocalMacSourcePanel } from "@/components/continuity/LocalMacSourcePanel";
import { useAuth } from "@/lib/auth/AuthProvider";
import { useProductCapabilities } from "@/lib/product-capabilities-provider";
import { useAICapability } from "@/lib/ai-capabilities-provider";
import { presentAICapability } from "@/lib/ai-capabilities";
import { parseSettingsSearch, resolveSettingsSection } from "@/lib/settings-ai.logic";
import {
  authAPI,
  orgAPI,
  billingAPI,
  notificationAPI,
  settingsAPI,
  type AIExecutionMode,
  type BillingUsage,
  type Plan,
} from "@/lib/api/client";
import { cn } from "@/lib/utils";
import {
  AI_EXECUTION_MODES,
  aiExecutionFormReducer,
  type AIExecutionFormDraft,
  type AIExecutionFormState,
} from "@/lib/local-source-capability";
import {
  User,
  Building,
  Key,
  Bell,
  Shield,
  Palette,
  Globe,
  Database,
  Mail,
  Send,
  Save,
  Check,
  RefreshCw,
} from "lucide-react";
import { toast } from "sonner";

type NotificationState = {
  email: boolean;
  ai: boolean;
  comments: boolean;
  tasks: boolean;
  updates: boolean;
};

export const Route = createFileRoute("/settings/")({
  validateSearch: parseSettingsSearch,
  component: SettingsPage,
  head: () => ({
    meta: [
      { title: "设置中心 · MDOS" },
      { name: "description", content: "系统设置：个人资料、企业配置、API 密钥、通知偏好。" },
    ],
  }),
});

const allSections = [
  { id: "profile", label: "个人资料", icon: User, adminOnly: false },
  { id: "organization", label: "企业配置", icon: Building, adminOnly: true },
  { id: "api", label: "AI 执行", icon: Key, adminOnly: true },
  { id: "notifications", label: "通知偏好", icon: Bell, adminOnly: false },
  { id: "email", label: "邮件服务", icon: Mail, adminOnly: true },
  { id: "security", label: "安全设置", icon: Shield, adminOnly: false },
  { id: "appearance", label: "外观主题", icon: Palette, adminOnly: false },
  { id: "integrations", label: "集成服务", icon: Globe, adminOnly: false },
  { id: "data", label: "数据管理", icon: Database, adminOnly: true },
];

function SettingsPage() {
  const { user, org, permissions } = useAuth();
  const { capabilities } = useProductCapabilities();
  const {
    capability: aiCapability,
    status: aiCapabilityStatus,
    refresh: refreshAICapability,
  } = useAICapability();
  const search = Route.useSearch();
  const isAdmin = permissions?.can_manage === true;
  const cloudAIRequiresSubscription = org?.plan === "local";
  const sections = allSections.filter((s) => !s.adminOnly || isAdmin);
  const [activeSection, setActiveSection] = useState(() =>
    resolveSettingsSection(search.section, isAdmin),
  );
  const [saved, setSaved] = useState(false);
  const [saving, setSaving] = useState(false);

  const [profileName, setProfileName] = useState("");
  const [profilePosition, setProfilePosition] = useState("CEO");
  const [profilePhone, setProfilePhone] = useState("");

  const [orgName, setOrgName] = useState("");
  const [orgDescription, setOrgDescription] = useState("");

  const [aiMode, setAIMode] = useState<AIExecutionMode>("disabled");
  const [savedAIMode, setSavedAIMode] = useState<AIExecutionMode>("disabled");
  const [localAIBaseUrl, setLocalAIBaseUrl] = useState("");
  const [localAIModel, setLocalAIModel] = useState("");
  const [localAIKey, setLocalAIKey] = useState("");
  const [localAIKeyConfigured, setLocalAIKeyConfigured] = useState(false);
  const savedAIFormRef = useRef<AIExecutionFormDraft>({
    mode: "disabled",
    localBaseUrl: "",
    localModel: "",
    localKey: "",
    localKeyConfigured: false,
  });
  const [notifications, setNotifications] = useState<NotificationState>({
    email: true,
    ai: true,
    comments: true,
    tasks: true,
    updates: false,
  });
  const [themeMode, setThemeMode] = useState("light");
  const [accentColor, setAccentColor] = useState("bg-gold");
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [twoFaEnabled, setTwoFaEnabled] = useState(false);
  const [twoFaSecret, setTwoFaSecret] = useState("");
  const [twoFaCode, setTwoFaCode] = useState("");
  const [twoFaStep, setTwoFaStep] = useState<"idle" | "setup" | "disable">("idle");
  const [exporting, setExporting] = useState(false);
  const [webhooks, setWebhooks] = useState<Record<string, string>>({
    slack: "",
    feishu: "",
    github: "",
    notion: "",
  });
  const [integrationTesting, setIntegrationTesting] = useState<string | null>(null);
  const [integrationResult, setIntegrationResult] = useState<
    Record<string, { ok: boolean; message: string }>
  >({});
  const [smtpHost, setSmtpHost] = useState("");
  const [smtpPort, setSmtpPort] = useState(587);
  const [smtpUser, setSmtpUser] = useState("");
  const [smtpPassword, setSmtpPassword] = useState("");
  const [smtpFrom, setSmtpFrom] = useState("");
  const [smtpTls, setSmtpTls] = useState(true);
  const [digestEnabled, setDigestEnabled] = useState(false);
  const [digestHour, setDigestHour] = useState(8);
  const [testingSmtp, setTestingSmtp] = useState(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; message: string } | null>(null);
  const [billingUsage, setBillingUsage] = useState<BillingUsage | null>(null);
  const [currentPlan, setCurrentPlan] = useState<Plan | null>(null);

  useEffect(() => {
    setProfileName(user?.full_name || "");
    setProfilePosition(user?.position || "CEO");
    setProfilePhone(user?.phone || "");
    setOrgName(org?.name || "");
    setOrgDescription(org?.description || "");
  }, [user, org]);

  useEffect(() => {
    setActiveSection(resolveSettingsSection(search.section, isAdmin));
  }, [search.section, isAdmin]);

  useEffect(() => {
    if (!org) return;
    orgAPI
      .getSettings(org.id)
      .then((settings) => {
        const persistedAIForm: AIExecutionFormDraft = {
          mode: settings.ai_mode || "disabled",
          localBaseUrl: settings.local_ai_base_url || "",
          localModel: settings.local_ai_model || "",
          localKey: "",
          localKeyConfigured: settings.local_ai_api_key_configured === true,
        };
        savedAIFormRef.current = persistedAIForm;
        setAIMode(persistedAIForm.mode);
        setSavedAIMode(persistedAIForm.mode);
        setLocalAIBaseUrl(persistedAIForm.localBaseUrl);
        setLocalAIModel(persistedAIForm.localModel);
        setLocalAIKey(persistedAIForm.localKey);
        setLocalAIKeyConfigured(persistedAIForm.localKeyConfigured);
        setNotifications({
          email: settings.notifications_email,
          ai: settings.notifications_ai,
          comments: settings.notifications_comments,
          tasks: settings.notifications_tasks,
          updates: settings.notifications_updates,
        });
        notificationAPI
          .preferences()
          .then((p) =>
            setNotifications({
              email: p.notifications_email,
              ai: p.notifications_ai,
              comments: p.notifications_comments,
              tasks: p.notifications_tasks,
              updates: p.notifications_updates,
            }),
          )
          .catch(() => {});
        setThemeMode(settings.theme_mode || "light");
        setAccentColor(settings.accent_color || "bg-gold");
        setSmtpHost(settings.smtp_host || "");
        setSmtpPort(settings.smtp_port || 587);
        setSmtpUser(settings.smtp_user || "");
        setSmtpPassword(settings.smtp_password || "");
        setSmtpFrom(settings.smtp_from || "");
        setSmtpTls(settings.smtp_tls !== false);
        setDigestEnabled(settings.digest_enabled === true);
        setDigestHour(settings.digest_hour ?? 8);
        setWebhooks({
          slack: settings.slack_webhook || "",
          feishu: settings.feishu_webhook || "",
          github: settings.github_token || "",
          notion: settings.notion_webhook || "",
        });
      })
      .catch(() => {
        // keep defaults
      });

    billingAPI
      .usage(org.id)
      .then(setBillingUsage)
      .catch(() => {});
    billingAPI
      .subscription(org.id)
      .then((data) => setCurrentPlan(data.plan))
      .catch(() => {});
  }, [org]);

  useEffect(() => {
    authAPI
      .twoFaStatus()
      .then((s) => setTwoFaEnabled(s.enabled))
      .catch(() => {});
  }, []);

  const currentAIFormState = (): AIExecutionFormState => ({
    saved: savedAIFormRef.current,
    draft: {
      mode: aiMode,
      localBaseUrl: localAIBaseUrl,
      localModel: localAIModel,
      localKey: localAIKey,
      localKeyConfigured: localAIKeyConfigured,
    },
  });

  const applyAIFormDraft = (draft: AIExecutionFormDraft) => {
    setAIMode(draft.mode);
    setLocalAIBaseUrl(draft.localBaseUrl);
    setLocalAIModel(draft.localModel);
    setLocalAIKey(draft.localKey);
    setLocalAIKeyConfigured(draft.localKeyConfigured);
  };

  const handleSave = async () => {
    if (!user || !org) return;
    setSaving(true);
    try {
      if (activeSection === "profile") {
        await authAPI.updateMe({
          full_name: profileName,
          position: profilePosition,
          phone: profilePhone,
        });
      }

      if (activeSection === "organization") {
        await orgAPI.update(org.id, {
          name: orgName,
          description: orgDescription,
        });
      }

      if (activeSection === "api") {
        const updated = await settingsAPI.updateAIExecution(org.id, {
          ai_mode: aiMode,
          ...(aiMode === "local"
            ? {
                local_ai_base_url: localAIBaseUrl.trim() || null,
                local_ai_model: localAIModel.trim() || null,
                ...(localAIKey.trim() ? { local_ai_api_key: localAIKey.trim() } : {}),
              }
            : {}),
        });
        const persistedAIForm: AIExecutionFormDraft = {
          mode: updated.ai_mode,
          localBaseUrl: updated.local_ai_base_url || "",
          localModel: updated.local_ai_model || "",
          localKey: "",
          localKeyConfigured: updated.local_ai_api_key_configured,
        };
        savedAIFormRef.current = persistedAIForm;
        setSavedAIMode(persistedAIForm.mode);
        applyAIFormDraft(persistedAIForm);
        await refreshAICapability();
      }

      if (activeSection === "notifications") {
        await orgAPI.updateSettings(org.id, {
          notifications_email: notifications.email,
          notifications_ai: notifications.ai,
          notifications_comments: notifications.comments,
          notifications_tasks: notifications.tasks,
          notifications_updates: notifications.updates,
        });
        await notificationAPI.updatePreferences({
          notifications_email: notifications.email,
          notifications_ai: notifications.ai,
          notifications_comments: notifications.comments,
          notifications_tasks: notifications.tasks,
          notifications_updates: notifications.updates,
        });
      }

      if (activeSection === "email") {
        await orgAPI.updateSettings(org.id, {
          smtp_host: smtpHost || null,
          smtp_port: smtpPort,
          smtp_user: smtpUser || null,
          smtp_password: smtpPassword || null,
          smtp_from: smtpFrom || null,
          smtp_tls: smtpTls,
          digest_enabled: digestEnabled,
          digest_hour: digestHour,
        });
      }

      if (activeSection === "integrations") {
        await orgAPI.updateSettings(org.id, {
          slack_webhook: webhooks.slack || null,
          feishu_webhook: webhooks.feishu || null,
          github_token: webhooks.github || null,
          notion_webhook: webhooks.notion || null,
        });
      }

      if (activeSection === "appearance") {
        await orgAPI.updateSettings(org.id, {
          theme_mode: themeMode,
          accent_color: accentColor,
        });
      }

      if (activeSection === "security") {
        if (!currentPassword || !newPassword || !confirmPassword) {
          throw new Error("请完整填写密码字段");
        }
        if (newPassword !== confirmPassword) {
          throw new Error("两次输入的新密码不一致");
        }
        await authAPI.changePassword({
          current_password: currentPassword,
          new_password: newPassword,
        });
        setCurrentPassword("");
        setNewPassword("");
        setConfirmPassword("");
      }

      setSaved(true);
      setTimeout(() => setSaved(false), 2000);
      toast.success("设置已保存");
    } catch (error: any) {
      if (activeSection === "api") {
        applyAIFormDraft(
          aiExecutionFormReducer(currentAIFormState(), { type: "save_rejected" }).draft,
        );
        setSavedAIMode(savedAIFormRef.current.mode);
      }
      toast.error(error?.message || "保存失败");
    } finally {
      setSaving(false);
    }
  };

  const selectAIMode = (nextMode: AIExecutionMode) => {
    if (nextMode === aiMode) return;
    const nextLabel = AI_EXECUTION_MODES.find((mode) => mode.value === nextMode)?.label ?? nextMode;
    const currentLabel =
      AI_EXECUTION_MODES.find((mode) => mode.value === savedAIMode)?.label ?? savedAIMode;
    const confirmed = window.confirm(
      `将 AI 执行模式从“${currentLabel}”切换为“${nextLabel}”？保存后新的 AI 请求会按该边界执行。`,
    );
    applyAIFormDraft(
      aiExecutionFormReducer(currentAIFormState(), {
        type: "confirm_mode",
        nextMode,
        confirmed,
      }).draft,
    );
  };

  const handleTestSmtp = async () => {
    if (!org) return;
    setTestingSmtp(true);
    setTestResult(null);
    try {
      await orgAPI.testSmtp(org.id);
      setTestResult({ ok: true, message: "测试邮件发送成功，请检查收件箱" });
      toast.success("测试邮件已发送");
    } catch (error: any) {
      setTestResult({ ok: false, message: error?.message || "SMTP 连接失败" });
      toast.error(error?.message || "SMTP 连接失败");
    } finally {
      setTestingSmtp(false);
    }
  };

  const startTwoFaSetup = async () => {
    try {
      const res = await authAPI.twoFaSetup();
      setTwoFaSecret(res.secret);
      setTwoFaStep("setup");
      setTwoFaCode("");
    } catch (error: any) {
      toast.error(error?.message || "开启 2FA 失败");
    }
  };

  const confirmTwoFa = async () => {
    try {
      const res = await authAPI.twoFaVerify(twoFaCode.trim());
      setTwoFaEnabled(res.enabled);
      setTwoFaStep("idle");
      setTwoFaSecret("");
      setTwoFaCode("");
      toast.success("2FA 已启用");
    } catch (error: any) {
      toast.error(error?.message || "验证码错误");
    }
  };

  const startTwoFaDisable = () => {
    setTwoFaStep("disable");
    setTwoFaCode("");
  };

  const confirmTwoFaDisable = async () => {
    try {
      const res = await authAPI.twoFaDisable(twoFaCode.trim());
      setTwoFaEnabled(res.enabled);
      setTwoFaStep("idle");
      setTwoFaCode("");
      toast.success("2FA 已关闭");
    } catch (error: any) {
      toast.error(error?.message || "验证码错误");
    }
  };

  const handleExport = async () => {
    if (!org) return;
    setExporting(true);
    try {
      const data = await orgAPI.exportData(org.id);
      const blob = new Blob([JSON.stringify(data, null, 2)], {
        type: "application/json",
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${org.name || "org"}-export-${new Date().toISOString().slice(0, 10)}.json`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
      toast.success("数据已导出");
    } catch (error: any) {
      toast.error(error?.message || "导出失败");
    } finally {
      setExporting(false);
    }
  };

  const handleImport = async (file: File) => {
    if (!org) return;
    try {
      const text = await file.text();
      const data = JSON.parse(text);
      const res = await orgAPI.importData(org.id, data, importOverwrite);
      const s = res.stats || {};
      toast.success(
        `导入完成：项目 ${s.projects ?? 0} · 任务 ${s.tasks ?? 0} · 文档 ${s.documents ?? 0} · 会话 ${s.conversations ?? 0} · 成员 ${s.members ?? 0}${s.updated ? ` · 更新 ${s.updated}` : ""}${s.skipped ? ` · 跳过 ${s.skipped}` : ""}`,
      );
    } catch (error: any) {
      toast.error(error?.message || "导入失败，请检查文件格式");
    }
  };

  const importInputRef = useRef<HTMLInputElement>(null);
  const [importOverwrite, setImportOverwrite] = useState(false);

  const handleTestIntegration = async (integration: string) => {
    if (!org) return;
    setIntegrationTesting(integration);
    setIntegrationResult((prev) => ({
      ...prev,
      [integration]: { ok: false, message: "测试中..." },
    }));
    try {
      const res = await orgAPI.testIntegration(org.id, integration);
      setIntegrationResult((prev) => ({
        ...prev,
        [integration]: { ok: res.success, message: res.message },
      }));
    } catch (error: any) {
      setIntegrationResult((prev) => ({
        ...prev,
        [integration]: { ok: false, message: error?.message || "连接失败" },
      }));
    } finally {
      setIntegrationTesting(null);
    }
  };

  return (
    <div className="flex h-screen w-full overflow-hidden bg-background">
      <Sidebar />
      <div className="flex flex-1 flex-col min-w-0">
        <TopBar />
        <div className="flex-1 overflow-y-auto">
          {/* Header */}
          <div className="border-b border-border px-8 pt-8 pb-6">
            <div className="text-[10.5px] font-semibold uppercase tracking-[0.14em] text-gold">
              Settings
            </div>
            <h1 className="mt-1 font-display text-[32px] leading-none tracking-tight">设置中心</h1>
            <p className="mt-2 text-[14px] text-muted-foreground">
              管理系统配置、个人偏好与企业设置
            </p>
          </div>

          <div className="flex">
            {/* Settings Nav */}
            <aside className="w-[220px] shrink-0 border-r border-border bg-surface-2/30 px-4 py-6">
              <nav className="space-y-0.5">
                {sections.map((section) => {
                  const Icon = section.icon;
                  const active = activeSection === section.id;
                  return (
                    <button
                      key={section.id}
                      onClick={() => setActiveSection(resolveSettingsSection(section.id, isAdmin))}
                      className={cn(
                        "w-full flex items-center gap-2.5 rounded-lg px-3 py-2 text-left transition",
                        active
                          ? "bg-accent text-accent-foreground"
                          : "text-muted-foreground hover:bg-surface-2 hover:text-foreground",
                      )}
                    >
                      <Icon className="h-4 w-4" />
                      <span className="text-[13px]">{section.label}</span>
                    </button>
                  );
                })}
              </nav>
            </aside>

            {/* Content */}
            <div className="flex-1 px-8 py-6">
              {activeSection === "profile" && (
                <SettingsSection title="个人资料" subtitle="管理你的个人信息">
                  <div className="space-y-4">
                    <FormField label="姓名" value={profileName} onChange={setProfileName} />
                    <FormField
                      label="邮箱"
                      defaultValue={user?.email || ""}
                      type="email"
                      disabled
                    />
                    <FormField label="职位" value={profilePosition} onChange={setProfilePosition} />
                    <FormField
                      label="手机号"
                      value={profilePhone}
                      onChange={setProfilePhone}
                      placeholder="+86 138 0000 0000"
                    />
                  </div>
                </SettingsSection>
              )}

              {activeSection === "organization" && (
                <SettingsSection title="企业配置" subtitle="管理企业基本信息">
                  <div className="space-y-4">
                    <FormField label="企业名称" value={orgName} onChange={setOrgName} />
                    <FormField label="企业 Slug" defaultValue={org?.slug || ""} disabled />
                    <FormField
                      label="描述"
                      value={orgDescription}
                      onChange={setOrgDescription}
                      type="textarea"
                    />
                    <div className="grid grid-cols-2 gap-4">
                      <FormField label="套餐" defaultValue={org?.plan || "free"} disabled />
                      <FormField
                        label="成员上限"
                        defaultValue={String(org?.max_users || 0)}
                        disabled
                      />
                    </div>
                  </div>
                </SettingsSection>
              )}

              {activeSection === "api" && (
                <SettingsSection title="AI 执行" subtitle="选择内容可以在哪里由 AI 处理">
                  <div className="mb-5 flex items-center justify-between gap-4 rounded-lg border border-border bg-surface-2/45 px-4 py-3">
                    <div className="min-w-0">
                      <div className="text-[11px] font-medium uppercase tracking-[0.08em] text-muted-foreground">
                        当前执行状态
                      </div>
                      <div
                        className={cn(
                          "mt-1 text-[13px] font-medium",
                          aiCapability?.executable
                            ? "text-success"
                            : aiCapabilityStatus === "unavailable"
                              ? "text-destructive"
                              : "text-foreground",
                        )}
                      >
                        {aiCapabilityStatus === "loading"
                          ? "正在检测 AI 服务…"
                          : aiCapability
                            ? presentAICapability(aiCapability).label
                            : "尚未取得 AI 执行状态"}
                      </div>
                      {aiCapability && (
                        <div className="mt-0.5 text-[10.5px] text-muted-foreground">
                          模式：{aiCapability.mode} · 检测结果：{aiCapability.reason}
                        </div>
                      )}
                    </div>
                    <button
                      type="button"
                      onClick={() => void refreshAICapability()}
                      disabled={aiCapabilityStatus === "loading"}
                      className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg border border-border bg-card px-3 text-[11px] font-medium text-foreground transition hover:bg-muted disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      <RefreshCw
                        className={cn(
                          "h-3.5 w-3.5",
                          aiCapabilityStatus === "loading" && "animate-spin",
                        )}
                      />
                      重新检测
                    </button>
                  </div>

                  <div className="divide-y divide-border overflow-hidden rounded-lg border border-border">
                    {AI_EXECUTION_MODES.map((mode) => {
                      const unavailable =
                        mode.value === "mdos_cloud" && cloudAIRequiresSubscription;
                      return (
                        <label
                          key={mode.value}
                          className={cn(
                            "flex cursor-pointer gap-3 px-4 py-3 transition hover:bg-surface-2/60",
                            aiMode === mode.value && "bg-gold/5",
                            unavailable && "cursor-not-allowed opacity-55",
                          )}
                        >
                          <input
                            type="radio"
                            name="ai-execution-mode"
                            value={mode.value}
                            checked={aiMode === mode.value}
                            onChange={() => selectAIMode(mode.value)}
                            disabled={unavailable}
                            className="mt-0.5 h-4 w-4 accent-[var(--color-gold)]"
                          />
                          <span className="min-w-0">
                            <span className="block text-[12.5px] font-medium text-foreground">
                              {mode.label}
                            </span>
                            <span className="mt-0.5 block text-[10.5px] leading-relaxed text-muted-foreground">
                              {unavailable
                                ? "需要登录 MDOS 并验证有效的 AI 套餐后才能使用。"
                                : mode.detail}
                            </span>
                          </span>
                        </label>
                      );
                    })}
                  </div>

                  {cloudAIRequiresSubscription && (
                    <div className="mt-4 border-l-2 border-warning px-3 py-1 text-[11px] leading-relaxed text-muted-foreground">
                      本地工作区不会读取本机环境变量冒充 MDOS 套餐。云端 AI 需要先登录并验证订阅。
                    </div>
                  )}

                  {aiMode === "mdos_cloud" && !cloudAIRequiresSubscription && (
                    <div className="mt-4 border-l-2 border-gold px-3 py-1 text-[11px] leading-relaxed text-muted-foreground">
                      MDOS 云端 AI 由服务端网关统一执行，不需要也不会在这里收集第三方 API 密钥。
                    </div>
                  )}

                  {aiMode === "local" && (
                    <div className="mt-5 space-y-4 border-t border-border pt-5">
                      <FormField
                        label="本地模型地址"
                        value={localAIBaseUrl}
                        onChange={setLocalAIBaseUrl}
                        placeholder="http://127.0.0.1:11434/v1"
                      />
                      <FormField
                        label="本地模型名称"
                        value={localAIModel}
                        onChange={setLocalAIModel}
                        placeholder="例如 qwen3:8b"
                      />
                      <FormField
                        label="本地模型密钥（可选）"
                        value={localAIKey}
                        onChange={setLocalAIKey}
                        placeholder={
                          localAIKeyConfigured ? "已配置；留空保持不变" : "仅在本地服务要求时填写"
                        }
                        type="password"
                      />
                      <p className="text-[10.5px] leading-relaxed text-muted-foreground">
                        只接受回环或私有网络地址；保存时由服务端再次校验。
                      </p>
                    </div>
                  )}

                  {aiMode === "disabled" && (
                    <div className="mt-4 border-l-2 border-border px-3 py-1 text-[11px] leading-relaxed text-muted-foreground">
                      保存后，依赖 AI 的分类、摘要、问答与工作流会明确停止，而不是静默改用其他服务。
                    </div>
                  )}

                  {aiMode !== "disabled" && (
                    <div className="mt-5 border-l-2 border-gold px-3 py-1 text-[11px] leading-relaxed text-muted-foreground">
                      AI 只会生成带原文证据的候选记忆；确认、删除和最终判断始终由你完成。
                    </div>
                  )}
                </SettingsSection>
              )}

              {activeSection === "notifications" && (
                <SettingsSection title="通知偏好" subtitle="管理通知设置">
                  <div className="space-y-3">
                    <ToggleRow
                      label="邮件通知"
                      description="接收重要事件的邮件通知"
                      checked={notifications.email}
                      onChange={(v) => setNotifications((s) => ({ ...s, email: v }))}
                    />
                    <ToggleRow
                      label="AI 洞察推送"
                      description="每日 AI 洞察摘要"
                      checked={notifications.ai}
                      onChange={(v) => setNotifications((s) => ({ ...s, ai: v }))}
                    />
                    <ToggleRow
                      label="文档评论"
                      description="文档被评论时通知"
                      checked={notifications.comments}
                      onChange={(v) => setNotifications((s) => ({ ...s, comments: v }))}
                    />
                    <ToggleRow
                      label="任务提醒"
                      description="任务到期提醒"
                      checked={notifications.tasks}
                      onChange={(v) => setNotifications((s) => ({ ...s, tasks: v }))}
                    />
                    <ToggleRow
                      label="系统更新"
                      description="系统更新通知"
                      checked={notifications.updates}
                      onChange={(v) => setNotifications((s) => ({ ...s, updates: v }))}
                    />
                  </div>
                </SettingsSection>
              )}

              {activeSection === "email" && (
                <SettingsSection title="邮件服务" subtitle="配置 SMTP 与每日经营洞察推送">
                  <div className="space-y-4">
                    <div className="rounded-lg border border-gold/20 bg-gold/5 p-3">
                      <p className="text-[12px] text-gold">
                        💡 配置企业 SMTP
                        服务器后，系统可通过邮件发送每日经营洞察。未配置时洞察仅以站内通知呈现。
                      </p>
                    </div>
                    <div className="grid grid-cols-2 gap-4">
                      <FormField
                        label="SMTP 服务器"
                        value={smtpHost}
                        onChange={setSmtpHost}
                        placeholder="smtp.example.com"
                      />
                      <div>
                        <label className="mb-1.5 block text-[13px] font-medium text-foreground">
                          SMTP 端口
                        </label>
                        <input
                          type="number"
                          value={smtpPort}
                          onChange={(e) => setSmtpPort(Number(e.target.value))}
                          className="h-10 w-full rounded-lg border border-border bg-surface px-3 text-[13px] outline-none focus:border-ring focus:ring-2 focus:ring-ring/20"
                        />
                      </div>
                    </div>
                    <FormField
                      label="用户名"
                      value={smtpUser}
                      onChange={setSmtpUser}
                      placeholder="发件账号"
                    />
                    <FormField
                      label="密码"
                      value={smtpPassword}
                      onChange={setSmtpPassword}
                      placeholder="••••••••"
                      type="password"
                    />
                    <FormField
                      label="发件地址"
                      value={smtpFrom}
                      onChange={setSmtpFrom}
                      placeholder="no-reply@example.com"
                    />
                    <div className="grid grid-cols-2 gap-4">
                      <ToggleRow
                        label="使用 TLS"
                        description="启用 STARTTLS 加密"
                        checked={smtpTls}
                        onChange={setSmtpTls}
                      />
                      <div>
                        <label className="mb-1.5 block text-[13px] font-medium text-foreground">
                          每日洞察发送时间（时）
                        </label>
                        <input
                          type="number"
                          min={0}
                          max={23}
                          value={digestHour}
                          onChange={(e) => setDigestHour(Number(e.target.value))}
                          className="h-10 w-full rounded-lg border border-border bg-surface px-3 text-[13px] outline-none focus:border-ring focus:ring-2 focus:ring-ring/20"
                        />
                      </div>
                    </div>
                    <ToggleRow
                      label="启用每日经营洞察"
                      description="每天定时向管理员邮箱发送经营洞察摘要"
                      checked={digestEnabled}
                      onChange={setDigestEnabled}
                    />
                    <div className="border-t border-border pt-4">
                      <button
                        onClick={handleTestSmtp}
                        disabled={testingSmtp || !smtpHost}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-surface-2 px-4 py-2 text-[13px] font-medium text-foreground transition hover:bg-surface disabled:opacity-50"
                      >
                        <Send className="h-4 w-4" />
                        {testingSmtp ? "发送中..." : "发送测试邮件"}
                      </button>
                      {testResult && (
                        <p
                          className={cn(
                            "mt-2 text-[12px]",
                            testResult.ok ? "text-success" : "text-danger",
                          )}
                        >
                          {testResult.message}
                        </p>
                      )}
                    </div>
                  </div>
                </SettingsSection>
              )}

              {activeSection === "security" && (
                <SettingsSection title="安全设置" subtitle="管理账户安全">
                  <div className="space-y-4">
                    <FormField
                      label="当前密码"
                      value={currentPassword}
                      onChange={setCurrentPassword}
                      type="password"
                      placeholder="••••••••"
                    />
                    <FormField
                      label="新密码"
                      value={newPassword}
                      onChange={setNewPassword}
                      type="password"
                      placeholder="••••••••"
                    />
                    <FormField
                      label="确认新密码"
                      value={confirmPassword}
                      onChange={setConfirmPassword}
                      type="password"
                      placeholder="••••••••"
                    />
                    <div className="rounded-lg border border-border bg-surface-2/40 p-4">
                      <h4 className="text-[13px] font-medium text-foreground">双因素认证</h4>
                      <p className="mt-1 text-[12px] text-muted-foreground">
                        {twoFaEnabled
                          ? "已启用，登录时需要输入 6 位动态验证码"
                          : "启用 2FA 以增强账户安全性（需 TOTP 验证器，如 Google Authenticator）"}
                      </p>

                      {twoFaStep === "setup" && (
                        <div className="mt-3 space-y-3 rounded-lg border border-border bg-card p-4">
                          <p className="text-[12px] text-muted-foreground">
                            请在验证器 App 中手动输入以下密钥，妥善保管。
                          </p>
                          <p className="font-mono text-[12px] text-foreground break-all">
                            {twoFaSecret}
                          </p>
                          <div className="flex gap-2">
                            <input
                              type="text"
                              inputMode="numeric"
                              value={twoFaCode}
                              onChange={(e) => setTwoFaCode(e.target.value)}
                              placeholder="输入验证码确认"
                              className="h-9 flex-1 rounded-lg border border-border bg-surface px-2.5 text-[12.5px] outline-none focus:border-primary"
                            />
                            <button
                              onClick={confirmTwoFa}
                              disabled={twoFaCode.length < 6}
                              className="rounded-lg bg-primary px-3 text-[12px] font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
                            >
                              确认
                            </button>
                            <button
                              onClick={() => setTwoFaStep("idle")}
                              className="rounded-lg border border-border px-3 text-[12px] text-muted-foreground hover:bg-surface-2"
                            >
                              取消
                            </button>
                          </div>
                        </div>
                      )}

                      {twoFaStep === "disable" && (
                        <div className="mt-3 space-y-2 rounded-lg border border-border bg-card p-4">
                          <p className="text-[12px] text-muted-foreground">
                            输入当前验证码以关闭 2FA：
                          </p>
                          <div className="flex gap-2">
                            <input
                              type="text"
                              inputMode="numeric"
                              value={twoFaCode}
                              onChange={(e) => setTwoFaCode(e.target.value)}
                              placeholder="6 位验证码"
                              className="h-9 flex-1 rounded-lg border border-border bg-surface px-2.5 text-[12.5px] outline-none focus:border-primary"
                            />
                            <button
                              onClick={confirmTwoFaDisable}
                              disabled={twoFaCode.length < 6}
                              className="rounded-lg bg-danger px-3 text-[12px] font-medium text-white hover:opacity-90 disabled:opacity-50"
                            >
                              关闭
                            </button>
                            <button
                              onClick={() => setTwoFaStep("idle")}
                              className="rounded-lg border border-border px-3 text-[12px] text-muted-foreground hover:bg-surface-2"
                            >
                              取消
                            </button>
                          </div>
                        </div>
                      )}

                      {twoFaStep === "idle" && (
                        <button
                          onClick={twoFaEnabled ? startTwoFaDisable : startTwoFaSetup}
                          className={cn(
                            "mt-3 rounded-lg px-3 py-1.5 text-[12px] font-medium transition",
                            twoFaEnabled
                              ? "border border-danger bg-danger/10 text-danger hover:bg-danger/20"
                              : "bg-primary text-primary-foreground hover:opacity-90",
                          )}
                        >
                          {twoFaEnabled ? "关闭 2FA" : "启用 2FA"}
                        </button>
                      )}
                    </div>
                  </div>
                </SettingsSection>
              )}

              {activeSection === "appearance" && (
                <SettingsSection title="外观主题" subtitle="自定义界面外观">
                  <div className="space-y-4">
                    <div>
                      <label className="mb-2 block text-[13px] font-medium text-foreground">
                        主题模式
                      </label>
                      <div className="grid grid-cols-3 gap-3">
                        <ThemeOption
                          label="浅色"
                          active={themeMode === "light"}
                          onClick={() => setThemeMode("light")}
                        />
                        <ThemeOption
                          label="深色"
                          active={themeMode === "dark"}
                          onClick={() => setThemeMode("dark")}
                        />
                        <ThemeOption
                          label="跟随系统"
                          active={themeMode === "system"}
                          onClick={() => setThemeMode("system")}
                        />
                      </div>
                    </div>
                    <div>
                      <label className="mb-2 block text-[13px] font-medium text-foreground">
                        强调色
                      </label>
                      <div className="flex gap-2">
                        {[
                          "bg-gold",
                          "bg-chart-1",
                          "bg-chart-2",
                          "bg-chart-3",
                          "bg-chart-4",
                          "bg-chart-5",
                        ].map((color) => (
                          <button
                            key={color}
                            onClick={() => setAccentColor(color)}
                            className={cn(
                              "h-8 w-8 rounded-lg border-2 border-transparent hover:border-foreground",
                              color,
                              accentColor === color && "border-foreground",
                            )}
                          />
                        ))}
                      </div>
                    </div>
                  </div>
                </SettingsSection>
              )}

              {activeSection === "integrations" && (
                <SettingsSection
                  title="集成服务"
                  subtitle="管理只读连续信息源；企业管理员还可以配置通知 Webhook"
                >
                  <div className="space-y-6">
                    {org && capabilities.local_macos_continuity?.enabled === true && (
                      <LocalMacSourcePanel orgId={org.id} enabled />
                    )}
                    {org && capabilities.microsoft_continuity_oauth?.enabled === true && (
                      <ContinuityConnectionPanel orgId={org.id} />
                    )}
                    {isAdmin && (
                      <div className="space-y-3 border-t border-border pt-5">
                        <div>
                          <h3 className="text-[13px] font-semibold text-foreground">
                            通知 Webhook
                          </h3>
                          <p className="mt-1 text-[11px] text-muted-foreground">
                            仅企业管理员可配置；与只读邮件、日历连接相互独立。
                          </p>
                        </div>
                        <IntegrationConfigRow
                          name="Slack"
                          description="团队消息通知（Incoming Webhook URL）"
                          value={webhooks.slack}
                          onChange={(v) => setWebhooks((w) => ({ ...w, slack: v }))}
                          placeholder="https://hooks.slack.com/services/..."
                          connected={Boolean(webhooks.slack)}
                          testing={integrationTesting === "slack"}
                          result={integrationResult.slack}
                          onTest={() => handleTestIntegration("slack")}
                        />
                        <IntegrationConfigRow
                          name="飞书"
                          description="文档同步与通知（自定义机器人 Webhook）"
                          value={webhooks.feishu}
                          onChange={(v) => setWebhooks((w) => ({ ...w, feishu: v }))}
                          placeholder="https://open.feishu.cn/open-apis/bot/v2/hook/..."
                          connected={Boolean(webhooks.feishu)}
                          testing={integrationTesting === "feishu"}
                          result={integrationResult.feishu}
                          onTest={() => handleTestIntegration("feishu")}
                        />
                        <IntegrationConfigRow
                          name="GitHub"
                          description="代码仓库集成（Personal Access Token）"
                          value={webhooks.github}
                          onChange={(v) => setWebhooks((w) => ({ ...w, github: v }))}
                          placeholder="ghp_..."
                          type="password"
                          connected={Boolean(webhooks.github)}
                        />
                        <IntegrationConfigRow
                          name="Notion"
                          description="知识库同步（Webhook URL）"
                          value={webhooks.notion}
                          onChange={(v) => setWebhooks((w) => ({ ...w, notion: v }))}
                          placeholder="https://example.com/notion-webhook"
                          connected={Boolean(webhooks.notion)}
                          testing={integrationTesting === "notion"}
                          result={integrationResult.notion}
                          onTest={() => handleTestIntegration("notion")}
                        />
                        <div className="rounded-lg border border-gold/20 bg-gold/5 p-3">
                          <p className="text-[12px] text-gold">
                            💡 保存更改后可点击「测试连接」验证 Webhook 是否可用。GitHub 使用
                            token，点击保存即可生效。
                          </p>
                        </div>
                      </div>
                    )}
                  </div>
                </SettingsSection>
              )}

              {activeSection === "data" && (
                <SettingsSection title="数据管理" subtitle="管理企业数据">
                  <div className="space-y-4">
                    <div className="rounded-lg border border-border bg-surface-2/40 p-4">
                      <h4 className="text-[13px] font-medium text-foreground">当前套餐</h4>
                      <div className="mt-2 text-[12px] text-muted-foreground">
                        {currentPlan
                          ? `${currentPlan.name} · ¥${currentPlan.price_monthly}/月`
                          : org?.plan || "-"}
                      </div>
                    </div>
                    <div className="rounded-lg border border-border bg-surface-2/40 p-4">
                      <h4 className="text-[13px] font-medium text-foreground">存储空间</h4>
                      <div className="mt-2">
                        <div className="flex items-center justify-between text-[12px] text-muted-foreground">
                          <span>已使用</span>
                          <span className="tabular-nums">
                            {billingUsage?.storage_used_mb || 0} MB /{" "}
                            {billingUsage?.storage_limit_mb || org?.max_storage_mb || 1024} MB
                          </span>
                        </div>
                        <div className="mt-2 h-2 w-full overflow-hidden rounded-full bg-muted">
                          <div
                            className="h-full rounded-full bg-[image:var(--gradient-gold)]"
                            style={{
                              width: `${billingUsage && billingUsage.storage_limit_mb ? Math.min(100, (billingUsage.storage_used_mb / billingUsage.storage_limit_mb) * 100) : 0}%`,
                            }}
                          />
                        </div>
                      </div>
                    </div>
                    <div className="rounded-lg border border-border bg-surface-2/40 p-4">
                      <h4 className="text-[13px] font-medium text-foreground">AI 调用额度</h4>
                      <div className="mt-2 text-[12px] text-muted-foreground">
                        本月已用{" "}
                        <span className="tabular-nums text-foreground">
                          {billingUsage?.ai_calls_used || 0}
                        </span>{" "}
                        /{" "}
                        {billingUsage?.ai_call_limit_monthly ||
                          currentPlan?.ai_call_limit_monthly ||
                          org?.ai_credits_monthly ||
                          10000}{" "}
                        次
                      </div>
                    </div>
                    <div className="rounded-lg border border-border bg-surface-2/40 p-4">
                      <h4 className="text-[13px] font-medium text-foreground">用量概览</h4>
                      <div className="mt-2 text-[12px] text-muted-foreground space-y-1">
                        <div>
                          文档：
                          <span className="tabular-nums text-foreground">
                            {billingUsage?.documents_used || 0}
                          </span>{" "}
                          / {billingUsage?.document_limit || currentPlan?.document_limit || "-"}
                        </div>
                        <div>
                          成员：
                          <span className="tabular-nums text-foreground">
                            {billingUsage?.members_used || 0}
                          </span>{" "}
                          / {billingUsage?.member_limit || currentPlan?.user_limit || "-"}
                        </div>
                      </div>
                    </div>
                    <div className="rounded-lg border border-danger/20 bg-danger/5 p-4">
                      <h4 className="text-[13px] font-medium text-danger">数据导出 / 导入</h4>
                      <p className="mt-1 text-[12px] text-muted-foreground">
                        将全部企业数据导出为 JSON 文件，或将导出的文件重新导入（用于备份迁移）
                      </p>
                      <div className="mt-3 flex items-center gap-2">
                        <button
                          onClick={handleExport}
                          disabled={exporting}
                          className="rounded-lg border border-danger bg-danger/10 px-3 py-1.5 text-[12px] font-medium text-danger hover:bg-danger/20 disabled:opacity-50"
                        >
                          {exporting ? "导出中..." : "导出所有数据"}
                        </button>
                        <button
                          onClick={() => importInputRef.current?.click()}
                          className="rounded-lg border border-border bg-surface px-3 py-1.5 text-[12px] font-medium text-foreground hover:bg-surface-2"
                        >
                          导入数据
                        </button>
                        <input
                          ref={importInputRef}
                          type="file"
                          accept="application/json,.json"
                          className="hidden"
                          onChange={(e) => {
                            const f = e.target.files?.[0];
                            if (f) handleImport(f);
                            e.target.value = "";
                          }}
                        />
                        <label className="inline-flex cursor-pointer items-center gap-1.5 text-[11.5px] text-muted-foreground">
                          <input
                            type="checkbox"
                            checked={importOverwrite}
                            onChange={(e) => setImportOverwrite(e.target.checked)}
                            className="h-3.5 w-3.5 accent-[var(--color-gold)]"
                          />
                          覆盖已存在数据
                        </label>
                      </div>
                    </div>
                  </div>
                </SettingsSection>
              )}

              {/* Save Button */}
              {(activeSection !== "integrations" || isAdmin) && (
                <div className="mt-6 flex justify-end">
                  <button
                    onClick={handleSave}
                    disabled={saving}
                    className={cn(
                      "inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-[13px] font-medium transition",
                      saving && "opacity-50 cursor-not-allowed",
                      saved
                        ? "bg-success text-white"
                        : "bg-primary text-primary-foreground hover:opacity-90",
                    )}
                  >
                    {saved ? <Check className="h-4 w-4" /> : <Save className="h-4 w-4" />}
                    {saving ? "保存中..." : saved ? "已保存" : "保存更改"}
                  </button>
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

function SettingsSection({
  title,
  subtitle,
  children,
}: {
  title: string;
  subtitle: string;
  children: React.ReactNode;
}) {
  return (
    <div>
      <div className="mb-6">
        <h2 className="text-[20px] font-semibold text-foreground">{title}</h2>
        <p className="mt-1 text-[13px] text-muted-foreground">{subtitle}</p>
      </div>
      <div className="rounded-xl border border-border bg-card p-6 shadow-card">{children}</div>
    </div>
  );
}

function FormField({
  label,
  defaultValue,
  value,
  onChange,
  placeholder,
  type = "text",
  disabled,
}: {
  label: string;
  defaultValue?: string;
  value?: string;
  onChange?: (value: string) => void;
  placeholder?: string;
  type?: string;
  disabled?: boolean;
}) {
  return (
    <div>
      <label className="mb-1.5 block text-[13px] font-medium text-foreground">{label}</label>
      {type === "textarea" ? (
        <textarea
          defaultValue={defaultValue}
          value={value}
          onChange={(e) => onChange?.(e.target.value)}
          placeholder={placeholder}
          disabled={disabled}
          rows={3}
          className="w-full rounded-lg border border-border bg-surface px-3 py-2 text-[13px] outline-none focus:border-ring focus:ring-2 focus:ring-ring/20 disabled:opacity-50"
        />
      ) : (
        <input
          type={type}
          defaultValue={defaultValue}
          value={value}
          onChange={(e) => onChange?.(e.target.value)}
          placeholder={placeholder}
          disabled={disabled}
          className="h-10 w-full rounded-lg border border-border bg-surface px-3 text-[13px] outline-none focus:border-ring focus:ring-2 focus:ring-ring/20 disabled:opacity-50"
        />
      )}
    </div>
  );
}

function ToggleRow({
  label,
  description,
  checked,
  onChange,
}: {
  label: string;
  description: string;
  checked: boolean;
  onChange: (value: boolean) => void;
}) {
  return (
    <div className="flex items-center justify-between rounded-lg border border-border bg-surface-2/40 p-3">
      <div>
        <div className="text-[13px] font-medium text-foreground">{label}</div>
        <div className="text-[11.5px] text-muted-foreground">{description}</div>
      </div>
      <button
        onClick={() => onChange(!checked)}
        className={cn(
          "relative h-5 w-9 rounded-full transition",
          checked ? "bg-primary" : "bg-muted",
        )}
      >
        <span
          className={cn(
            "absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition",
            checked ? "left-4.5" : "left-0.5",
          )}
        />
      </button>
    </div>
  );
}

function ThemeOption({
  label,
  active,
  onClick,
}: {
  label: string;
  active?: boolean;
  onClick?: () => void;
}) {
  return (
    <button
      onClick={onClick}
      className={cn(
        "rounded-lg border-2 p-3 text-center transition",
        active
          ? "border-primary bg-primary/5"
          : "border-border bg-surface-2/40 hover:border-border-strong",
      )}
    >
      <div
        className={cn("mx-auto h-12 w-full rounded-md", active ? "bg-background" : "bg-muted")}
      />
      <div className="mt-2 text-[12px] font-medium">{label}</div>
    </button>
  );
}

function IntegrationConfigRow({
  name,
  description,
  value,
  onChange,
  placeholder,
  type = "text",
  connected,
  testing,
  result,
  onTest,
}: {
  name: string;
  description: string;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  type?: string;
  connected?: boolean;
  testing?: boolean;
  result?: { ok: boolean; message: string };
  onTest?: () => void;
}) {
  return (
    <div className="rounded-lg border border-border bg-surface-2/40 p-3">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-surface">
            <Globe className="h-4 w-4 text-muted-foreground" />
          </div>
          <div>
            <div className="flex items-center gap-2 text-[13px] font-medium text-foreground">
              {name}
              {connected ? (
                <span className="rounded-full bg-success/10 px-2 py-0.5 text-[10px] font-medium text-success">
                  已配置
                </span>
              ) : (
                <span className="rounded-full bg-muted px-2 py-0.5 text-[10px] text-muted-foreground">
                  未配置
                </span>
              )}
            </div>
            <div className="text-[11.5px] text-muted-foreground">{description}</div>
          </div>
        </div>
        {onTest && (
          <button
            onClick={onTest}
            disabled={testing || !connected}
            className="shrink-0 rounded-lg border border-border bg-surface px-3 py-1.5 text-[12px] font-medium text-foreground transition hover:bg-surface-2 disabled:opacity-50"
          >
            {testing ? "测试中..." : "测试连接"}
          </button>
        )}
      </div>
      <input
        type={type}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        className="mt-2.5 h-9 w-full rounded-lg border border-border bg-surface px-2.5 font-mono text-[12px] outline-none focus:border-primary"
      />
      {result && (
        <p className={cn("mt-1.5 text-[11.5px]", result.ok ? "text-success" : "text-danger")}>
          {result.message}
        </p>
      )}
    </div>
  );
}
