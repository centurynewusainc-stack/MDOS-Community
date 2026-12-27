import { createFileRoute } from "@tanstack/react-router";
import { useState, useEffect } from "react";
import { Sidebar } from "@/components/os/Sidebar";
import { TopBar } from "@/components/os/TopBar";
import { useAuth } from "@/lib/auth/AuthProvider";
import { executionAPI, type ExecutionTask, type AuditLog } from "@/lib/api/client";
import { toast } from "sonner";
import {
  Rocket,
  Plus,
  CheckCircle2,
  XCircle,
  Clock,
  Send,
  FileText,
  Shield,
  Loader2,
  ChevronDown,
  ChevronUp,
  AlertTriangle,
  Mail,
  Calendar,
  MessageSquare,
  ClipboardList,
  History,
} from "lucide-react";

export const Route = createFileRoute("/executions")({
  component: ExecutionsPage,
  head: () => ({
    meta: [
      { title: "执行中心 · MDOS" },
      {
        name: "description",
        content: "行动执行闭环：草稿→审批→发送→完成，全程审计追踪。",
      },
    ],
  }),
});

const statusMeta: Record<string, { label: string; color: string; icon: any }> = {
  draft: { label: "草稿", color: "muted-foreground", icon: FileText },
  approved: { label: "已审批", color: "warning", icon: Shield },
  sent: { label: "已发送", color: "chart-1", icon: Send },
  completed: { label: "已完成", color: "success", icon: CheckCircle2 },
  failed: { label: "失败", color: "danger", icon: XCircle },
};

const draftTypeMeta: Record<string, { label: string; icon: any }> = {
  email: { label: "邮件", icon: Mail },
  calendar_event: { label: "日历事件", icon: Calendar },
  chat_message: { label: "聊天消息", icon: MessageSquare },
  task: { label: "任务", icon: ClipboardList },
  reply: { label: "邮件回复", icon: Mail },
};

function ExecutionsPage() {
  const { user, org, loading: authLoading } = useAuth();
  const [tasks, setTasks] = useState<ExecutionTask[]>([]);
  const [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState<ExecutionTask | null>(null);
  const [auditLogs, setAuditLogs] = useState<AuditLog[]>([]);
  const [filter, setFilter] = useState<string>("");

  useEffect(() => {
    if (!org) return;
    loadTasks();
  }, [org, filter]);

  async function loadTasks() {
    if (!org) return;
    setLoading(true);
    try {
      const res = await executionAPI.listTasks(org.id, { status: filter || undefined });
      setTasks(res.items);
    } catch (err) {
      console.error("Failed to load executions:", err);
    } finally {
      setLoading(false);
    }
  }

  async function loadDetail(task: ExecutionTask) {
    if (!org) return;
    setSelected(task);
    try {
      const res = await executionAPI.getTask(task.id, org.id);
      setAuditLogs(res.audit_logs || []);
    } catch (err) {
      console.error("Failed to load detail:", err);
    }
  }

  async function handleApprove(taskId: string) {
    if (!org) return;
    try {
      await executionAPI.approveTask(taskId);
      toast.success("审批通过");
      loadTasks();
      if (selected?.id === taskId)
        loadDetail({ ...selected, draft_status: "approved", status: "approved" } as any);
    } catch (err: any) {
      toast.error(err.message || "审批失败");
    }
  }

  async function handleSend(taskId: string) {
    if (!org) return;
    try {
      await executionAPI.sendTask(taskId);
      toast.success("发送成功");
      loadTasks();
    } catch (err: any) {
      toast.error(err.message || "发送失败");
    }
  }

  async function handleComplete(taskId: string) {
    if (!org) return;
    try {
      await executionAPI.completeTask(taskId, { result: "任务完成" });
      toast.success("任务已完成");
      loadTasks();
    } catch (err: any) {
      toast.error(err.message || "完成失败");
    }
  }

  if (authLoading || loading) {
    return (
      <div className="flex h-screen items-center justify-center bg-background">
        <Loader2 className="h-6 w-6 animate-spin text-gold" />
      </div>
    );
  }

  if (!user || !org) return null;

  return (
    <div className="flex h-screen w-full overflow-hidden bg-background">
      <Sidebar />
      <div className="flex flex-1 flex-col min-w-0">
        <TopBar />
        <div className="flex flex-1 min-h-0">
          {/* Left: Task List */}
          <div className="flex flex-col w-[400px] border-r border-border bg-card">
            <div className="shrink-0 border-b border-border px-4 py-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Rocket className="h-4 w-4 text-gold" />
                  <span className="text-[14px] font-semibold text-foreground">执行中心</span>
                  <span className="rounded-full bg-surface px-2 py-0.5 text-[10px] text-muted-foreground">
                    {tasks.length}
                  </span>
                </div>
              </div>

              {/* Filter */}
              <div className="mt-2 flex gap-1">
                {["", "draft", "approved", "sent", "completed"].map((s) => (
                  <button
                    key={s}
                    onClick={() => setFilter(s)}
                    className={`rounded-full px-2.5 py-0.5 text-[10.5px] transition ${
                      filter === s
                        ? "bg-gold/10 text-gold border border-gold/30"
                        : "bg-surface text-muted-foreground border border-border hover:text-foreground"
                    }`}
                  >
                    {s ? statusMeta[s]?.label || s : "全部"}
                  </button>
                ))}
              </div>
            </div>

            {/* Tasks */}
            <div className="flex-1 overflow-y-auto">
              {tasks.length === 0 ? (
                <div className="flex flex-col items-center justify-center py-16 text-center">
                  <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-surface">
                    <Rocket className="h-6 w-6 text-muted-foreground" />
                  </div>
                  <p className="mt-3 text-[13px] text-muted-foreground">暂无执行任务</p>
                  <p className="mt-1 text-[11px] text-muted-foreground">
                    从每日行动或手动创建执行任务
                  </p>
                </div>
              ) : (
                tasks.map((t) => {
                  const sMeta = statusMeta[t.status || "draft"] || statusMeta.draft;
                  const StatusIcon = sMeta.icon;
                  return (
                    <button
                      key={t.id}
                      onClick={() => loadDetail(t)}
                      className={`w-full text-left border-b border-border px-4 py-3 transition hover:bg-surface-2/60 ${
                        selected?.id === t.id ? "bg-gold/5 border-l-2 border-l-gold" : ""
                      }`}
                    >
                      <div className="flex items-center justify-between">
                        <span className="text-[13px] font-medium text-foreground truncate max-w-[250px]">
                          {t.title}
                        </span>
                        <span
                          className={`inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-[9px] font-medium ${
                            t.status === "completed"
                              ? "bg-success/10 text-success"
                              : t.status === "failed"
                                ? "bg-danger/10 text-danger"
                                : t.status === "sent"
                                  ? "bg-chart-1/10 text-chart-1"
                                  : t.status === "approved"
                                    ? "bg-warning/10 text-warning"
                                    : "bg-surface text-muted-foreground"
                          }`}
                        >
                          <StatusIcon className="h-2.5 w-2.5" />
                          {sMeta.label}
                        </span>
                      </div>
                      <div className="mt-1 flex items-center gap-3 text-[10.5px] text-muted-foreground">
                        <span
                          className={`rounded-full px-1.5 py-0.5 text-[9px] font-medium ${
                            t.priority === "P0"
                              ? "bg-danger/10 text-danger"
                              : t.priority === "P1"
                                ? "bg-warning/10 text-warning"
                                : "bg-surface text-muted-foreground"
                          }`}
                        >
                          {t.priority}
                        </span>
                        {t.draft_type && (
                          <span className="inline-flex items-center gap-0.5">
                            {draftTypeMeta[t.draft_type]?.icon &&
                              (() => {
                                const Icon = draftTypeMeta[t.draft_type].icon;
                                return <Icon className="h-3 w-3" />;
                              })()}
                            {draftTypeMeta[t.draft_type]?.label || t.draft_type}
                          </span>
                        )}
                        {t.due_date && (
                          <span>截止 {new Date(t.due_date).toLocaleDateString()}</span>
                        )}
                      </div>
                    </button>
                  );
                })
              )}
            </div>
          </div>

          {/* Right: Detail + Actions */}
          <div className="flex-1 overflow-y-auto">
            {selected ? (
              <div className="p-6">
                <div className="max-w-3xl">
                  {/* Header */}
                  <div className="flex items-start justify-between">
                    <div>
                      <h2 className="text-[20px] font-bold text-foreground">{selected.title}</h2>
                      <div className="mt-2 flex items-center gap-3 text-[12px] text-muted-foreground">
                        <span
                          className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-medium ${
                            selected.status === "completed"
                              ? "bg-success/10 text-success"
                              : selected.status === "failed"
                                ? "bg-danger/10 text-danger"
                                : "bg-surface text-muted-foreground"
                          }`}
                        >
                          {statusMeta[selected.status || "draft"]?.label || selected.status}
                        </span>
                        <span
                          className={`rounded-full px-1.5 py-0.5 text-[9px] font-medium ${
                            selected.priority === "P0"
                              ? "bg-danger/10 text-danger"
                              : selected.priority === "P1"
                                ? "bg-warning/10 text-warning"
                                : "bg-surface text-muted-foreground"
                          }`}
                        >
                          {selected.priority}
                        </span>
                        {selected.due_date && (
                          <span>截止 {new Date(selected.due_date).toLocaleDateString()}</span>
                        )}
                      </div>
                    </div>
                  </div>

                  {/* Description */}
                  {selected.description && (
                    <p className="mt-4 text-[13px] text-muted-foreground leading-relaxed">
                      {selected.description}
                    </p>
                  )}

                  {/* Draft Content */}
                  {selected.draft_content && (
                    <div className="mt-5 rounded-lg border border-border bg-surface p-4">
                      <div className="flex items-center gap-2 text-[12px] font-medium text-foreground mb-2">
                        {selected.draft_type &&
                          draftTypeMeta[selected.draft_type || ""]?.icon &&
                          (() => {
                            const Icon = draftTypeMeta[selected.draft_type].icon;
                            return <Icon className="h-3.5 w-3.5" />;
                          })()}{" "}
                        {draftTypeMeta[selected.draft_type || ""]?.label || "草稿"}内容
                        <span
                          className={`ml-auto rounded-full px-1.5 py-0.5 text-[9px] font-medium ${
                            selected.draft_status === "approved"
                              ? "bg-success/10 text-success"
                              : selected.draft_status === "sent"
                                ? "bg-chart-1/10 text-chart-1"
                                : "bg-surface text-muted-foreground"
                          }`}
                        >
                          {selected.draft_status || "draft"}
                        </span>
                      </div>
                      <pre className="text-[12px] text-foreground whitespace-pre-wrap font-mono bg-card rounded p-3 border border-border">
                        {JSON.stringify(selected.draft_content, null, 2)}
                      </pre>
                    </div>
                  )}

                  {/* Action Buttons */}
                  <div className="mt-5 flex items-center gap-2">
                    {selected.status === "draft" && selected.draft_status === "draft" && (
                      <button
                        onClick={() => handleApprove(selected.id)}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-success/10 border border-success/20 px-3 py-1.5 text-[12px] font-medium text-success hover:bg-success/20 transition"
                      >
                        <Shield className="h-3.5 w-3.5" /> 审批通过
                      </button>
                    )}
                    {selected.status === "approved" && (
                      <button
                        onClick={() => handleSend(selected.id)}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-gold px-3 py-1.5 text-[12px] font-medium text-white hover:bg-gold/90 transition"
                      >
                        <Send className="h-3.5 w-3.5" /> 发送
                      </button>
                    )}
                    {(selected.status === "sent" || selected.status === "approved") && (
                      <button
                        onClick={() => handleComplete(selected.id)}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-[12px] text-muted-foreground hover:text-foreground transition"
                      >
                        <CheckCircle2 className="h-3.5 w-3.5" /> 标记完成
                      </button>
                    )}
                    {selected.status === "failed" && (
                      <div className="inline-flex items-center gap-1.5 rounded-lg bg-danger/10 border border-danger/20 px-3 py-1.5 text-[12px] text-danger">
                        <AlertTriangle className="h-3.5 w-3.5" /> 发送失败
                      </div>
                    )}
                  </div>

                  {/* Audit Trail */}
                  {auditLogs.length > 0 && (
                    <div className="mt-6">
                      <h3 className="flex items-center gap-2 text-[13px] font-semibold text-foreground mb-3">
                        <History className="h-4 w-4 text-muted-foreground" />
                        审计日志
                      </h3>
                      <div className="space-y-2">
                        {auditLogs.map((log) => (
                          <div key={log.id} className="flex items-start gap-3 text-[12px]">
                            <div className="mt-1 h-2 w-2 shrink-0 rounded-full bg-gold" />
                            <div>
                              <span className="text-foreground font-medium">{log.action}</span>
                              {log.detail && (
                                <span className="ml-2 text-muted-foreground">{log.detail}</span>
                              )}
                              <div className="text-[10px] text-muted-foreground mt-0.5">
                                {log.created_at ? new Date(log.created_at).toLocaleString() : ""}
                              </div>
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              </div>
            ) : (
              <div className="flex h-full flex-col items-center justify-center text-center">
                <div className="flex h-16 w-16 items-center justify-center rounded-2xl bg-surface">
                  <Rocket className="h-8 w-8 text-muted-foreground" />
                </div>
                <h3 className="mt-4 text-[16px] font-semibold text-foreground">选择一个执行任务</h3>
                <p className="mt-1 text-[13px] text-muted-foreground max-w-sm">
                  从左侧列表选择任务查看详情、审批、发送和审计日志
                </p>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
