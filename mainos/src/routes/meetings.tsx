import { createFileRoute } from "@tanstack/react-router";
import { useState, useEffect } from "react";
import { Sidebar } from "@/components/os/Sidebar";
import { TopBar } from "@/components/os/TopBar";
import { useAuth } from "@/lib/auth/AuthProvider";
import { meetingAPI, type MeetingNote } from "@/lib/api/client";
import { toast } from "sonner";
import {
  Users,
  Plus,
  Calendar,
  Clock,
  CheckCircle2,
  Target,
  Lightbulb,
  FileText,
  Loader2,
  ChevronDown,
  ChevronUp,
  Pen,
  Archive,
} from "lucide-react";

export const Route = createFileRoute("/meetings")({
  component: MeetingsPage,
  head: () => ({
    meta: [
      { title: "会议纪要 · MDOS" },
      {
        name: "description",
        content: "会议纪要管理：AI 自动提取行动项、决策、承诺，关联记忆图谱。",
      },
    ],
  }),
});

function MeetingsPage() {
  const { user, org, loading: authLoading } = useAuth();
  const [meetings, setMeetings] = useState<MeetingNote[]>([]);
  const [loading, setLoading] = useState(true);
  const [showCreate, setShowCreate] = useState(false);
  const [selected, setSelected] = useState<MeetingNote | null>(null);
  const [creating, setCreating] = useState(false);

  // Create form
  const [newTitle, setNewTitle] = useState("");
  const [newDate, setNewDate] = useState("");
  const [newDuration, setNewDuration] = useState("");
  const [newContent, setNewContent] = useState("");

  useEffect(() => {
    if (!org) return;
    loadMeetings();
  }, [org]);

  async function loadMeetings() {
    if (!org) return;
    setLoading(true);
    try {
      const res = await meetingAPI.listNotes(org.id);
      setMeetings(res.items);
    } catch (err) {
      console.error("Failed to load meetings:", err);
    } finally {
      setLoading(false);
    }
  }

  async function handleCreate() {
    if (!org || !newTitle || !newDate) return;
    setCreating(true);
    try {
      const res = await meetingAPI.createNote(org.id, {
        title: newTitle,
        meeting_date: new Date(newDate).toISOString(),
        duration_minutes: newDuration ? parseInt(newDuration) : undefined,
        content: newContent || undefined,
      });
      toast.success("会议纪要已创建");
      setMeetings([res.note, ...meetings]);
      setSelected(res.note);
      setShowCreate(false);
      setNewTitle("");
      setNewDate("");
      setNewDuration("");
      setNewContent("");
    } catch (err: any) {
      toast.error(err.message || "创建失败");
    } finally {
      setCreating(false);
    }
  }

  async function handleFinalize(id: string) {
    if (!org) return;
    try {
      await meetingAPI.finalizeNote(id);
      toast.success("会议纪要已定稿");
      loadMeetings();
    } catch (err: any) {
      toast.error(err.message || "定稿失败");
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
          {/* Left: Meeting List */}
          <div className="flex flex-col w-[380px] border-r border-border bg-card">
            <div className="shrink-0 border-b border-border px-4 py-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Users className="h-4 w-4 text-gold" />
                  <span className="text-[14px] font-semibold text-foreground">会议纪要</span>
                  <span className="rounded-full bg-surface px-2 py-0.5 text-[10px] text-muted-foreground">
                    {meetings.length}
                  </span>
                </div>
                <button
                  onClick={() => setShowCreate(!showCreate)}
                  className="inline-flex items-center gap-1 rounded-lg bg-gold/10 border border-gold/20 px-2.5 py-1.5 text-[11px] font-medium text-gold hover:bg-gold/20 transition"
                >
                  <Plus className="h-3 w-3" /> 新建
                </button>
              </div>
            </div>

            {/* Create Form */}
            {showCreate && (
              <div className="border-b border-border bg-surface/50 px-4 py-3 space-y-2">
                <input
                  type="text"
                  placeholder="会议标题"
                  value={newTitle}
                  onChange={(e) => setNewTitle(e.target.value)}
                  className="h-8 w-full rounded-lg border border-border bg-card px-3 text-[12px] text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-gold/50"
                />
                <div className="flex gap-2">
                  <input
                    type="datetime-local"
                    value={newDate}
                    onChange={(e) => setNewDate(e.target.value)}
                    className="h-8 flex-1 rounded-lg border border-border bg-card px-3 text-[12px] text-foreground focus:outline-none focus:ring-1 focus:ring-gold/50"
                  />
                  <input
                    type="number"
                    placeholder="时长(分钟)"
                    value={newDuration}
                    onChange={(e) => setNewDuration(e.target.value)}
                    className="h-8 w-28 rounded-lg border border-border bg-card px-3 text-[12px] text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-gold/50"
                  />
                </div>
                <textarea
                  placeholder="会议内容（可选，AI 会自动提取行动项/决策/承诺）"
                  value={newContent}
                  onChange={(e) => setNewContent(e.target.value)}
                  rows={3}
                  className="w-full rounded-lg border border-border bg-card px-3 py-2 text-[12px] text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-gold/50 resize-none"
                />
                <div className="flex justify-end gap-2">
                  <button
                    onClick={() => setShowCreate(false)}
                    className="rounded-lg border border-border px-3 py-1.5 text-[11px] text-muted-foreground hover:text-foreground transition"
                  >
                    取消
                  </button>
                  <button
                    onClick={handleCreate}
                    disabled={creating || !newTitle || !newDate}
                    className="inline-flex items-center gap-1 rounded-lg bg-gold px-3 py-1.5 text-[11px] font-medium text-white hover:bg-gold/90 transition disabled:opacity-50"
                  >
                    {creating ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <Plus className="h-3 w-3" />
                    )}
                    创建
                  </button>
                </div>
              </div>
            )}

            {/* Meeting List */}
            <div className="flex-1 overflow-y-auto">
              {meetings.length === 0 ? (
                <div className="flex flex-col items-center justify-center py-16 text-center">
                  <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-surface">
                    <Users className="h-6 w-6 text-muted-foreground" />
                  </div>
                  <p className="mt-3 text-[13px] text-muted-foreground">暂无会议纪要</p>
                  <p className="mt-1 text-[11px] text-muted-foreground">
                    点击"新建"创建第一条会议纪要
                  </p>
                </div>
              ) : (
                meetings.map((m) => (
                  <button
                    key={m.id}
                    onClick={() => setSelected(m)}
                    className={`w-full text-left border-b border-border px-4 py-3 transition hover:bg-surface-2/60 ${
                      selected?.id === m.id ? "bg-gold/5 border-l-2 border-l-gold" : ""
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <span className="text-[13px] font-medium text-foreground truncate max-w-[250px]">
                        {m.title}
                      </span>
                      <span
                        className={`rounded-full px-1.5 py-0.5 text-[9px] font-medium ${
                          m.status === "final"
                            ? "bg-success/10 text-success"
                            : "bg-warning/10 text-warning"
                        }`}
                      >
                        {m.status === "final" ? "已定稿" : "草稿"}
                      </span>
                    </div>
                    <div className="mt-1 flex items-center gap-3 text-[10.5px] text-muted-foreground">
                      <span className="inline-flex items-center gap-1">
                        <Calendar className="h-3 w-3" />
                        {m.meeting_date ? new Date(m.meeting_date).toLocaleDateString() : ""}
                      </span>
                      {m.duration_minutes && (
                        <span className="inline-flex items-center gap-1">
                          <Clock className="h-3 w-3" />
                          {m.duration_minutes}分钟
                        </span>
                      )}
                      {m.attendees && m.attendees.length > 0 && (
                        <span>{m.attendees.length} 人参会</span>
                      )}
                    </div>
                    {m.ai_summary && (
                      <p className="mt-1 text-[11px] text-muted-foreground truncate">
                        {m.ai_summary}
                      </p>
                    )}
                  </button>
                ))
              )}
            </div>
          </div>

          {/* Right: Detail */}
          <div className="flex-1 overflow-y-auto">
            {selected ? (
              <div className="p-6">
                <div className="max-w-3xl">
                  {/* Header */}
                  <div className="flex items-start justify-between">
                    <div>
                      <h2 className="text-[20px] font-bold text-foreground">{selected.title}</h2>
                      <div className="mt-2 flex items-center gap-3 text-[12px] text-muted-foreground">
                        <span className="inline-flex items-center gap-1">
                          <Calendar className="h-3.5 w-3.5" />
                          {selected.meeting_date
                            ? new Date(selected.meeting_date).toLocaleString()
                            : ""}
                        </span>
                        {selected.duration_minutes && (
                          <span className="inline-flex items-center gap-1">
                            <Clock className="h-3.5 w-3.5" />
                            {selected.duration_minutes} 分钟
                          </span>
                        )}
                        <span
                          className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                            selected.status === "final"
                              ? "bg-success/10 text-success"
                              : "bg-warning/10 text-warning"
                          }`}
                        >
                          {selected.status === "final" ? "已定稿" : "草稿"}
                        </span>
                      </div>
                    </div>
                    {selected.status === "draft" && (
                      <button
                        onClick={() => handleFinalize(selected.id)}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-success/10 border border-success/20 px-3 py-1.5 text-[12px] font-medium text-success hover:bg-success/20 transition"
                      >
                        <CheckCircle2 className="h-3.5 w-3.5" /> 定稿
                      </button>
                    )}
                  </div>

                  {/* Attendees */}
                  {selected.attendees && selected.attendees.length > 0 && (
                    <div className="mt-4">
                      <h3 className="text-[12px] font-medium text-muted-foreground mb-2">参会人</h3>
                      <div className="flex flex-wrap gap-1.5">
                        {selected.attendees.map((a: any, i: number) => (
                          <span
                            key={i}
                            className="inline-flex items-center gap-1 rounded-full border border-border bg-surface px-2.5 py-0.5 text-[11px] text-foreground"
                          >
                            {a.name || a.email || `参会人 ${i + 1}`}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* AI Summary */}
                  {selected.ai_summary && (
                    <div className="mt-5 rounded-lg border border-gold/20 bg-gold/5 p-4">
                      <div className="flex items-center gap-2 text-[12px] font-medium text-gold">
                        <FileText className="h-3.5 w-3.5" />
                        AI 会议摘要
                      </div>
                      <p className="mt-2 text-[13px] text-foreground leading-relaxed">
                        {selected.ai_summary}
                      </p>
                    </div>
                  )}

                  {/* Action Items */}
                  {selected.ai_action_items && selected.ai_action_items.length > 0 && (
                    <div className="mt-5">
                      <h3 className="flex items-center gap-2 text-[13px] font-semibold text-foreground">
                        <Target className="h-4 w-4 text-gold" />
                        行动项 ({selected.ai_action_items.length})
                      </h3>
                      <div className="mt-2 space-y-2">
                        {selected.ai_action_items.map((item: any, i: number) => (
                          <div
                            key={i}
                            className="rounded-lg border border-border bg-card px-4 py-3"
                          >
                            <p className="text-[13px] text-foreground">{item.title}</p>
                            <div className="mt-1 flex items-center gap-3 text-[11px] text-muted-foreground">
                              {item.assignee && <span>负责人: {item.assignee}</span>}
                              {item.deadline && <span>截止: {item.deadline}</span>}
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Decisions */}
                  {selected.ai_decisions && selected.ai_decisions.length > 0 && (
                    <div className="mt-5">
                      <h3 className="flex items-center gap-2 text-[13px] font-semibold text-foreground">
                        <CheckCircle2 className="h-4 w-4 text-success" />
                        决策 ({selected.ai_decisions.length})
                      </h3>
                      <div className="mt-2 space-y-2">
                        {selected.ai_decisions.map((item: any, i: number) => (
                          <div
                            key={i}
                            className="rounded-lg border border-success/20 bg-success/5 px-4 py-3"
                          >
                            <p className="text-[13px] text-foreground">{item.title}</p>
                            {item.rationale && (
                              <p className="mt-1 text-[11px] text-muted-foreground">
                                依据: {item.rationale}
                              </p>
                            )}
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Promises */}
                  {selected.ai_promises && selected.ai_promises.length > 0 && (
                    <div className="mt-5">
                      <h3 className="flex items-center gap-2 text-[13px] font-semibold text-foreground">
                        <Lightbulb className="h-4 w-4 text-warning" />
                        承诺 ({selected.ai_promises.length})
                      </h3>
                      <div className="mt-2 space-y-2">
                        {selected.ai_promises.map((item: any, i: number) => (
                          <div
                            key={i}
                            className="rounded-lg border border-warning/20 bg-warning/5 px-4 py-3"
                          >
                            <p className="text-[13px] text-foreground">{item.title}</p>
                            <div className="mt-1 flex items-center gap-3 text-[11px] text-muted-foreground">
                              {item.promisor && <span>承诺人: {item.promisor}</span>}
                              {item.deadline && <span>截止: {item.deadline}</span>}
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Agenda */}
                  {selected.agenda && selected.agenda.length > 0 && (
                    <div className="mt-5">
                      <h3 className="text-[13px] font-semibold text-foreground mb-2">议程</h3>
                      <ol className="list-decimal list-inside space-y-1">
                        {selected.agenda.map((item: string, i: number) => (
                          <li key={i} className="text-[13px] text-muted-foreground">
                            {item}
                          </li>
                        ))}
                      </ol>
                    </div>
                  )}
                </div>
              </div>
            ) : (
              <div className="flex h-full flex-col items-center justify-center text-center">
                <div className="flex h-16 w-16 items-center justify-center rounded-2xl bg-surface">
                  <Users className="h-8 w-8 text-muted-foreground" />
                </div>
                <h3 className="mt-4 text-[16px] font-semibold text-foreground">选择一条会议纪要</h3>
                <p className="mt-1 text-[13px] text-muted-foreground max-w-sm">
                  从左侧列表选择会议查看详情、AI 提取的行动项和决策
                </p>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
